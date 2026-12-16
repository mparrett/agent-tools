"""The `preview-diff` entry point hands the bash script its own interpreter.

--serve and --review start Python servers. Run through the installed entry
point they use the interpreter that entry point runs on, so a missing or broken
python3 on PATH does not stop them.
"""

import os
import subprocess
import sys
import time
import urllib.request

DIFF = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-one\n+two\n"


def test_serve_uses_the_entry_points_interpreter(tmp_path):
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "python3").write_text("#!/bin/sh\necho 'fake python3 called' >&2\nexit 1\n")
    (fake / "python3").chmod(0o755)
    diff = tmp_path / "one.diff"
    diff.write_text(DIFF)
    out = tmp_path / "page" / "index.html"
    out.parent.mkdir()
    log = tmp_path / "serve.log"

    env = {**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"}
    env.pop("PREVIEW_DIFF_PYTHON", None)
    with open(log, "w") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-c", "import preview_diff; preview_diff.main()",
             "--from-diff", str(diff), "--serve", "--no-open", "-o", str(out)],
            stdout=fh, stderr=subprocess.STDOUT, env=env,
        )  # fmt: skip
    try:
        url = ""
        for _ in range(40):
            url = log.read_text().split("\n", 1)[0]
            if url.startswith("http"):
                break
            time.sleep(0.25)
        assert url.startswith("http"), log.read_text()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=5) as r:
            assert r.status == 200
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert "fake python3 called" not in log.read_text()
