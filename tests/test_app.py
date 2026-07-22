"""
Deliberately simple unit tests: no Postgres, no AWS, no network.
We monkeypatch the chest-plumbing (get_db / s3_client / sqs_client) so tests
exercise ONLY the pod's own logic — which is the point: the pod is supposed
to be a thin, dumb machine, so its unit tests are thin too.
These run in CI (see .github/workflows/ci.yml) before any image is built.
"""

import io
from unittest.mock import MagicMock

import pytest

import app as backend


@pytest.fixture
def client():
    backend.app.config["TESTING"] = True
    return backend.app.test_client()


def test_healthz(client):
    assert client.get("/healthz").status_code == 200


def test_me_is_guest_without_cookie(client):
    data = client.get("/api/me").get_json()
    assert data["logged_in"] is False


def test_register_requires_fields(client):
    assert client.post("/api/register", json={}).status_code == 400


def test_upload_requires_login(client):
    resp = client.post("/api/upload-image", data={"name": "bob"})
    assert resp.status_code == 401


def test_upload_puts_s3_then_sqs(client, monkeypatch):
    s3, sqs = MagicMock(), MagicMock()
    monkeypatch.setattr(backend, "s3_client", lambda: s3)
    monkeypatch.setattr(backend, "sqs_client", lambda: sqs)

    with client.session_transaction() as sess:   # fake a logged-in cookie
        sess["user"] = "alice"

    resp = client.post(
        "/api/upload-image",
        data={"name": "bob", "image": (io.BytesIO(b"fakepng"), "cat.png")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 202
    assert s3.upload_fileobj.called
    assert sqs.send_message.called
    # The claim check must be tiny: name + key, never the image bytes.
    body = sqs.send_message.call_args.kwargs["MessageBody"]
    assert "s3_key" in body and "fakepng" not in body
