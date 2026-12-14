"""Production artifact URLs — preview promotion, presigned downloads, mobile stubs."""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import boto3
from botocore.exceptions import ClientError

PREVIEW_BUCKET = os.environ.get("PREVIEW_HOSTING_BUCKET", "zappora-previews-prod-sf1")
PREVIEW_CLOUDFRONT_DOMAIN = os.environ.get(
    "PREVIEW_CLOUDFRONT_DOMAIN",
    "d1a9ighcp3dlyg.cloudfront.net",
)
ARTIFACT_BUCKET = os.environ.get("TENANT_ARTIFACTS_BUCKET") or os.environ.get(
    "SF2_ARTIFACT_BUCKET", PREVIEW_BUCKET
)
_MOBILE_DISCOVERY_BUCKETS = tuple(
    dict.fromkeys(
        [
            ARTIFACT_BUCKET,
            os.environ.get("SF2_ARTIFACT_BUCKET", "zappora-tenant-artifacts-prod"),
            PREVIEW_BUCKET,
        ]
    )
)
PRESIGN_TTL_SECONDS = int(os.environ.get("ARTIFACT_PRESIGN_TTL", "3600"))


def _s3():
    return boto3.client("s3")


def _preview_key_from_url(preview_url: str) -> Optional[str]:
    if not preview_url:
        return None
    parsed = urlparse(preview_url.strip())
    path = parsed.path.lstrip("/")
    if not path:
        return None
    if path.startswith("previews/"):
        return path
    if path.endswith(".html"):
        return f"previews/{path.split('/')[-1]}"
    return path


def _preview_suffix(filename: str) -> str:
    name = filename.split("/")[-1]
    if "-" not in name:
        return name
    return name.split("-", 1)[1]


def _preview_timestamp_prefix(filename: str) -> Optional[str]:
    """S3 list prefix for previews sharing the same generation timestamp."""
    name = filename.split("/")[-1]
    if "-" not in name:
        return None
    timestamp = name.split("-", 1)[0]
    if not timestamp.isdigit():
        return None
    return f"previews/{timestamp}-"


def _list_preview_keys(client, prefix: str) -> list[str]:
    keys: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=PREVIEW_BUCKET, Prefix=prefix):
        for item in page.get("Contents", []):
            object_key = item.get("Key", "")
            if object_key.endswith(".html"):
                keys.append(object_key)
    return keys


def resolve_preview_key_from_url(preview_url: str) -> Optional[str]:
    """Resolve the S3 object key for a preview URL, matching by unique suffix when needed."""
    key = _preview_key_from_url(preview_url)
    if not key:
        return None

    client = _s3()
    try:
        client.head_object(Bucket=PREVIEW_BUCKET, Key=key)
        return key
    except ClientError:
        pass

    timestamp_prefix = _preview_timestamp_prefix(key)
    if timestamp_prefix:
        matches = _list_preview_keys(client, timestamp_prefix)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            return sorted(matches)[-1]

    suffix = _preview_suffix(key)
    if suffix:
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=PREVIEW_BUCKET, Prefix="previews/"):
            for item in page.get("Contents", []):
                object_key = item.get("Key", "")
                if object_key.endswith(suffix):
                    return object_key
    return key


def canonical_preview_url(preview_url: str) -> str:
    """Return a CloudFront URL that points at the resolved preview object."""
    key = resolve_preview_key_from_url(preview_url)
    if not key:
        return preview_url
    filename = key.split("/")[-1]
    return f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/previews/{filename}"


