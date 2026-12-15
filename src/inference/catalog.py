"""Static approved package catalog and immutable request bytes.

The cloud-facing gateway reads request bytes from this catalog only.  The
catalog contains no question text, DB rows, parameters or user data; every
byte is pre-approved and verified by SHA-256.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class CatalogError(RuntimeError):
    """Invalid or tampered package catalog."""


SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class ApprovedRequest:
    index: int
    file_path: Path
    sha256: str
    content_type: str


@dataclass(frozen=True)
class ApprovedPackage:
    package_id: str
    version: str
    directory: Path
    requests: tuple[ApprovedRequest, ...]
    test_response_path: Path | None
    document: dict[str, Any]

    def load_request_bytes(self, request: ApprovedRequest) -> bytes:
        """Read a request body from disk and verify it byte-for-byte."""
        try:
            data = self.request_file_bytes(request)
        except OSError as exc:
            raise CatalogError(f"Cannot read approved body: {request.file_path}") from exc
        if _sha256(data) != request.sha256:
            raise CatalogError(
                f"Approved body hash mismatch for {request.file_path.name}; sending blocked"
            )
        return data

    @staticmethod
    def request_file_bytes(request: ApprovedRequest) -> bytes:
        return request.file_path.read_bytes()

    def load_test_response(self) -> bytes:
        if self.test_response_path is None:
            raise CatalogError("Package has no test response fixture")
        return self.test_response_path.read_bytes()


class PackageCatalog:
    def __init__(self, packages_dir: Path | str):
        self.packages_dir = Path(packages_dir)
        if not self.packages_dir.is_dir():
            raise CatalogError(f"Packages directory not found: {self.packages_dir}")

    def load(self, package_id: str) -> ApprovedPackage:
        if not SAFE_NAME.match(package_id):
            raise CatalogError("Unsafe package id")
        directory = self.packages_dir / package_id
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            raise CatalogError(f"Package manifest not found: {package_id}")
        try:
            doc = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CatalogError(f"Invalid manifest: {package_id}") from exc
        if not isinstance(doc, dict):
            raise CatalogError("Manifest must be an object")
        for key in ("package_id", "version", "requests"):
            if key not in doc:
                raise CatalogError(f"Manifest missing {key}")
        if doc["package_id"] != package_id:
            raise CatalogError("Manifest package_id mismatch")
        if not isinstance(doc["requests"], list) or not doc["requests"]:
            raise CatalogError("Package must contain at least one approved request")
        requests: list[ApprovedRequest] = []
        for expected_index, item in enumerate(doc["requests"]):
            if not isinstance(item, dict):
                raise CatalogError("Request descriptor must be object")
            if set(item) - {"file", "sha256", "content_type", "index"}:
                raise CatalogError("Unknown request descriptor field")
            if item.get("index", expected_index) != expected_index:
                raise CatalogError("Request indices must be contiguous from 0")
            filename = item.get("file")
            digest = item.get("sha256")
            if not isinstance(filename, str) or Path(filename).name != filename:
                raise CatalogError("Unsafe request file name")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise CatalogError("Invalid request sha256")
            path = directory / filename
            if not path.is_file():
                raise CatalogError(f"Request body file missing: {filename}")
            req = ApprovedRequest(
                index=expected_index,
                file_path=path,
                sha256=digest,
                content_type=str(item.get("content_type", "application/json")),
            )
            # Verify once on load; gateway verifies immediately before send too.
            if _sha256(path.read_bytes()) != digest:
                raise CatalogError(f"Hash mismatch on load: {filename}")
            requests.append(req)
        test_response_path = None
        if "test_response" in doc:
            tr = doc["test_response"]
            if not isinstance(tr, str) or Path(tr).name != tr:
                raise CatalogError("Unsafe test_response path")
            test_response_path = directory / tr
            if not test_response_path.is_file():
                raise CatalogError("Test response fixture missing")
        return ApprovedPackage(
            package_id=package_id,
            version=str(doc["version"]),
            directory=directory,
            requests=tuple(requests),
            test_response_path=test_response_path,
            document=doc,
        )


@dataclass(frozen=True)
class GatewayConfig:
    schema_version: int
    mode: str  # "test" or "live"
    package_id: str
    method: str
    url: str
    headers: dict[str, str]
    auth_env: str | None
    model_slug: str
    connect_timeout_seconds: float
    read_timeout_seconds: float
    max_response_bytes: int
    config_path: Path
    packages_dir: Path
    logs_dir: Path

    @classmethod
    def load(cls, path: Path | str, *, project_root: Path | None = None) -> "GatewayConfig":
        config_path = Path(path)
        try:
            doc = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CatalogError(f"Cannot load gateway config: {config_path}") from exc
        if not isinstance(doc, dict):
            raise CatalogError("Gateway config must be object")
        allowed = {
            "schema_version", "mode", "package_id", "method", "url", "headers",
            "auth_env", "model_slug", "connect_timeout_seconds",
            "read_timeout_seconds", "max_response_bytes", "packages_dir",
            "logs_dir",
        }
        extra = set(doc) - allowed
        if extra:
            raise CatalogError(f"Unknown gateway config keys: {sorted(extra)}")
        if doc.get("schema_version") != 1:
            raise CatalogError("Unsupported gateway config schema_version")
        mode = doc.get("mode")
        if mode not in {"test", "live", "gpu"}:
            raise CatalogError("Gateway mode must be test, gpu or live")
        method = str(doc.get("method", "POST")).upper()
        if method != "POST":
            raise CatalogError("Only POST is approved for cloud requests")
        url = doc.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise CatalogError("Invalid fixed gateway URL")
        if mode == "live" and not url.startswith("https://"):
            raise CatalogError("Live gateway requires https://")
        parts = urlsplit(url)
        if not parts.hostname or parts.username is not None or parts.fragment or parts.port == 0:
            raise CatalogError("Invalid gateway endpoint")
        if mode in {"test", "gpu"}:
            if parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise CatalogError("Test and GPU gateway URLs must be loopback")
            if doc.get("auth_env") is not None:
                raise CatalogError("Local transports cannot receive credentials")
        headers = doc.get("headers", {})
        if not isinstance(headers, dict) or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in headers.items()
        ):
            raise CatalogError("headers must be string mapping")
        lowered = {k.lower() for k in headers}
        if {"authorization", "host", "content-length"} & lowered:
            raise CatalogError("Secret/managed headers must not be in manifest")
        auth_env = doc.get("auth_env")
        if auth_env is not None and not isinstance(auth_env, str):
            raise CatalogError("auth_env must be string or null")
        if mode == "live" and not auth_env:
            raise CatalogError("Live mode requires auth_env name (secret stays in env)")
        root = project_root or config_path.resolve().parents[2]
        packages_dir = Path(doc.get("packages_dir") or (config_path.parent / "packages"))
        if not packages_dir.is_absolute():
            packages_dir = (config_path.parent / packages_dir).resolve()
        logs_dir = Path(doc.get("logs_dir") or (root / "logs"))
        if not logs_dir.is_absolute():
            logs_dir = (config_path.parent / logs_dir).resolve()
        slug = str(doc.get("model_slug", "cloud"))
        if not SAFE_NAME.match(slug):
            raise CatalogError("Unsafe model_slug")
        return cls(
            schema_version=1,
            mode=mode,
            package_id=str(doc.get("package_id", "")),
            method=method,
            url=url,
            headers=dict(headers),
            auth_env=auth_env,
            model_slug=slug,
            connect_timeout_seconds=float(doc.get("connect_timeout_seconds", 5.0)),
            read_timeout_seconds=float(doc.get("read_timeout_seconds", 60.0)),
            max_response_bytes=int(doc.get("max_response_bytes", 4 * 1024 * 1024)),
            config_path=config_path,
            packages_dir=packages_dir,
            logs_dir=logs_dir,
        )
