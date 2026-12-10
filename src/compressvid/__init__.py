"""compressvid: batch video compression with ffmpeg, portable across OSes.

The package version is read from the installed distribution metadata so that
``compressvid --version`` matches what the package manager reports. Running
from an uninstalled source checkout falls back to the version pinned in
``pyproject.toml``.
"""

import os
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("compressvid")
except PackageNotFoundError:
    __version__ = "0.1.0"

# GitHub owner/repo used by update checks. COMPRESSVID_REPO exists so forks can
# point the built-in self-update machinery at their own releases.
REPO_SLUG = os.environ.get("COMPRESSVID_REPO", "Quarta-feira/compressvid")
