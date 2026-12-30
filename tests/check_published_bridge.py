"""Run candidate workflow sessions against a published bridge from local Git history."""
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 -B tests/check_published_bridge.py <published-tag-or-commit>")
    root = Path(__file__).resolve().parents[1]
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", sys.argv[1] + "^{commit}"],
        cwd=root, text=True).strip()
    with TemporaryDirectory() as temp:
        data = subprocess.check_output(["git", "archive", "--format=zip", revision, "bridge",
                                        ".github/workflows/esphome-remote.yml"], cwd=root)
        with ZipFile(BytesIO(data)) as archive:
            archive.extractall(temp)
        # Isolate all bridge imports, even if a module exists only in the candidate.
        published = Path(temp) / "bridge"
        (published / "__init__.py").touch()
        sys.path[:0] = [temp, str(root), str(root / "tests")]
        from bridge import remote

        if Path(remote.__file__).resolve().parent != published.resolve():
            raise SystemExit("Failed to load the published bridge.")
        print(f"Testing bridge {revision} ({remote.IMAGE}) with candidate source {root}", flush=True)
        suite = unittest.defaultTestLoader.loadTestsFromNames(["test_pinned", "test_builder_template"])
        raise SystemExit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
