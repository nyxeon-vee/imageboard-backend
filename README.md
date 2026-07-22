# imageboard-backend

The API assembler. Stateless by construction: identity rides in a signed
cookie, durable data lives in Postgres, images in S3, slow work on SQS.

## Endpoints
| Method | Path | Sync? | Notes |
|---|---|---|---|
| GET  | /healthz | — | k8s probes |
| POST | /api/register, /api/login, /api/logout | sync | user is waiting |
| GET  | /api/me | sync | powers "hello {user}" |
| GET  | /api/images/\<name\> | sync | reads NEVER go on the queue |
| GET  | /api/images/\<name\>/file | sync | 302 to a presigned S3 URL |
| POST | /api/upload-image | **async** | S3 upload -> SQS claim check -> 202 |

## This repo owns its whole vertical
- `app.py` + `tests/` — the recipe and its checks
- `Dockerfile` — how to blueprint the machine
- `k8s/` — the combinator values (Deployment, Service, HPA)
- `terraform/` — infrastructure *claims* calling platform modules;
  `envs/local` (LocalStack) and `envs/aws` differ only in the provider block
- `.github/workflows/ci.yml` — 10 lines calling the platform pipeline

## Run just this service (tier 1)
See imageboard-platform/local/docker-compose.yml — or `pytest` for the unit tests,
which need no database and no AWS.
