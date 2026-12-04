"""Object storage (Amazon S3 in production, SeaweedFS locally: ADR-0002).

The rest of the code talks to S3 only through this class, so the server behind it is a settings
change. Keys always start with the tenant id. Nothing here logs object contents or keys' contents.
"""

from typing import Any

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from zyrox.common.config import Settings, get_settings

_MISSING = {"404", "NoSuchKey", "NotFound", "NoSuchBucket"}


class ObjectStore:
    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self.bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "ObjectStore":
        s = settings or get_settings()
        client = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url or None,
            aws_access_key_id=s.s3_access_key or None,
            aws_secret_access_key=s.s3_secret_key.get_secret_value() or None,
            region_name="us-east-1" if s.s3_endpoint_url else None,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=30,
                retries={"max_attempts": 2},
            ),
        )
        return cls(client, s.s3_bucket)

    def ensure_bucket(self) -> None:
        """Create the bucket if it is missing. For local development and tests only."""
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError as error:
            if error.response["Error"]["Code"] not in _MISSING:
                raise
            self._client.create_bucket(Bucket=self.bucket)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        """Write an object. Writing the same key again replaces it (keys are content-addressed)."""
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def get(self, key: str) -> bytes:
        body: bytes = self._client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        return body

    def exists(self, key: str) -> bool:
        try:
            self._client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as error:
            if error.response["Error"]["Code"] in _MISSING:
                return False
            raise
        return True

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def list_keys(self, prefix: str) -> list[str]:
        keys: list[str] = []
        for page in self._client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=prefix
        ):
            keys += [item["Key"] for item in page.get("Contents", [])]
        return keys
