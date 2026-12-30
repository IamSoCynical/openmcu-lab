"""CLI wrapper: python tools/fetch_asset.py {add,verify} ... (core logic in openmcu/assets.py)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openmcu.assets import main

if __name__ == "__main__":
    raise SystemExit(main())
