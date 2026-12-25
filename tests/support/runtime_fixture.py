"""A small stand-in for the Noesis folder; no vendor binaries are used."""

import json
import sys
from pathlib import Path

from . import ROOT


if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
import noesis_runtime as runtime


def make_runtime_fixture(directory):
    project = Path(directory) / "project"
    noesis = project / "runtime/noesis"
    for name in runtime.DISTRIBUTION_DIRECTORIES:
        (noesis / name).mkdir(parents=True)
    plugin = {runtime.PLUGIN_DIRECTORY + "/" + name for name in runtime.PLUGIN_FILES}
    for relative in plugin | set(runtime.ROOT_FILES + runtime.CRITICAL_FILES):
        path = noesis / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(("synthetic: " + relative).encode("utf-8"))
    (noesis / "ReadMe.txt").write_text("This is Noesis version 4.474.\n", encoding="utf-8")
    inventory = runtime.distribution_inventory(noesis)
    lock = {
        "schema": 1, "version": "4.474", "entrypoint": "Noesis64.exe",
        "inventory_policy": runtime.INVENTORY_POLICY,
        "distribution": runtime.inventory_summary(inventory),
        "critical_files": {name: inventory[name] for name in runtime.CRITICAL_FILES},
    }
    (project / "runtime.lock.json").write_text(json.dumps(lock), encoding="utf-8")
    return project
