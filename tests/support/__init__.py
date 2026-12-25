"""Test support; never install this package into Noesis."""

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "runtime/noesis/plugins/python"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))
