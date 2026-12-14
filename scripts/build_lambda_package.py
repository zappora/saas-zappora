"""
Build the zappora-platform-api Lambda package for the Lambda runtime (Linux x86_64, CPython 3.12).

Why this exists: building with the host interpreter (Windows) produced Windows
binaries and dropped the Razorpay ``pkg_resources`` patch, which took the
platform API down (Step 9 outage). This script always targets the Lambda
platform, applies the patch, and refuses to emit a package that cannot import.

Usage:
    python scripts/build_lambda_package.py [--output build/zappora-platform-api.zip]

Prints the zip path and its base64 SHA256 (the value Lambda reports as CodeSha256).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "zappora-backend"
RAZORPAY_PATCH = ROOT / "scripts" / "lambda_patches" / "razorpay_1.4.1_client.py"
RAZORPAY_VERSION = "1.4.1"

SOURCE_DIRS = (
    "api", "services", "agents", "handlers", "sf1", "sf2", "tenant_runtime", "compliance",
    "identity", "store", "provisioning", "compilers", "schema", "config", "workers",
)
ROOT_MODULES = ("index.py", "router.py", "sf2_trigger.py", "sf2_sqs_consumer.py", "sf2_queue_consumer.py")
REQUIRED_FILES = ("index.py", "router.py", "sf2_queue_consumer.py", "razorpay/client.py")
PIP_TARGET_FLAGS = (
    "--platform", "manylinux2014_x86_64",
    "--python-version", "3.12",
    "--implementation", "cp",
    "--only-binary=:all:",
)
_PKG_RESOURCES_IMPORT = re.compile(r"^\s*(import|from)\s+pkg_resources\b", re.M)


def _install_dependencies(build_dir: Path) -> None:
    cmd = [
        sys.executable, "-m", "pip", "install", "-q", "--no-compile", "--disable-pip-version-check",
        "-r", str(BACKEND / "requirements.txt"), "-t", str(build_dir), *PIP_TARGET_FLAGS,
    ]
    subprocess.run(cmd, check=True)


def _copy_sources(build_dir: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "package", "package-distributed")
    for name in SOURCE_DIRS:
        src = BACKEND / name
        if src.is_dir():
            shutil.copytree(src, build_dir / name, dirs_exist_ok=True, ignore=ignore)
    for name in ROOT_MODULES:
        src = BACKEND / name
        if src.is_file():
            shutil.copy2(src, build_dir / name)
    plan_arch = ROOT / "config" / "plan-architecture.json"
    if plan_arch.is_file():
        (build_dir / "config").mkdir(exist_ok=True)
        shutil.copy2(plan_arch, build_dir / "config" / "plan-architecture.json")
    # Prebuilt tenant web shell (services/nextjs_deploy_service.tenant_web_dist_dir) and runtime sources
    # for the ProductionQA static asset check (sf2/production_e2e_gate.validate_runtime_assets).
    tenant_web_out = ROOT / "tenant-web" / "out"
    if (tenant_web_out / "index.html").is_file():
        shutil.copytree(tenant_web_out, build_dir / "tenant_web_dist", dirs_exist_ok=True)
    runtime_src = ROOT / "frontend" / "runtime"
    if runtime_src.is_dir():
        shutil.copytree(runtime_src, build_dir / "frontend" / "runtime", dirs_exist_ok=True, ignore=ignore)


def _apply_razorpay_patch(build_dir: Path) -> None:
    installed = list(build_dir.glob("razorpay-*.dist-info"))
    if not installed or not installed[0].name.startswith(f"razorpay-{RAZORPAY_VERSION}."):
        raise RuntimeError(
            f"Razorpay patch targets {RAZORPAY_VERSION}; installed: {[p.name for p in installed]}. "
            "Update scripts/lambda_patches before bumping razorpay."
        )
    shutil.copy2(RAZORPAY_PATCH, build_dir / "razorpay" / "client.py")


def validate_package(build_dir: Path) -> None:
    """Raise RuntimeError if the build tree would fail to import on Lambda."""
    problems: List[str] = []
    for rel in REQUIRED_FILES:
        if not (build_dir / rel).is_file():
            problems.append(f"missing {rel}")
    client = build_dir / "razorpay" / "client.py"
    if client.is_file() and _PKG_RESOURCES_IMPORT.search(client.read_text(encoding="utf-8")):
        problems.append("razorpay/client.py imports pkg_resources (not in Lambda python3.12)")
    windows = [
        p.relative_to(build_dir).as_posix()
        for p in build_dir.rglob("*")
        if p.suffix == ".pyd" or "win_amd64" in p.name or "win32" in p.name
    ]
    if windows:
        problems.append(f"Windows binaries present: {windows[:5]}")
    if problems:
        raise RuntimeError("Lambda package validation failed: " + "; ".join(problems))


def _write_zip(build_dir: Path, output_zip: Path) -> None:
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    if output_zip.exists():
        output_zip.unlink()
    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(build_dir.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                zf.write(path, path.relative_to(build_dir).as_posix())


def code_sha256(zip_path: Path) -> str:
    """Base64 SHA256, the same format Lambda reports as CodeSha256."""
    return base64.b64encode(hashlib.sha256(zip_path.read_bytes()).digest()).decode()


def build(output_zip: Path) -> Path:
    build_dir = output_zip.parent / "lambda-build"
    if build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True)
    _install_dependencies(build_dir)
    _copy_sources(build_dir)
    _apply_razorpay_patch(build_dir)
    validate_package(build_dir)
    _write_zip(build_dir, output_zip)
    return output_zip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--output", default=str(ROOT / "build" / "zappora-platform-api.zip"))
    args = parser.parse_args()
    try:
        zip_path = build(Path(args.output).resolve())
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"BUILD FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"ZIP={zip_path}")
    print(f"SHA256={code_sha256(zip_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