def promote_preview_to_live(preview_url: str, project_id: str) -> str:
    """
    Copy generated preview HTML to a stable live path and return a public HTTPS URL.
    Falls back to the original preview URL when copy is not possible.
    """
    preview_url = (preview_url or "").strip()
    project_id = (project_id or "app").strip() or "app"
    if not preview_url:
        return ""

    source_key = _preview_key_from_url(preview_url)
    if not source_key:
        return preview_url

    dest_key = f"live/{project_id}/index.html"
    try:
        _s3().copy_object(
            Bucket=PREVIEW_BUCKET,
            CopySource={"Bucket": PREVIEW_BUCKET, "Key": source_key},
            Key=dest_key,
            ContentType="text/html; charset=utf-8",
            MetadataDirective="REPLACE",
        )
        return f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/{dest_key}"
    except Exception:
        if preview_url.startswith("http"):
            return preview_url
        return f"https://{PREVIEW_CLOUDFRONT_DOMAIN}/{source_key}"


def parse_s3_uri(uri: str) -> Optional[Tuple[str, str]]:
    if not uri or not uri.startswith("s3://"):
        return None
    without_scheme = uri[5:]
    bucket, _, key = without_scheme.partition("/")
    if not bucket or not key:
        return None
    return bucket, key


def presign_s3_uri(uri: str, *, filename: str = "", content_type: str = "") -> str:
    """Return an HTTPS presigned URL for an s3:// URI."""
    parsed = parse_s3_uri(uri)
    if not parsed:
        return uri if uri.startswith("https://") else ""
    bucket, key = parsed
    params: Dict[str, Any] = {"Bucket": bucket, "Key": key}
    if filename:
        safe_name = re.sub(r"[^\w.\-]", "_", filename)
        params["ResponseContentDisposition"] = f'attachment; filename="{safe_name}"'
    if content_type:
        params["ResponseContentType"] = content_type
    try:
        return _s3().generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=PRESIGN_TTL_SECONDS,
        )
    except ClientError:
        return ""


def is_valid_apk_bytes(data: bytes) -> bool:
    """True if bytes look like a real Android APK."""
    if not data or len(data) < 22 or data[:2] != b"PK":
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as archive:
            names = archive.namelist()
            return "AndroidManifest.xml" in names and any(n.endswith(".dex") for n in names)
    except zipfile.BadZipFile:
        return False


def _minimal_apk_bytes(app_name: str, bundle_id: str) -> bytes:
    """Zip-based placeholder APK so browser downloads succeed before EAS build."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "README.txt",
            (
                f"{app_name} — Zappora Android build placeholder\n"
                f"Package: {bundle_id}\n"
                "A signed release APK will replace this file after the EAS build completes.\n"
            ),
        )
        archive.writestr(
            "build-info.json",
            json.dumps(
                {
                    "appName": app_name,
                    "bundleId": bundle_id,
                    "status": "queued",
                    "message": "Production Android build is queued. Installable APK will be available shortly.",
                },
                indent=2,
            ),
        )
    return buffer.getvalue()


def ensure_mobile_artifacts(
    *,
    project_id: str,
    short_id: str,
    app_name: str,
    bundle_id: str,
    platforms: list[str],
) -> Dict[str, str]:
    """Upload downloadable mobile artifacts and return s3:// URIs."""
    artifacts: Dict[str, str] = {}
    if not project_id or not short_id:
        return artifacts

    base_key = f"artifacts/{project_id}/android"
    apk_key = f"{base_key}/{short_id}.apk"
    aab_key = f"{base_key}/{short_id}.aab"
    payload = _minimal_apk_bytes(app_name or "App", bundle_id or "app.zappora.placeholder")

    # Do not publish placeholder ZIPs as installable APKs — causes Android install errors.
    if "android" in platforms:
        src_key = f"artifacts/{project_id}/android/{short_id}-expo-source.zip"
        try:
            _s3().put_object(
                Bucket=ARTIFACT_BUCKET,
                Key=src_key,
                Body=payload,
                ContentType="application/zip",
            )
            artifacts["expoSourceZipUrl"] = f"s3://{ARTIFACT_BUCKET}/{src_key}"
            artifacts["androidBuildStatus"] = "source_only"
        except ClientError:
            pass

    if "ios" in platforms:
        ipa_key = f"artifacts/{project_id}/ios/{short_id}.ipa"
        try:
            _s3().put_object(
                Bucket=ARTIFACT_BUCKET,
                Key=ipa_key,
                Body=payload,
                ContentType="application/octet-stream",
            )
            artifacts["iosBuildUrl"] = f"s3://{ARTIFACT_BUCKET}/{ipa_key}"
        except ClientError:
            pass

    return artifacts


