from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from ragent.config import Settings


class S3Storage:
    def __init__(self, settings: Settings):
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            region_name="us-east-1",
            config=Config(
                s3={"addressing_style": "path"}, connect_timeout=4, read_timeout=15,
                retries={"total_max_attempts": 2},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    def provision(self):
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"404", "NoSuchBucket", "NotFound"}:
                raise
            self.client.create_bucket(Bucket=self.bucket)

    def put(self, key: str, content: bytes, media_type: str):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=content, ContentType=media_type)

    def read(self, key: str) -> bytes:
        body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def stream(self, key: str, chunk_size: int = 262_144):
        body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]

        def _chunks():
            try:
                yield from body.iter_chunks(chunk_size=chunk_size)
            finally:
                body.close()

        return _chunks()

    def delete(self, key: str):
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def list_objects(self):
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket):
            for obj in page.get("Contents", ()):
                modified = obj["LastModified"]
                if modified.tzinfo is None:
                    modified = modified.replace(tzinfo=timezone.utc)
                yield obj["Key"], modified.astimezone(timezone.utc)


class LocalStorage:
    """Filesystem implementation used by tests."""

    def __init__(self, path: Path):
        self.path = path

    def put(self, key: str, content: bytes, media_type: str):
        target = self.path / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def read(self, key: str) -> bytes:
        return (self.path / key).read_bytes()

    def stream(self, key: str, chunk_size: int = 262_144):
        handle = (self.path / key).open("rb")

        def _chunks():
            try:
                while chunk := handle.read(chunk_size):
                    yield chunk
            finally:
                handle.close()

        return _chunks()

    def delete(self, key: str):
        (self.path / key).unlink(missing_ok=True)

    def list_objects(self):
        if not self.path.exists():
            return
        for item in self.path.rglob("*"):
            if item.is_file():
                key = str(item.relative_to(self.path)).replace("\\", "/")
                modified = datetime.fromtimestamp(item.stat().st_mtime, tz=timezone.utc)
                yield key, modified
