"""Launcher for ``python3 -I``: isolated mode ignores the script directory, so add it explicitly."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from openmedia_updater.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