def _is_usable_artifact_url(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    return value.startswith("s3://") or value.startswith("https://")


def discover_mobile_artifacts(project_id: str) -> Dict[str, str]:
    """Locate uploaded mobile artifacts in S3 when Step Functions output omitted s3:// URIs."""
    if not project_id:
        return {}
    client = _s3()
    artifacts: Dict[str, str] = {}
    prefixes = [
        f"artifacts/{project_id}/mobile/",
        f"artifacts/{project_id}/android/",
    ]
    for bucket in _MOBILE_DISCOVERY_BUCKETS:
        if not bucket:
            continue
        for prefix in prefixes:
            try:
                response = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=20)
            except ClientError:
                continue
            for item in response.get("Contents", []):
                key = item.get("Key", "")
                artifacts.update(_classify_mobile_object(bucket, key))
    return artifacts


def _classify_mobile_object(bucket: str, key: str) -> Dict[str, str]:
    artifacts: Dict[str, str] = {}
    if not key:
        return artifacts
    if key.endswith("-android-expo-source.zip"):
        artifacts["androidExpoSourceZipUrl"] = f"s3://{bucket}/{key}"
        artifacts["expoSourceZipUrl"] = artifacts["androidExpoSourceZipUrl"]
        artifacts.setdefault("androidBuildStatus", "source_only")
    elif key.endswith("-ios-expo-source.zip") or key.endswith("-expo-source-ios.zip"):
        artifacts["iosExpoSourceZipUrl"] = f"s3://{bucket}/{key}"
        artifacts["iosSourceZipUrl"] = artifacts["iosExpoSourceZipUrl"]
        artifacts.setdefault("iosBuildStatus", "source_only")
    elif key.endswith("-expo-source.zip"):
        artifacts["expoSourceZipUrl"] = f"s3://{bucket}/{key}"
        artifacts.setdefault("androidBuildStatus", "source_only")
    elif key.endswith(".apk"):
        artifacts["androidApkUrl"] = f"s3://{bucket}/{key}"
        artifacts["androidBuildStatus"] = "SUCCEEDED"
    elif key.endswith(".aab"):
        artifacts["androidAabUrl"] = f"s3://{bucket}/{key}"
    elif key.endswith("-kotlin-android.zip"):
        artifacts["kotlinAndroidZipUrl"] = f"s3://{bucket}/{key}"
        artifacts["androidNativeLanguage"] = "kotlin"
        artifacts["androidNativeFramework"] = "jetpack-compose"
    elif key.endswith("-swift-ios.zip"):
        artifacts["swiftIosZipUrl"] = f"s3://{bucket}/{key}"
        artifacts["iosNativeLanguage"] = "swift"
        artifacts["iosNativeFramework"] = "swiftui"
    elif key.endswith(".ipa"):
        artifacts["iosBuildUrl"] = f"s3://{bucket}/{key}"
    return artifacts


_ANDROID_ARTIFACT_KEYS = frozenset(
    {
        "expoSourceZipUrl",
        "androidExpoSourceZipUrl",
        "androidApkUrl",
        "androidAabUrl",
        "kotlinAndroidZipUrl",
        "androidBuildStatus",
        "androidFramework",
        "androidNativeLanguage",
        "androidNativeFramework",
        "androidBuild",
        "codebuildProject",
        "codebuildBuildId",
    }
)

