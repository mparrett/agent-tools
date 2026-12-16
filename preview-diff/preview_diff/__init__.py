"""Run the bundled bash script, which ships inside this package so it can find
its own files beside it wherever the package is installed."""

import os
import sys
from pathlib import Path


def main() -> None:
    script = Path(__file__).resolve().parent / "preview-diff"
    # bash from PATH, as the script's `#!/usr/bin/env bash` would pick: macOS's
    # /bin/bash is 3.2. The wheel does not keep the script's executable bit, so
    # it is handed to bash rather than run directly.
    # --serve and --review start Python servers; hand them this interpreter
    # rather than leaving them to find a python3 on PATH.
    os.environ.setdefault("PREVIEW_DIFF_PYTHON", sys.executable)
    os.execvp("bash", ["bash", str(script), *sys.argv[1:]])
