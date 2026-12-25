"""The pinned Noesis distribution and the plugin that sits in it."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from datetime import datetime, timezone
import uuid


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
INVENTORY_POLICY = "noesis-distribution-v1"
ROOT_FILES = (
    "Noesis.exe", "Noesis64.exe", "noesis.dll", "noegl_opengl.dll",
    "noesiskinect.dll", "ReadMe.txt", "pluginsource.zip",
)
DISTRIBUTION_DIRECTORIES = ("noex64", "plugins", "optionalplugins", "scenes")
PLUGIN_DIRECTORY = "plugins/python"
# This project's own files among those of Noesis, and what each computer adds.
PLUGIN_FILES = (
    "fmt_nd_pak.py", "inc_nd_anim.py", "inc_nd_skeleton.py", "inc_nd_rig.py",
    "inc_nd_modelparts.py", "inc_nd_config.py", "NDPartPresets.json", "NDConfig.example.json",
)
LOCAL_PLUGIN_FILES = ("NDConfig.json", "NDTextureHashes.json", "NDRawDataStarts.json")
CRITICAL_FILES = (
    "Noesis64.exe", "ReadMe.txt", "noex64/noesis.dll", "noex64/noegl_opengl.dll",
    "plugins/x64/NoesisPython.dll", "plugins/x64/autodesk_fbx.dll",
    "plugins/x64/noesis_misc.dll", "plugins/python/core321.zip",
    "plugins/python/inc_noesis.py", "plugins/python/noewin.py",
)


class RuntimeCheckError(Exception):
    pass


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def run_identifier():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]


def file_record(path):
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"size": size, "sha256": digest.hexdigest()}


def reject_link(path):
    path = Path(path)
    if path.is_symlink():
        raise RuntimeCheckError("symlinks are not allowed here: " + str(path))
    if path.exists():
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
        if attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024):
            raise RuntimeCheckError("reparse points are not allowed here: " + str(path))


def checked_child(root, relative):
    root = Path(root).absolute()
    reject_link(root)
    parts = Path(relative).parts
    if not parts or Path(relative).is_absolute() or ".." in parts:
        raise RuntimeCheckError("unsafe workspace-relative path: " + str(relative))
    current = root
    for part in parts:
        current = current / part
        reject_link(current)
    resolved = current.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError:
        raise RuntimeCheckError("path escapes its workspace: " + str(current))
    return resolved


def runtime_directory(root):
    return checked_child(root, "runtime/noesis")


def plugin_directory(root):
    return checked_child(runtime_directory(root), PLUGIN_DIRECTORY)


def distribution_inventory(directory):
    directory = Path(directory).absolute()
    reject_link(directory)
    if not directory.is_dir():
        raise RuntimeCheckError("Noesis directory does not exist: " + str(directory))
    inventory = {}
    for relative in ROOT_FILES:
        path = checked_child(directory, relative)
        if not path.is_file():
            raise RuntimeCheckError("required runtime file is missing: " + relative)
        inventory[relative] = file_record(path)
    excluded = {PLUGIN_DIRECTORY + "/" + name for name in PLUGIN_FILES + LOCAL_PLUGIN_FILES}
    for relative in DISTRIBUTION_DIRECTORIES:
        base = checked_child(directory, relative)
        if not base.is_dir():
            raise RuntimeCheckError("required runtime directory is missing: " + relative)
        for current, directories, filenames in os.walk(str(base), followlinks=False):
            for name in directories:
                reject_link(Path(current) / name)
            directories[:] = sorted(name for name in directories if name != "__pycache__")
            for name in sorted(filenames):
                path = Path(current) / name
                reject_link(path)
                key = path.relative_to(directory.resolve()).as_posix()
                if key in excluded or path.suffix.lower() in (".pyc", ".pyo"):
                    continue
                if not path.is_file():
                    raise RuntimeCheckError("unexpected non-file in runtime: " + str(path))
                inventory[key] = file_record(path)
    return inventory


def inventory_summary(inventory):
    rows = [[name, values["size"], values["sha256"]]
            for name, values in sorted(inventory.items())]
    canonical = json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return {
        "sha256": hashlib.sha256(canonical).hexdigest(),
        "files": len(rows),
        "bytes": sum(values["size"] for values in inventory.values()),
    }


def load_lock(root):
    path = checked_child(root, "runtime.lock.json")
    with path.open("r", encoding="utf-8") as source:
        lock = json.load(source)
    if not isinstance(lock, dict) or lock.get("schema") != 1:
        raise RuntimeCheckError("unsupported runtime.lock.json schema")
    if lock.get("inventory_policy") != INVENTORY_POLICY or lock.get("entrypoint") != "Noesis64.exe":
        raise RuntimeCheckError("unsupported runtime inventory policy or entrypoint")
    if not isinstance(lock.get("version"), str):
        raise RuntimeCheckError("runtime version must be a string")
    summary = lock.get("distribution", {})
    if not isinstance(summary, dict) or not isinstance(summary.get("sha256"), str) \
            or not re.fullmatch("[0-9a-f]{64}", summary["sha256"]):
        raise RuntimeCheckError("runtime distribution fingerprint is missing or invalid")
    critical = lock.get("critical_files", {})
    if not isinstance(critical, dict) or set(critical) != set(CRITICAL_FILES):
        raise RuntimeCheckError("runtime lock must contain every critical file")
    for values in critical.values():
        if not isinstance(values, dict) or not isinstance(values.get("sha256"), str) \
                or not re.fullmatch("[0-9a-f]{64}", values["sha256"]):
            raise RuntimeCheckError("invalid critical runtime file fingerprint")
    return lock


def verify_distribution(directory, lock):
    inventory = distribution_inventory(directory)
    for relative in CRITICAL_FILES:
        if inventory.get(relative) != lock["critical_files"][relative]:
            raise RuntimeCheckError("pinned runtime file differs: " + relative)
    if inventory_summary(inventory) != lock["distribution"]:
        raise RuntimeCheckError("the Noesis files differ from runtime.lock.json")
    first_line = (Path(directory) / "ReadMe.txt").read_text(encoding="utf-8", errors="replace").splitlines()[0]
    if first_line != "This is Noesis version " + lock["version"] + ".":
        raise RuntimeCheckError("Noesis version does not match its pinned ReadMe")
    return inventory


def verify_runtime(root, lock=None):
    lock = load_lock(root) if lock is None else lock
    directory = runtime_directory(root)
    inventory = verify_distribution(directory, lock)
    allowed = set(ROOT_FILES + DISTRIBUTION_DIRECTORIES)
    unexpected = sorted(path.name for path in directory.iterdir() if path.name not in allowed)
    if unexpected:
        raise RuntimeCheckError("unexpected files at runtime root: " + ", ".join(unexpected))
    return inventory


def write_json_atomic(path, value):
    path = Path(path)
    reject_link(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as destination:
            json.dump(value, destination, ensure_ascii=False, indent=2)
            destination.write("\n")
        os.replace(str(temporary), str(path))
    finally:
        if temporary.exists():
            temporary.unlink()


def plugin_records(root):
    records = {}
    for name in PLUGIN_FILES:
        path = checked_child(plugin_directory(root), name)
        if not path.is_file():
            raise RuntimeCheckError("plugin file is missing: " + name)
        records[name] = file_record(path)
    return records


def clear_plugin_bytecode(root):
    """Remove compiled copies of the plugin, so that a run always reads the source."""
    directory = plugin_directory(root)
    stems = tuple(Path(name).stem for name in PLUGIN_FILES if name.endswith(".py"))
    removed = []
    for folder in (directory, checked_child(directory, "__pycache__")):
        if not folder.is_dir():
            continue
        for candidate in sorted(folder.iterdir()):
            name = candidate.name.lower()
            if candidate.suffix.lower() not in (".pyc", ".pyo"):
                continue
            if not any(name.startswith(stem + ".") for stem in stems):
                continue
            path = checked_child(directory, candidate.relative_to(directory))
            if not path.is_file():
                raise RuntimeCheckError("bytecode cache is not a regular file: " + str(path))
            path.unlink()
            removed.append(path.relative_to(directory).as_posix())
    return removed


def check_runtime(root=REPOSITORY_ROOT):
    reject_link(root)
    root = Path(root).resolve()
    lock = load_lock(root)
    verify_runtime(root, lock)
    return {
        "version": lock["version"], "runtime": str(runtime_directory(root)),
        "distribution": lock["distribution"], "lock": file_record(checked_child(root, "runtime.lock.json")),
        "plugin": plugin_records(root),
    }
