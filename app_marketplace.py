"""Marketplace for hosted /app applications: catalog, package, install, remove.

Official listings live on cli.laintas.com beside the plugin market. A
``.lapp`` file is a ZIP of the application directory (``app.json`` plus the
files the command runs). Installation unpacks into
``~/.laintas/app-packages/<name>/`` and writes a host manifest to
``~/.laintas/apps/<name>.json``. Install does not grant trust; ``/app trust``
is still required before start.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import app_host

try:
    from version import __version__ as _cli_version
except Exception:
    _cli_version = "0.0.0"


ARCHIVE_SUFFIX = ".lapp"
OFFICIAL_REGISTRY_URL = os.environ.get(
    "LAINTAS_OFFICIAL_APP_REGISTRY",
    "https://cli.laintas.com/applications/official-registry.json")
COMMUNITY_REGISTRY_ORIGIN = os.environ.get(
    "LAINTAS_COMMUNITY_APP_ORIGIN",
    "https://cli.laintas.com").rstrip("/")
MAX_REMOTE_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_REGISTRY_BYTES = 1024 * 1024
MAX_ARCHIVE_FILES = 400
MAX_UNPACKED_BYTES = 40 * 1024 * 1024

_OFFICIAL_ID = re.compile(r"^laintas/([a-z0-9][a-z0-9._-]{0,31})$")
_COMMUNITY_ID = re.compile(
    r"^@([a-z0-9][a-z0-9-]{1,38}[a-z0-9])/"
    r"([a-z0-9][a-z0-9-]{0,62}[a-z0-9])$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+")
_UNMANAGED = frozenset({
    "__pycache__", "node_modules", ".git", ".auth", ".laintas",
})
_PACKAGE_ONLY_FIELDS = frozenset({
    "schemaVersion", "version", "entrypoint", "author", "license",
    "minCliVersion", "install",
})
_HOST_FIELDS = frozenset({
    "name", "description", "command", "prompt", "persistence", "port",
    "app_url", "session_tools", "auto_approve", "max_sessions",
    "session_idle_minutes", "agent", "agents", "terminals",
})


@dataclass
class InstallResult:
    ok: bool
    message: str
    name: str = ""
    version: str = ""
    integrity: str = ""
    source: str = ""


def package_root(name: Optional[str] = None) -> Path:
    """Durable install location, independent of the CLI source tree."""
    root = app_host.package_dir()
    return root if name is None else root / name


def _escape_markup(value: Any) -> str:
    try:
        from rich.markup import escape
        return escape(str(value))
    except Exception:
        return str(value).replace("[", "\\[")


def _version_tuple(value: str) -> tuple:
    parts = []
    for chunk in str(value or "").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append((0, int(digits)) if digits == chunk and digits else (1, chunk))
    return tuple(parts)


def read_package_manifest(directory: Path) -> dict:
    path = directory / "app.json"
    return json.loads(path.read_text(encoding="utf-8"))


def validate_package_manifest(value: dict, directory_name: str = "") -> list[str]:
    errors: list[str] = []
    if not isinstance(value, dict):
        return ["package manifest is not a JSON object"]
    if value.get("schemaVersion") != 1:
        errors.append(f"unsupported schemaVersion: {value.get('schemaVersion')!r} (expected 1)")
        return errors
    unknown = set(value) - _PACKAGE_ONLY_FIELDS - _HOST_FIELDS
    if unknown:
        errors.append(f"unknown field(s): {', '.join(sorted(unknown))}")
    name = value.get("name")
    if not isinstance(name, str) or not app_host.APP_NAME_RE.fullmatch(name):
        errors.append("name must match [a-z0-9][a-z0-9._-]{0,31}")
    elif name in app_host.RESERVED_APP_NAMES:
        errors.append(f"'{name}' is reserved")
    if directory_name and name != directory_name:
        errors.append(
            f"manifest name ({name!r}) must match directory name ({directory_name!r})")
    version = value.get("version", "")
    if not _SEMVER.match(str(version)):
        errors.append("version must look like semver (e.g. 1.0.0)")
    entrypoint = value.get("entrypoint", "server.py")
    if not isinstance(entrypoint, str) or not entrypoint or entrypoint.startswith("/"):
        errors.append("entrypoint must be a relative path")
    else:
        parts = Path(entrypoint).parts
        if ".." in parts or parts[:1] == ("",):
            errors.append("entrypoint must be a relative path inside the package")
    min_ver = str(value.get("minCliVersion") or "")
    if min_ver and _version_tuple(min_ver) > _version_tuple(_cli_version):
        errors.append(
            f"application requires laintas-cli >= {min_ver}, but this is v{_cli_version}")
    return errors


def host_manifest_payload(package: dict, *, command: str = "") -> dict:
    """Host-manifest fields only — ~/.laintas/apps rejects unknown keys."""
    payload = {key: package[key] for key in _HOST_FIELDS if key in package}
    payload["name"] = package["name"]
    if command:
        payload["command"] = command
    elif not payload.get("command"):
        entry = str(package.get("entrypoint") or "server.py")
        payload["command"] = f'"$LAINTAS_PYTHON" "$LAINTAS_APP_ROOT/{entry}"'
    return payload


def default_command(package: dict) -> str:
    command = package.get("command")
    if isinstance(command, str) and command.strip():
        return command.strip()
    entry = str(package.get("entrypoint") or "server.py")
    return f'"$LAINTAS_PYTHON" "$LAINTAS_APP_ROOT/{entry}"'


def compute_integrity(directory: Path) -> str:
    hashes: list[tuple[str, str]] = []
    for file_path in sorted(directory.rglob("*")):
        if file_path.is_file() and not file_path.is_symlink():
            rel = file_path.relative_to(directory)
            if any(part in _UNMANAGED for part in rel.parts):
                continue
            digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
            hashes.append((rel.as_posix(), digest))
    combined = "\n".join(f"{rel}:{digest}" for rel, digest in hashes)
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def _safe_extract_zip(data: bytes, target: Path) -> None:
    root = target.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ARCHIVE_FILES:
            raise RuntimeError(
                f"Application archive contains more than {MAX_ARCHIVE_FILES} entries.")
        if sum(entry.file_size for entry in entries) > MAX_UNPACKED_BYTES:
            raise RuntimeError("Application archive exceeds the unpacked size limit.")
        for entry in entries:
            destination = (target / entry.filename).resolve()
            if root not in destination.parents and destination != root:
                raise RuntimeError(f"Unsafe archive path: {entry.filename}")
            if entry.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, open(destination, "wb") as output:
                    shutil.copyfileobj(source, output)


def _iter_package_files(source_dir: Path):
    for file_path in sorted(source_dir.rglob("*")):
        if (not file_path.is_file() or file_path.is_symlink()
                or file_path.suffix in {".pyc", ".pyo"}):
            continue
        relative = file_path.relative_to(source_dir)
        if any(part in _UNMANAGED for part in relative.parts):
            continue
        yield file_path, relative


def create_publication_archive(source_dir: Path, output: Path) -> Path:
    """Pack an application directory into a reproducible ``.lapp`` archive."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for file_path, relative in _iter_package_files(source_dir):
            if relative.as_posix() == "app.json":
                manifest = read_package_manifest(source_dir)
                manifest.pop("install", None)
                data = (json.dumps(manifest, indent=2, ensure_ascii=False)
                        + "\n").encode("utf-8")
            else:
                data = file_path.read_bytes()
            info = zipfile.ZipInfo(relative.as_posix(), (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return output


def stage_official_app(name: str, bundled_root: Optional[Path] = None) -> Path:
    """Build a self-contained staging directory from a bundled application.

    The host manifest at ``bundled_apps/<name>.json`` still points at the CLI
    tree so the in-tree copy keeps working. The packaged ``app.json`` uses
    ``$LAINTAS_APP_ROOT`` so an installed copy does not depend on that tree.
    """
    root = Path(bundled_root) if bundled_root else app_host.bundled_manifest_dir()
    source_files = root / name
    host_path = root / f"{name}.json"
    if not source_files.is_dir() or not host_path.is_file():
        raise RuntimeError(f"Bundled application {name!r} was not found.")
    host = json.loads(host_path.read_text(encoding="utf-8"))
    package_meta_path = source_files / "app.json"
    if package_meta_path.is_file():
        package = read_package_manifest(source_files)
    else:
        package = {
            "schemaVersion": 1,
            "name": host.get("name") or name,
            "version": "0.1.0",
            "entrypoint": "server.py",
            **{key: host[key] for key in _HOST_FIELDS if key in host},
        }
    package["command"] = default_command(package)
    staging_root = Path(tempfile.mkdtemp(prefix=f".lapp-stage-{name}-"))
    staging = staging_root / name
    shutil.copytree(
        source_files, staging,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".git"))
    (staging / "app.json").write_text(
        json.dumps(package, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    return staging


def _fetch_registry_json(url: str, list_key: str = "apps") -> dict:
    import requests

    try:
        with requests.get(url, timeout=15, stream=True) as response:
            response.raise_for_status()
            declared = response.headers.get("Content-Length")
            if declared and int(declared) > MAX_REGISTRY_BYTES:
                raise RuntimeError("Application registry exceeds the 1 MB limit.")
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_content(64 * 1024):
                if not chunk:
                    continue
                size += len(chunk)
                if size > MAX_REGISTRY_BYTES:
                    raise RuntimeError("Application registry exceeds the 1 MB limit.")
                chunks.append(chunk)
        value = json.loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("Application registry returned invalid JSON.") from exc
    except (TypeError, ValueError) as exc:
        raise RuntimeError("Application registry returned an invalid response.") from exc
    if not isinstance(value, dict) or not isinstance(value.get(list_key), list):
        raise RuntimeError("Application registry has an invalid document shape.")
    return value


def _unwrap_staging(staging: Path) -> Path:
    entries = [path for path in staging.iterdir() if not path.name.startswith(".")]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return staging


class AppMarketplace:
    """Install, remove, and browse hosted applications from the official market."""

    def __init__(self, console=None):
        self._console = console

    def _print(self, message: str = "") -> None:
        if self._console is not None:
            self._console.print(message)
        else:
            print(message)

    @staticmethod
    def detect_source(source: str) -> str:
        if source.startswith(("http://", "https://")):
            return "url"
        path = Path(source)
        if path.is_dir():
            return "local-dir"
        if path.is_file() and path.suffix == ARCHIVE_SUFFIX:
            return "local-archive"
        return "marketplace"

    def list_available(self, source: str = "all", query: str = "") -> list[dict]:
        source = str(source or "all").strip().lower()
        if source not in {"all", "official", "community"}:
            raise ValueError("Source must be all, official, or community.")
        needle = str(query or "").strip().casefold()
        results: list[dict] = []

        if source in {"all", "official"}:
            registry = _fetch_registry_json(OFFICIAL_REGISTRY_URL, "apps")
            for raw in registry.get("apps", []):
                if not isinstance(raw, dict):
                    continue
                identifier = str(raw.get("id") or "")
                if not _OFFICIAL_ID.fullmatch(identifier):
                    continue
                results.append({
                    "id": identifier,
                    "name": str(raw.get("name") or identifier.split("/", 1)[-1]),
                    "version": str(raw.get("version") or ""),
                    "description": str(raw.get("description") or ""),
                    "source": "official",
                })

        if source in {"all", "community"}:
            url = f"{COMMUNITY_REGISTRY_ORIGIN}/api/apps/community?limit=200"
            try:
                registry = _fetch_registry_json(url, "apps")
            except Exception:
                if source == "community":
                    raise
                registry = {"apps": []}
            latest: dict[str, dict] = {}
            for candidate in registry.get("apps", []):
                if not isinstance(candidate, dict):
                    continue
                identifier = str(candidate.get("id") or "")
                if not _COMMUNITY_ID.fullmatch(identifier):
                    continue
                previous = latest.get(identifier)
                try:
                    published = float(candidate.get("publishedAt") or 0)
                    previous_published = float((previous or {}).get("publishedAt") or 0)
                except (TypeError, ValueError):
                    published = previous_published = 0
                if previous is None or published > previous_published:
                    latest[identifier] = candidate
            for raw in latest.values():
                identifier = str(raw.get("id") or "")
                manifest = raw.get("manifest")
                manifest = manifest if isinstance(manifest, dict) else {}
                results.append({
                    "id": identifier,
                    "name": str(manifest.get("displayName") or raw.get("slug")
                                or identifier.split("/", 1)[-1]),
                    "version": str(raw.get("version") or ""),
                    "description": str(manifest.get("summary")
                                       or manifest.get("description") or ""),
                    "source": "community",
                })

        if needle:
            results = [item for item in results if needle in " ".join((
                item["id"], item["name"], item["description"],
                item["version"], item["source"],
            )).casefold()]
        return sorted(results, key=lambda item: (
            item["source"] != "official", item["id"].casefold(),
            _version_tuple(item["version"])))

    def install(self, source: str, *, force: bool = False) -> InstallResult:
        kind = self.detect_source(source)
        try:
            if kind == "local-dir":
                return self._install_from_directory(Path(source), force=force)
            if kind == "local-archive":
                return self._install_from_archive(Path(source), force=force)
            if kind == "url":
                return self._install_from_url(source, force=force)
            if source.startswith("@"):
                return InstallResult(
                    ok=False,
                    message="Community applications are not published yet. "
                            "Install an official app with /app install laintas/<name>, "
                            "or a local .lapp / directory.")
            return self._install_official(source, force=force)
        except Exception as exc:
            return InstallResult(ok=False, message=str(exc))

    def uninstall(self, name: str) -> tuple[bool, str]:
        if not app_host.APP_NAME_RE.fullmatch(name or ""):
            return False, f"Invalid application name {name!r}."
        target = package_root(name)
        manifest_path = app_host.user_manifest_dir() / f"{name}.json"
        installed = target.is_dir() and (target / "app.json").is_file()
        has_user_manifest = manifest_path.is_file()
        if not installed and not has_user_manifest:
            return False, f"No installed application named {name!r} was found."
        if has_user_manifest and not installed:
            # A hand-written user manifest is not a market install.
            return False, (
                f"'{name}' has a user manifest but no market package. "
                "Remove the file in ~/.laintas/apps/ yourself if you no longer need it.")
        shutil.rmtree(target, ignore_errors=True)
        try:
            manifest_path.unlink()
        except OSError:
            pass
        app_host.revoke(name)
        return True, f"Removed {name}."

    def _install_official(self, identifier: str, *, force: bool) -> InstallResult:
        official_id = identifier if "/" in identifier else f"laintas/{identifier}"
        if not _OFFICIAL_ID.fullmatch(official_id):
            return InstallResult(
                ok=False,
                message=f"No official application named {official_id!r} was found. "
                        "Community applications must use @author/slug.")
        registry = _fetch_registry_json(OFFICIAL_REGISTRY_URL, "apps")
        item = next((entry for entry in registry.get("apps", [])
                     if isinstance(entry, dict) and entry.get("id") == official_id),
                    None)
        if item is None:
            return InstallResult(
                ok=False,
                message=f"No official application named {official_id!r} was found. "
                        "Community applications must use @author/slug.")
        url = str(item.get("url") or "")
        expected_sha = str(item.get("sha256") or "").lower()
        if not url.startswith("https://") or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            raise RuntimeError("Official application registry entry is invalid.")
        self._print(f"[dim]Downloading {official_id}…[/dim]")
        data = _download_bytes(url, MAX_REMOTE_ARCHIVE_BYTES)
        if hashlib.sha256(data).hexdigest() != expected_sha:
            raise RuntimeError("Official application does not match the registry SHA-256.")
        with tempfile.TemporaryDirectory(prefix=".lapp-official-") as tmp:
            staging = Path(tmp) / "content"
            _safe_extract_zip(data, staging)
            staging = _unwrap_staging(staging)
            manifest = read_package_manifest(staging)
            if manifest.get("name") != official_id.split("/", 1)[1]:
                raise RuntimeError("Official package identity does not match the registry.")
            if (item.get("version")
                    and str(manifest.get("version")) != str(item.get("version"))):
                raise RuntimeError("Official package version does not match the registry.")
            return self._install_staged(
                staging, force=force,
                source_label=f"official:{official_id}@{item.get('version', '')}")

    def _install_from_directory(self, source: Path, *, force: bool) -> InstallResult:
        if not source.is_dir():
            return InstallResult(ok=False, message=f"Not a directory: {source}")
        return self._install_staged(
            source, force=force, source_label=f"local:{source}")

    def _install_from_archive(self, source: Path, *, force: bool) -> InstallResult:
        if not source.is_file():
            return InstallResult(ok=False, message=f"Not a file: {source}")
        with tempfile.TemporaryDirectory(prefix=".lapp-install-") as tmp:
            staging = Path(tmp) / "content"
            _safe_extract_zip(source.read_bytes(), staging)
            return self._install_staged(
                _unwrap_staging(staging), force=force,
                source_label=f"archive:{source}")

    def _install_from_url(self, url: str, *, force: bool) -> InstallResult:
        self._print(f"[dim]Downloading {url}…[/dim]")
        data = _download_bytes(url, MAX_REMOTE_ARCHIVE_BYTES)
        with tempfile.TemporaryDirectory(prefix=".lapp-url-") as tmp:
            staging = Path(tmp) / "content"
            _safe_extract_zip(data, staging)
            return self._install_staged(
                _unwrap_staging(staging), force=force, source_label=f"url:{url}")

    def _install_staged(self, staging: Path, *, force: bool,
                        source_label: str) -> InstallResult:
        manifest_path = staging / "app.json"
        if not manifest_path.is_file():
            return InstallResult(ok=False, message="No app.json found in the package.")
        try:
            package = read_package_manifest(staging)
        except ValueError as exc:
            return InstallResult(ok=False, message=f"Invalid package manifest: {exc}")
        errors = validate_package_manifest(package, "")
        if errors:
            return InstallResult(
                ok=False,
                message="Package manifest validation failed:\n  " + "\n  ".join(errors))

        command = default_command(package)
        host_payload = host_manifest_payload(package, command=command)
        host, reason = app_host.parse_manifest(host_payload, str(manifest_path), "user")
        if host is None:
            return InstallResult(ok=False, message=f"Host manifest is invalid: {reason}")

        name = host.name
        version = str(package.get("version") or "")
        entry = str(package.get("entrypoint") or "server.py")
        entry_path = staging / entry
        if not entry_path.is_file() or entry_path.is_symlink():
            return InstallResult(ok=False, message=f"Entrypoint {entry} is missing.")

        target = package_root(name)
        manifest_file = app_host.user_manifest_dir() / f"{name}.json"
        if (target.exists() or manifest_file.exists()) and not force:
            existing_version = ""
            existing_meta = target / "app.json"
            if existing_meta.is_file():
                try:
                    existing_version = str(read_package_manifest(target).get("version") or "")
                except (OSError, ValueError):
                    existing_version = ""
            if existing_version and _version_tuple(version) <= _version_tuple(existing_version):
                return InstallResult(
                    ok=False,
                    message=f"{name} v{existing_version} is already installed.\n"
                            "  Use --force to replace it.")
            if manifest_file.exists() and not (target / "app.json").is_file():
                return InstallResult(
                    ok=False,
                    message=f"A user manifest for {name} already exists at {manifest_file}.\n"
                            "  Use --force to replace it with this package.")

        integrity = compute_integrity(staging)
        app_host._ensure_private_dir(package_root())
        app_host._ensure_private_dir(app_host.user_manifest_dir())

        backup = target.with_name(f".{target.name}.old")
        manifest_backup = manifest_file.with_name(f".{manifest_file.name}.old")
        shutil.rmtree(backup, ignore_errors=True)
        try:
            manifest_backup.unlink()
        except OSError:
            pass
        if target.exists():
            os.replace(target, backup)
        if manifest_file.exists():
            os.replace(manifest_file, manifest_backup)
        try:
            shutil.copytree(staging, target, symlinks=False)
            installed = read_package_manifest(target)
            installed["install"] = {
                "source": source_label,
                "installedAt": _now_iso(),
                "integrity": integrity,
            }
            (target / "app.json").write_text(
                json.dumps(installed, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
            # Re-validate the host manifest that will actually be discovered.
            written = host_manifest_payload(installed, command=command)
            parsed, reason = app_host.parse_manifest(
                written, str(manifest_file), "user")
            if parsed is None:
                raise RuntimeError(f"Host manifest is invalid: {reason}")
            manifest_file.write_text(
                json.dumps(written, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
            os.chmod(manifest_file, 0o600)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            try:
                manifest_file.unlink()
            except OSError:
                pass
            if backup.exists():
                os.replace(backup, target)
            if manifest_backup.exists():
                os.replace(manifest_backup, manifest_file)
            raise
        shutil.rmtree(backup, ignore_errors=True)
        try:
            manifest_backup.unlink()
        except OSError:
            pass
        # A replacement package has a different digest; drop stale trust.
        app_host.revoke(name)
        return InstallResult(
            ok=True, name=name, version=version, integrity=integrity,
            source=source_label,
            message=(
                f"Installed {name} v{version} ({integrity[:12]}). "
                f"It is not trusted yet. Review it with /app trust {name} "
                "before /app start."))


def _download_bytes(url: str, limit: int) -> bytes:
    import requests
    with requests.get(url, timeout=120, stream=True) as response:
        response.raise_for_status()
        chunks = []
        size = 0
        for chunk in response.iter_content(256 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > limit:
                raise RuntimeError("Application download exceeds the size limit.")
            chunks.append(chunk)
    return b"".join(chunks)


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
