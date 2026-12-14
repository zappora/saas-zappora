"""Tenant-owned media uploads — S3 presigned PUT for branding and service images."""

from __future__ import annotations

import os
import re
import uuid
from typing import Any, Dict

import boto3
from botocore.exceptions import ClientError

from services.artifact_service import PREVIEW_BUCKET

ALLOWED_PURPOSES = frozenset(
    {"logo", "hero", "profile", "gallery", "service", "staff", "business"}
)
ALLOWED_CONTENT_TYPES = frozenset(
    {
        "image/jpeg",
        "image/jpg",
        "image/png",
        "image/webp",
        "image/gif",
    }
)


def _safe_filename(name: str) -> str:
    base = re.sub(r"[^\w.\-]", "-", (name or "upload").lower())[:80]
    return base or "upload.bin"


def create_upload_url(
    tenant_id: str,
    *,
    purpose: str,
    filename: str,
    content_type: str,
) -> Dict[str, Any]:
    purpose_key = (purpose or "business").lower()
    if purpose_key not in ALLOWED_PURPOSES:
        raise ValueError(f"Unsupported media purpose: {purpose}")
    ctype = (content_type or "image/jpeg").lower()
    if ctype not in ALLOWED_CONTENT_TYPES:
        raise ValueError("Only JPEG, PNG, WebP, and GIF images are allowed.")

    safe = _safe_filename(filename)
    object_id = uuid.uuid4().hex[:12]
    key = f"tenant-media/{tenant_id}/{purpose_key}/{object_id}-{safe}"
    bucket = os.environ.get("TENANT_MEDIA_BUCKET", PREVIEW_BUCKET)
    cf_domain = os.environ.get("PREVIEW_CLOUDFRONT_DOMAIN", "d1a9ighcp3dlyg.cloudfront.net")

    try:
        url = boto3.client("s3").generate_presigned_url(
            "put_object",
            Params={"Bucket": bucket, "Key": key, "ContentType": ctype},
            ExpiresIn=900,
        )
    except ClientError as exc:
        raise RuntimeError(f"Could not create upload URL: {exc}") from exc

    public_url = f"https://{cf_domain}/{key}"
    return {
        "uploadUrl": url,
        "publicUrl": public_url,
        "s3Uri": f"s3://{bucket}/{key}",
        "key": key,
        "bucket": bucket,
        "purpose": purpose_key,
        "contentType": ctype,
        "expiresIn": 900,
    }
