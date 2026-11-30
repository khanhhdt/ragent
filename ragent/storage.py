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

    def delete(self, key: str):
        self.client.delete_object(Bucket=self.bucket, Key=key)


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

    def delete(self, key: str):
        (self.path / key).unlink(missing_ok=True)
