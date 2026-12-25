"""Single source of truth for the laintas-cli version.

Bump this on every release. The download/release flow (build/RELEASE.md) and the
self-updater (updater.py, `/v` command) both read this value, so it must match
the version published in the release `manifest.json`.
"""

__version__ = "2.6.0"  # PEP 440 package version for build tools.
RELEASE_NAME = f"Laintas CLI v{__version__}"
RELEASE_TAG = f"v{__version__}"
