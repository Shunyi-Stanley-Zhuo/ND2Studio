"""Frozen entry point for PyInstaller builds."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from nd2studio.gui import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
