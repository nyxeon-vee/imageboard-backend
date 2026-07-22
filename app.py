"""
imageboard-backend — the API assembler.

Rules this machine lives by:
  1. THE POD REMEMBERS NOTHING between requests. Identity travels in a
     signed cookie; durable data lives in Postgres; images live in S3.
  2. Reads and auth are SYNCHRONOUS (the user is waiting for the answer).
  3. The slow write is ASYNCHRONOUS: upload bytes to S3, drop a tiny
     {name, s3_key} claim-check message on the SQS belt, return 202.
     The worker does the Postgres insert at its own pace.
"""

import os
import uuid
import json
import io

import boto3
import psycopg2
import psycopg2.extras
from flask import Flask, request, jsonify, session, send_file, redirect
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)

# --- Blueprint parameters (12-factor: config from env, same image everywhere)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://imageboard:imageboard@localhost:5432/imageboard")
S3_BUCKET = os.environ.get("S3_BUCKET", "imageboard-images")
SQS_QUEUE_URL = os.environ.get("SQS_QUEUE_URL", "")
# The ONE line that makes LocalStack <-> real AWS a config change:
# set AWS_ENDPOINT_URL=http://localstack:4566 locally, leave unset in prod.
AWS_ENDPOINT_URL = os.environ.get("AWS_ENDPOINT_URL") or None
# Where the BROWSER can reach S3 (for presigned URLs). Inside the cluster S3
# is "localstack:4566", but the user's browser can't resolve that — it needs
# "localhost:4566" (kind maps the port). Unset in prod: browsers reach real
# S3 at the same address the pod does, so no split needed.
S3_PUBLIC_ENDPOINT_URL = os.environ.get("S3_PUBLIC_ENDPOINT_URL") or None

app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")


# --- Plumbing to the chests (module-level factories so tests can monkeypatch)
def get_db():
    return psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)


def s3_client():
    return boto3.client("s3", endpoint_url=AWS_ENDPOINT_URL)


def s3_signing_client():
    # Signs presigned URLs addressed to wherever the BROWSER can reach S3.
    # Signing is pure math — no network call — so this client may point at
    # an endpoint the pod itself can't reach.
    return boto3.client("s3", endpoint_url=S3_PUBLIC_ENDPOINT_URL or AWS_ENDPOINT_URL)


def sqs_client():
    return boto3.client("sqs", endpoint_url=AWS_ENDPOINT_URL)


# --- Health probe: if this stops answering, k8s assumes biters got the pod
@app.get("/healthz")
def healthz():
    return jsonify(ok=True)


# =============================================================================
# AUTH — synchronous, because the user is waiting for the answer.
# Session = SIGNED COOKIE (Flask default). The cookie itself carries
# {"user": "alice"} cryptographically signed with SECRET_KEY. No Redis needed;
# any pod can verify the signature. Trade-off: no server-side force-logout.
# =============================================================================

@app.post("/api/register")
def register():
    body = request.get_json(force=True, silent=True) or {}
    username, password = body.get("username"), body.get("password")
    if not username or not password:
        return jsonify(error="username and password required"), 400
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO users (username, password_hash) VALUES (%s, %s) "
            "ON CONFLICT (username) DO NOTHING RETURNING id",
            (username, generate_password_hash(password)),
        )
        if cur.fetchone() is None:
            return jsonify(error="username taken"), 409
    return jsonify(ok=True), 201


@app.post("/api/login")
def login():
    body = request.get_json(force=True, silent=True) or {}
    username, password = body.get("username"), body.get("password")
    with get_db() as conn, conn.cursor() as cur:
        cur.execute("SELECT password_hash FROM users WHERE username = %s", (username,))
        row = cur.fetchone()
    if row is None or not check_password_hash(row["password_hash"], password or ""):
        return jsonify(error="bad credentials"), 401
    session["user"] = username          # <- this line signs + sets the cookie
    return jsonify(ok=True, user=username)


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    # The frontend calls this on page load to render "hello {user}" / "guest".
    user = session.get("user")
    return jsonify(logged_in=user is not None, user=user)


# =============================================================================
# READ PATH — synchronous straight to the chest bank. No queue: the user
# is waiting for this answer, and belts are one-directional.
# =============================================================================

@app.get("/api/images/<name>")
def get_image(name):
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT s3_key FROM images WHERE name = %s ORDER BY created_at DESC LIMIT 1",
            (name,),
        )
        row = cur.fetchone()
    if row is None:
        # Teachable 404: right after an upload this can legitimately miss
        # for a second or two while the worker drains the belt — that's
        # eventual consistency, live and in person.
        return jsonify(error="no such image (yet? the belt may still be moving)"), 404
    return jsonify(name=name, image_url=f"/api/images/{name}/file")


@app.get("/api/images/<name>/file")
def get_image_file(name):
    # Presigned URL: the backend is the bouncer (decides WHO may fetch),
    # S3 does the byte-hauling. The signed link is the temporary permission —
    # the bucket itself stays private.
    with get_db() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT s3_key FROM images WHERE name = %s ORDER BY created_at DESC LIMIT 1",
            (name,),
        )
        row = cur.fetchone()
    if row is None:
        return jsonify(error="not found"), 404
    url = s3_signing_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": S3_BUCKET, "Key": row["s3_key"]},
        ExpiresIn=300,   # link dies in 5 minutes
    )
    return redirect(url)   # 302 — browser fetches from S3 itself



# =============================================================================
# WRITE PATH — the async half. S3 first (claim check), then a tiny SQS
# message, then 202. The Postgres insert happens in imageboard-sql-worker.
# =============================================================================

@app.post("/api/upload-image")
def upload_image():
    if "user" not in session:
        return jsonify(error="login required"), 401

    name = request.form.get("name")
    image = request.files.get("image")
    if not name or image is None:
        return jsonify(error="name and image required"), 400

    # 1. Heavy cargo -> S3 warehouse. SQS messages max out at 256KB, so the
    #    image bytes can never ride the belt themselves.
    s3_key = f"images/{uuid.uuid4().hex}.png"
    s3_client().upload_fileobj(
        image, S3_BUCKET, s3_key, ExtraArgs={"ContentType": image.mimetype or "image/png"}
    )

    # 2. Tiny claim-check message -> the belt.
    sqs_client().send_message(
        QueueUrl=SQS_QUEUE_URL,
        MessageBody=json.dumps({"name": name, "s3_key": s3_key}),
    )

    # 3. Honest status code: accepted, crafting continues downstream.
    return jsonify(ok=True, name=name), 202


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
