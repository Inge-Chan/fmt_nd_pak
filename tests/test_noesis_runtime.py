import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from support import ROOT
from support.runtime_fixture import make_runtime_fixture, runtime
import check_runtime


class RepositoryTests(unittest.TestCase):
    """The Noesis folder that comes with the repository."""

    def test_noesis_is_checked_out_as_released(self):
        # Converted line endings would already change the fingerprint.
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(check_runtime.main([]), 0)
        self.assertIn("PASS: 255 files", output.getvalue())

    def test_only_local_files_are_ignored(self):
        def ignored(paths):
            result = subprocess.run(["git", "check-ignore", "--no-index", "-z", "--stdin"], cwd=str(ROOT),
                                    input="\0".join(paths).encode("utf-8"), stdout=subprocess.PIPE)
            return set(result.stdout.decode("utf-8").split("\0")) - {""}
        if not shutil.which("git") or not (ROOT / ".git").exists():
            self.skipTest("not a git checkout")
        noesis = ROOT / "runtime/noesis"
        python = "runtime/noesis/" + runtime.PLUGIN_DIRECTORY + "/"
        local = {python + name for name in runtime.LOCAL_PLUGIN_FILES}
        local.add(python + "__pycache__/fmt_nd_pak.cpython-32.pyc")
        self.assertEqual(ignored(sorted(local)), local)
        shipped = ["runtime/noesis/" + name for name in runtime.distribution_inventory(noesis)]
        self.assertEqual(ignored(shipped + [python + name for name in runtime.PLUGIN_FILES]), set())


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = make_runtime_fixture(self.temporary.name)
        self.noesis = runtime.runtime_directory(self.project)
        self.plugin = runtime.plugin_directory(self.project)

    def assert_rejected(self):
        with self.assertRaises(runtime.RuntimeCheckError):
            runtime.check_runtime(self.project)

    def test_check_records_the_plugin_and_changes_nothing(self):
        def snapshot():
            return {path: path.stat().st_mtime_ns for path in self.project.rglob("*")}
        before = snapshot()
        result = runtime.check_runtime(self.project)
        self.assertEqual(set(result["plugin"]), set(runtime.PLUGIN_FILES))
        self.assertEqual(result["plugin"]["fmt_nd_pak.py"], runtime.file_record(self.plugin / "fmt_nd_pak.py"))
        self.assertEqual(snapshot(), before)

    def test_plugin_and_local_files_are_not_part_of_noesis(self):
        (self.plugin / "fmt_nd_pak.py").write_text("a new revision", encoding="utf-8")
        for name in runtime.LOCAL_PLUGIN_FILES:
            (self.plugin / name).write_text("{}", encoding="utf-8")
        (self.plugin / "__pycache__").mkdir()
        (self.plugin / "__pycache__/noewin.cpython-32.pyc").write_bytes(b"bytecode")
        runtime.check_runtime(self.project)

    def test_changed_and_missing_files_are_rejected(self):
        for path in (self.noesis / "Noesis64.exe", self.plugin / "fmt_nd_pak.py"):
            with self.subTest(path=path.name):
                saved = path.read_bytes()
                path.unlink()
                self.assert_rejected()
                path.write_bytes(saved)
        (self.noesis / "Noesis64.exe").write_bytes(b"wrong binary")
        self.assert_rejected()

    def test_unpinned_plugin_and_root_extras_are_rejected(self):
        for relative in ("plugins/extra.dll", "plugins/python/fmt_other.py", "extra.dll"):
            with self.subTest(relative=relative):
                path = self.noesis / relative
                path.write_bytes(b"unexpected")
                self.assert_rejected()
                path.unlink()

    def test_only_bytecode_of_the_plugin_is_cleared(self):
        cache = self.plugin / "__pycache__"
        cache.mkdir()
        stale = (cache / "inc_nd_anim.cpython-32.pyc", self.plugin / "fmt_nd_pak.pyc")
        kept = (cache / "noewin.cpython-32.pyc", cache / "inc_nd_anim_old.cpython-32.pyc", self.plugin / "inc_nd_anim.py")
        for path in stale + kept[:2]:
            path.write_bytes(b"bytecode")
        self.assertEqual(len(runtime.clear_plugin_bytecode(self.project)), 2)
        self.assertEqual([path.exists() for path in stale + kept], [False, False, True, True, True])

    def test_invalid_lock_schema_and_version_are_rejected(self):
        path = self.project / "runtime.lock.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        for key, value in (("schema", 2), ("version", "4.999"), ("entrypoint", "../other.exe")):
            with self.subTest(key=key):
                path.write_text(json.dumps(dict(original, **{key: value})), encoding="utf-8")
                self.assert_rejected()

    def test_paths_outside_the_project_are_rejected(self):
        with self.assertRaises(runtime.RuntimeCheckError):
            runtime.checked_child(self.project, "../outside")

    def test_reparse_points_are_not_followed(self):
        with mock.patch.object(Path, "is_symlink", return_value=False), \
                mock.patch.object(Path, "lstat", return_value=types.SimpleNamespace(st_file_attributes=1024)):
            with self.assertRaises(runtime.RuntimeCheckError):
                runtime.reject_link(self.noesis / "ReadMe.txt")


if __name__ == "__main__":
    unittest.main(verbosity=2)
