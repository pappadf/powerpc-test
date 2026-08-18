"""Pin the import contract, because the package name collides with the
standard library.

``generator/encodings/`` shares a name with CPython's ``encodings`` package —
the codec registry the interpreter imports during startup.  That package is in
``sys.modules`` before any user code runs, so it can never be shadowed: adding
``generator/`` to ``sys.path`` and writing ``import encodings`` silently gets
the standard library.

The path is fixed by the repository layout in README.md, so the name stays and the contract is tested
instead of assumed:

* callers must import through the parent package, with the repository root on
  ``sys.path``;
* the shadowing failure mode is asserted here, so nobody has to rediscover it.

Each check runs in a fresh interpreter, because ``sys.path`` and
``sys.modules`` state cannot be undone inside the test process.
"""

import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
GENERATOR_DIR = REPO_ROOT / "generator"


def run_snippet(code: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess:
    """Run *code* in a fresh interpreter with no inherited PYTHONPATH."""
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        cwd=str(cwd), capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin"},
    )


class TestCallerImportPath(unittest.TestCase):
    """The way the generator core is expected to use this package."""

    def test_import_through_parent_package_from_repo_root(self):
        proc = run_snippet("""
            from generator import encodings
            from generator.encodings import table
            t = table.load()
            print(len(t), t["add"].encode(
                {"rD": 5, "rA": 3, "rB": 4, "oe": 0, "rc": 1}) == 0x7CA32215)
        """)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "206 True")

    def test_top_level_api_is_reachable_the_same_way(self):
        proc = run_snippet("""
            from generator import encodings
            cs = list(encodings.candidates("add", seed=0, n=3))
            print(len(cs), cs[0].mnemonic, encodings.NORMATIVE in cs[0].tags)
        """)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "3 add True")

    def test_entry_points_run_as_modules(self):
        for module in ("generator.encodings.extract",
                       "generator.encodings.report"):
            with self.subTest(module):
                proc = subprocess.run(
                    [sys.executable, "-m", module, "--help"],
                    cwd=str(REPO_ROOT), capture_output=True, text=True,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)


class TestStdlibCollision(unittest.TestCase):
    """The failure mode, asserted rather than left to be rediscovered."""

    def test_bare_encodings_is_the_standard_library(self):
        """Even with generator/ first on sys.path, `import encodings` is stdlib."""
        proc = run_snippet(f"""
            import sys
            sys.path.insert(0, {str(GENERATOR_DIR)!r})
            import encodings
            print(hasattr(encodings, "search_function"),
                  hasattr(encodings, "candidates"))
        """)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.strip(), "True False",
            "bare 'import encodings' unexpectedly resolved to this package; "
            "the collision note in README.md and __init__.py needs revisiting",
        )

    def test_encodings_is_preloaded_by_the_interpreter(self):
        proc = run_snippet("""
            import sys
            print("encodings" in sys.modules)
        """)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "True")

    def test_this_package_is_not_importable_as_bare_encodings(self):
        """The package guard fires if someone forces the bare import."""
        proc = run_snippet(f"""
            import sys, importlib
            sys.path.insert(0, {str(GENERATOR_DIR)!r})
            del sys.modules["encodings"]
            try:
                importlib.import_module("encodings")
            except ImportError as e:
                print("guarded" if "generator.encodings" in str(e) else "other")
            else:
                print("imported")
        """)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "guarded")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
