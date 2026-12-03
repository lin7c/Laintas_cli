#!/usr/bin/env python3
"""Build immutable official .lapp packages and their static registry."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import paths  # noqa: E402
paths.configure_account("")
from app_marketplace import (  # noqa: E402
    create_publication_archive,
    read_package_manifest,
    stage_official_app,
)

OFFICIAL_NAMES = ("com",)


def main() -> None:
    output = ROOT / "laintas_cli_download" / "public" / "applications"
    packages = output / "official"
    packages.mkdir(parents=True, exist_ok=True)
    entries = []
    drifted = []
    for name in OFFICIAL_NAMES:
        staging = stage_official_app(name)
        try:
            manifest = read_package_manifest(staging)
            version = str(manifest["version"])
            artifact = packages / f"{name}-{version}.lapp"
            candidate = staging.parent / artifact.name
            create_publication_archive(staging, candidate)
            data = candidate.read_bytes()
            if not artifact.exists():
                artifact.write_bytes(data)
            elif artifact.read_bytes() != data:
                drifted.append(f"{name} {version}")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            entries.append({
                "id": f"laintas/{name}",
                "name": manifest.get("name") or name,
                "version": version,
                "description": manifest.get("description", ""),
                "url": f"https://cli.laintas.com/applications/official/{artifact.name}",
                "sha256": digest,
            })
        finally:
            shutil.rmtree(staging.parent, ignore_errors=True)

    (output / "official-registry.json").write_text(
        json.dumps({"schemaVersion": 1, "apps": entries}, indent=2) + "\n",
        encoding="utf-8")
    snapshot = output / "community-snapshot.json"
    if not snapshot.exists():
        snapshot.write_text(
            json.dumps({"schemaVersion": 1, "apps": []}, indent=2) + "\n",
            encoding="utf-8")

    for item in drifted:
        print(f"warning: {item} differs from the published package; kept the "
              f"published bytes. Bump the version to release the change.",
              file=sys.stderr)


if __name__ == "__main__":
    main()
