"""Bootstrap import paths so any test module runs standalone under unittest."""

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SRC_DIR = TESTS_DIR.parent / "src"

# Add tests/ for sibling helpers (privacy_scanner) and src/ so SRC_DIR ends up first.
for path in (TESTS_DIR, SRC_DIR):
    text = str(path)
    if text not in sys.path:
        sys.path.insert(0, text)
