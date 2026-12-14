"""Run a read-only, instrumented copy of the local Finder MCP server."""
import json
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
from zipfile import ZipFile


def run():
    project = Path.cwd()
    if not (project / "server.py").is_file() or not (project / "agent/pipeline.py").is_file():
        print(json.dumps({"action_ready": False, "outcome": "Run from the Python_MCP project directory."}))
        return
    with tempfile.TemporaryDirectory(prefix="finder-identity-") as tmp:
        staging = Path(tmp)
        shutil.copyfile(project / "server.py", staging / "server.py")
        shutil.copytree(project / "agent", staging / "agent", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        with ZipFile(sys.argv[0]) as bundle:
            for name in ("agent/observe.py", "agent/windows.py", "finder_identity_probe.py"):
                (staging / name).write_bytes(bundle.read(name))
        runpy.run_path(str(staging / "finder_identity_probe.py"))["main"](server_cwd=project)


if __name__ == "__main__":
    run()
