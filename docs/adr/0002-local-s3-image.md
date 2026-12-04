# ADR-0002: Which S3-compatible server to run on laptops and in CI
Status: accepted
Date: 2026-12-04 (replaces the 2026-12-01 draft)

## Context

The design (Developer Guide chapter 10) uses MinIO locally in place of Amazon S3. That no longer works:

- On 2026-12-01 `minio/minio` returned 404 on Docker Hub and `quay.io/minio/minio` returned 401.
- Reports from the last year agree that the MinIO community edition is wound down: images stopped
  being published in October 2025, the last community tag is `RELEASE.2025-10-15T17-29-55Z`, and
  the upstream repository was archived in 2026 (sources disagree on February or April).
  Newer builds exist only under the commercial AIStor name.

Production uses real Amazon S3 and is not affected. The local server is a stand-in, so what matters
is that it behaves like S3 for the few things we do, that anyone can pull it, and that it keeps
getting security fixes.

## What we need from it

M3 stores raw email files (put, get, head, delete, list by prefix). M4 stores attachments and
extracted text, and hands out **short-lived signed URLs** (S3 inbox, "attachments open via
short-lived signed URLs"). Raw mail is kept **90 days** (product decision 2026-12-04), so a
**lifecycle expiry rule** must be accepted and ideally honoured. We do not need clustering,
erasure coding, a web console or KMS locally.

## Decision

**SeaweedFS**, run as one container with its S3 gateway, as the local and CI object store.
RustFS is the named fallback.

Reasons:

1. **Maturity.** SeaweedFS has been developed for over ten years and is in active 4.x releases. Our
   dependence is small, but a mature S3 gateway is least likely to surprise us on signature,
   listing or presigned-URL details.
2. **The features we use are documented.** Its S3 API page lists presigned URLs as supported, and its
   S3 Lifecycle page documents expiration by days.
3. **Licence.** Apache-2.0 (confirmed from the repository's licence on 2026-12-04). No reliance on a third-party rebuild of an archived project.
4. **Anonymous pull.** Published on Docker Hub under the project's own name.

Why not the others:

| Option | Why not (now) |
| --- | --- |
| `pgsty/minio` and other MinIO rebuilds | A community rebuild of an archived project: we would depend on one publisher for security fixes, and the code will not move forward. |
| Build MinIO from source | We would own builds and CVE patching of software we only use as a stand-in. |
| **RustFS** (fallback) | Apache-2.0, closest to a drop-in for MinIO's settings, and reported as 1.0 GA in September 2026. Two months old, and its S3 compatibility claims come mostly from its own material. Good second choice if SeaweedFS fails our test. |
| Garage | Lean, but a deliberate subset of S3, and AGPL. Lifecycle and presigned-URL behaviour need checking before we could rely on it. |
| LocalStack, Adobe S3Mock, moto | Emulators of AWS, not servers. Fine for unit tests, but they do not exercise real signing and networking the way a server does. |

## The gate, and the result

Before this ADR could be accepted, SeaweedFS had to pass our own test against the real container.
Docker Desktop now runs on the development machine, so this was done on 2026-12-04:

- MinIO re-checked: `minio/minio` is still "repository does not exist" and `quay.io/minio/minio`
  still returns 401. The reason for this ADR stands.
- The image is pinned by digest in `docker-compose.yml`: `chrislusf/seaweedfs@sha256:01e431db...`
  (release 4.56, published 2026-11-30, Go 1.27.4). The compose service is named `s3`, with fake
  credentials in `infra/local/s3.json`, and is on by default.
- `tests/integration/test_object_store.py` passes 7 of 7 against it: put/get/head/delete, writing
  identical content twice (one object, no error), list by prefix, a presigned GET fetched with a
  plain HTTP client, a presigned URL for a different key refused (403), an expired presigned URL
  refused, and a 90-day lifecycle rule accepted and read back.
- The test runs in the CI `stack` job (it is under `tests/integration`).

**What the test does not prove:** that SeaweedFS actually deletes objects after 90 days. It only
proves the rule is accepted and stored. Real expiry is enforced by Amazon S3 in production, and
our own retention job (M3 PR 9, not built yet) will delete old raw mail itself, so nothing will
depend on the stand-in doing it. Do not treat local expiry as tested.

RustFS stays the named fallback. If a later SeaweedFS release breaks the test, switch the image and
run the same test; the code only uses `boto3` with `endpoint_url`.

## Consequences

- The compose service `minio` is now `s3` (the `MINIO_IMAGE` variable and the `s3` profile are
  gone). The host port stays 9000, so `S3_ENDPOINT_URL` is unchanged; `S3_ACCESS_KEY` and
  `S3_SECRET_KEY` are new and fake.
- Signed URLs are only valid for the host name they were signed for. Locally the browser must reach
  the same address the API signed (`localhost:<port>`), not the container name. This is a known
  source of "signature does not match" errors and gets its own test.
- The Developer Guide still says MinIO; it is a frozen reference and is not edited. Read "MinIO" as
  "the local S3 server in ADR-0002".

## Sources checked on 2026-12-04

Reports on the MinIO wind-down: itsfoss.com "MinIO moves away from open source", Docker's
"MinIO end of life" blog, and several 2026 comparison posts. SeaweedFS presigned URL and lifecycle
pages are on its GitHub wiki. RustFS 1.0 GA is reported by linuxiac.com and aicybr.com. None of
these were checked against the projects' own release notes; do that when pinning.
