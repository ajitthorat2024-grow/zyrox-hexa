"""ADR-0002 gate: the local S3 server must do the few things M3 and M4 rely on.

Runs against the real container from docker-compose.yml (`make up`). Skipped when no S3 server
answers, unless REQUIRE_DB is set (the CI stack job), where a missing server is a failure.
"""

import os
import time
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import boto3
import httpx
import pytest
from botocore.client import Config
from botocore.exceptions import ClientError

from zyrox.common.config import get_settings


@pytest.fixture(scope="module")
def s3() -> Iterator[Any]:
    settings = get_settings()
    client = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name="us-east-1",
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=3,
            retries={"max_attempts": 1},
        ),
    )
    try:
        client.list_buckets()
    except Exception as error:
        if os.environ.get("REQUIRE_DB"):
            raise
        pytest.skip(f"no S3 server reachable (run `make up`): {type(error).__name__}")
    yield client


@pytest.fixture
def bucket(s3: Any) -> Iterator[str]:
    name = f"test-{uuid4().hex[:12]}"
    s3.create_bucket(Bucket=name)
    yield name
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=name):
        for item in page.get("Contents", []):
            s3.delete_object(Bucket=name, Key=item["Key"])
    s3.delete_bucket(Bucket=name)


def test_put_get_head_delete(s3: Any, bucket: str) -> None:
    body = b"From: a@example.test\r\n\r\nhello"
    s3.put_object(Bucket=bucket, Key="raw/t1/m1.eml", Body=body)
    assert s3.get_object(Bucket=bucket, Key="raw/t1/m1.eml")["Body"].read() == body
    assert s3.head_object(Bucket=bucket, Key="raw/t1/m1.eml")["ContentLength"] == len(body)
    s3.delete_object(Bucket=bucket, Key="raw/t1/m1.eml")
    with pytest.raises(ClientError) as missing:
        s3.head_object(Bucket=bucket, Key="raw/t1/m1.eml")
    assert missing.value.response["Error"]["Code"] in {"404", "NoSuchKey", "NotFound"}


def test_overwrite_with_identical_content_is_idempotent(s3: Any, bucket: str) -> None:
    for _ in range(2):  # a replayed ingest writes the same raw mail again
        s3.put_object(Bucket=bucket, Key="raw/t1/dup.eml", Body=b"same")
    assert s3.get_object(Bucket=bucket, Key="raw/t1/dup.eml")["Body"].read() == b"same"
    listing = s3.list_objects_v2(Bucket=bucket, Prefix="raw/t1/dup")
    assert listing["KeyCount"] == 1


def test_list_by_prefix(s3: Any, bucket: str) -> None:
    for key in ("raw/t1/a.eml", "raw/t1/b.eml", "raw/t2/c.eml"):
        s3.put_object(Bucket=bucket, Key=key, Body=b"x")
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket=bucket, Prefix="raw/t1/")["Contents"]}
    assert keys == {"raw/t1/a.eml", "raw/t1/b.eml"}


def test_presigned_get_works_with_a_plain_http_client(s3: Any, bucket: str) -> None:
    s3.put_object(Bucket=bucket, Key="att/t1/file.txt", Body=b"attachment bytes")
    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": "att/t1/file.txt"}, ExpiresIn=60
    )
    response = httpx.get(url)
    assert response.status_code == 200
    assert response.content == b"attachment bytes"


def test_presigned_url_for_another_key_is_refused(s3: Any, bucket: str) -> None:
    s3.put_object(Bucket=bucket, Key="att/t1/a.txt", Body=b"a")
    s3.put_object(Bucket=bucket, Key="att/t1/b.txt", Body=b"b")
    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": "att/t1/a.txt"}, ExpiresIn=60
    )
    tampered = url.replace("att/t1/a.txt", "att/t1/b.txt")
    assert httpx.get(tampered).status_code == 403


def test_expired_presigned_url_is_refused(s3: Any, bucket: str) -> None:
    s3.put_object(Bucket=bucket, Key="att/t1/old.txt", Body=b"x")
    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": "att/t1/old.txt"}, ExpiresIn=5
    )
    assert httpx.get(url).status_code == 200  # valid while inside its lifetime
    time.sleep(6)
    assert httpx.get(url).status_code in {400, 403}  # refused once it has passed


def test_ninety_day_lifecycle_rule_is_accepted(s3: Any, bucket: str) -> None:
    s3.put_bucket_lifecycle_configuration(
        Bucket=bucket,
        LifecycleConfiguration={
            "Rules": [
                {
                    "ID": "raw-mail-90-days",
                    "Status": "Enabled",
                    "Filter": {"Prefix": "raw/"},
                    "Expiration": {"Days": 90},
                }
            ]
        },
    )
    rules = s3.get_bucket_lifecycle_configuration(Bucket=bucket)["Rules"]
    assert rules[0]["Expiration"]["Days"] == 90
    assert rules[0]["Status"] == "Enabled"
