# ADR-0002: Which S3-compatible server to run on laptops
Status: proposed
Date: 2026-12-01

Context: the design uses MinIO locally in place of Amazon S3. On 2026-12-01 `minio/minio` returns
404 on Docker Hub, and anonymous requests for `quay.io/minio/minio` return 401, so the compose file
in the Developer Guide cannot be relied on to pull. Production uses real S3 and is not affected.
Nothing stores files until M3.

Decision: not taken yet. Until it is, the `minio` service is in the optional `s3` compose profile and
takes its image from `MINIO_IMAGE`, so `make up` starts everything else. Decide before M3.

Options considered:
- `pgsty/minio`: a community build of MinIO (last tag 2026-08-04). Smallest change; we would be
  trusting a third-party publisher.
- `rustfs/rustfs` (last tag 2026-11-26), SeaweedFS or Garage: other S3-compatible servers. Each is
  a new component to learn, and S3 behaviour must be checked against what we use.
- Build MinIO from source ourselves: full control, but we then own the builds and security updates.

Consequences: whichever is chosen must be pinned by digest and covered by an integration test for
upload, download and signed URLs.