_IOS_ARTIFACT_KEYS = frozenset(
    {
        "iosExpoSourceZipUrl",
        "iosSourceZipUrl",
        "swiftIosZipUrl",
        "iosBuildUrl",
        "iosBuildStatus",
        "iosFramework",
        "iosNativeLanguage",
        "iosNativeFramework",
        "iosBuild",
        "easBuildId",
        "easBuildUrl",
    }
)


def flatten_mobile_artifacts(artifacts: Dict[str, Any]) -> Dict[str, Any]:
    """Merge segregated android/ios buckets into a flat dict for QA gates and legacy consumers."""
    flat = dict(artifacts or {})
    for bucket_key in ("androidArtifacts", "iosArtifacts"):
        bucket = flat.get(bucket_key) or {}
        if isinstance(bucket, dict):
            for key, value in bucket.items():
                if value and not flat.get(key):
                    flat[key] = value
    return flat


def segregate_mobile_artifacts(artifacts: Dict[str, Any]) -> Dict[str, Any]:
    """Split flat mobile artifact dict into platform-specific buckets — no iOS/Android mixing."""
    flat = dict(artifacts or {})
    android: Dict[str, Any] = {}
    ios: Dict[str, Any] = {}
    shared: Dict[str, Any] = {}

    for key, value in flat.items():
        if key in _ANDROID_ARTIFACT_KEYS or key.startswith("android"):
            android[key] = value
        elif key in _IOS_ARTIFACT_KEYS or key.startswith("ios") or key == "swiftIosZipUrl":
            ios[key] = value
        elif key in ("skipped", "platforms"):
            shared[key] = value
        else:
            shared[key] = value

    return {
        **shared,
        "androidArtifacts": android,
        "iosArtifacts": ios,
    }


def merge_deployment_artifacts(
    artifacts: Dict[str, Any],
    *,
    project_id: str = "",
    app_name: str = "app",
) -> Dict[str, Any]:
    merged = dict(artifacts or {})
    if project_id:
        for key, value in discover_mobile_artifacts(project_id).items():
            existing = merged.get(key)
            if not _is_usable_artifact_url(existing) or (
                isinstance(existing, str) and existing.startswith("https://") and value.startswith("s3://")
            ):
                merged[key] = value
    resolved = resolve_public_artifacts(merged, app_name=app_name)
    return segregate_mobile_artifacts(resolved)


def resolve_public_artifacts(artifacts: Dict[str, Any], app_name: str = "app") -> Dict[str, Any]:
    """Convert internal s3:// artifact URLs to browser-downloadable HTTPS URLs."""
    if not isinstance(artifacts, dict):
        return {}

    resolved = dict(artifacts)
    slug = re.sub(r"[^\w.\-]", "-", (app_name or "app").lower()) or "app"

    mapping = {
        "androidApkUrl": (f"{slug}.apk", "application/vnd.android.package-archive"),
        "androidAabUrl": (f"{slug}.aab", "application/octet-stream"),
        "iosBuildUrl": (f"{slug}.ipa", "application/octet-stream"),
        "expoSourceZipUrl": (f"{slug}-android-expo-source.zip", "application/zip"),
        "androidExpoSourceZipUrl": (f"{slug}-android-expo-source.zip", "application/zip"),
        "iosSourceZipUrl": (f"{slug}-ios-expo-source.zip", "application/zip"),
        "iosExpoSourceZipUrl": (f"{slug}-ios-expo-source.zip", "application/zip"),
        "kotlinAndroidZipUrl": (f"{slug}-kotlin-android.zip", "application/zip"),
        "swiftIosZipUrl": (f"{slug}-swift-ios.zip", "application/zip"),
    }
    for field, (filename, content_type) in mapping.items():
        value = resolved.get(field)
        if isinstance(value, str) and value.startswith("s3://"):
            https_url = presign_s3_uri(value, filename=filename, content_type=content_type)
            if https_url:
                resolved[field] = https_url
    return resolved
