"""Install the wheel where the clone can't help it, and run every command.

`just smoke` (CI runs it). The suites import each tool from the clone, where a
module that reaches for a sibling directory, or a data file the wheel left out,
still works. This builds the wheel, installs it into a fresh venv in a temp
directory, and runs each console script from there with `--help`, then a few
that read their bundled files at run time rather than at import.
"""

import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import tomllib

ROOT = Path(__file__).resolve().parent.parent


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def main() -> int:
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        subprocess.run(
            ["uv", "build", "--wheel", "--quiet", "-o", str(tmp / "dist")], cwd=ROOT, check=True
        )
        (wheel,) = (tmp / "dist").glob("*.whl")

        stray = [n for n in zipfile.ZipFile(wheel).namelist() if Path(n).name.startswith("test_")]
        if stray:
            failures.append(f"wheel ships tests: {stray}")

        venv = tmp / "venv"
        subprocess.run(["uv", "venv", "--quiet", str(venv)], check=True)
        # The lock's versions, not a fresh resolve: what CI tests is what installs.
        reqs = tmp / "requirements.txt"
        subprocess.run(
            [
                "uv",
                "export",
                "--locked",
                "--no-dev",
                "--no-emit-project",
                "--quiet",
                "-o",
                str(reqs),
            ],
            cwd=ROOT,
            check=True,
        )
        py = str(venv / "bin" / "python")
        for args in (["-r", str(reqs)], [str(wheel)]):
            subprocess.run(["uv", "pip", "install", "--quiet", "--python", py, *args], check=True)

        bindir = venv / "bin"
        # cwd outside the clone, so nothing can be found relative to it either.
        for name in scripts:
            proc = run([str(bindir / name), "--help"], cwd=tmp)
            if proc.returncode != 0:
                failures.append(
                    f"{name} --help exited {proc.returncode}: {proc.stderr.strip()[-300:]}"
                )

        # Commands whose bundled files are read only when they do real work.
        old, new = tmp / "old.html", tmp / "new.html"
        old.write_text("<p>one</p>")
        new.write_text("<p>two</p>")
        body = tmp / "body.md"
        body.write_text("A **description**, which preview-diff renders with its vendored micromd.")
        checks = {
            "htmldiff": [str(old), str(new), "--no-open", "-o", str(tmp / "diff.html")],
            "preview-diff": [
                "--from-diff",
                "-",
                "--body",
                str(body),
                "--no-open",
                "-o",
                str(tmp / "preview.html"),
            ],
            "codex-run": ["--help"],
        }
        diff = "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-one\n+two\n"
        for name, args in checks.items():
            proc = run(
                [str(bindir / name), *args],
                cwd=tmp,
                input=diff if name == "preview-diff" else None,
            )
            if proc.returncode != 0:
                failures.append(
                    f"{name} {' '.join(args)} exited {proc.returncode}: {proc.stderr.strip()[-300:]}"
                )
        for out in ("diff.html", "preview.html"):
            if not (tmp / out).is_file() or (tmp / out).stat().st_size < 1000:
                failures.append(f"{out} was not written")
        if "micromd" not in (tmp / "preview.html").read_text(errors="replace"):
            failures.append("preview-diff did not embed its vendored renderer")

    for f in failures:
        print(f"FAIL {f}", file=sys.stderr)
    print(f"{len(scripts)} commands from an installed wheel: {'ok' if not failures else 'FAILED'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
