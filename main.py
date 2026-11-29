#!/usr/bin/env python3
"""Thin entry point (D34c): `python3 main.py [--dry-run | --check | ...]` reaches the same CLI as `linop`.

No logic lives here. The preferred way to start FAI_LinOP is `./setup.sh` (installs uv and the environment)
or `uv run linop`.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from fai_linop.cli import main
except ModuleNotFoundError as exc:  # rich / tomlkit missing in a bare system Python
    sys.stderr.write(
        f"FAI_LinOP: missing Python dependency ({exc.name}). Run ./setup.sh or `uv run linop` instead.\n"
    )
    raise SystemExit(1) from None

if __name__ == "__main__":
    raise SystemExit(main())
