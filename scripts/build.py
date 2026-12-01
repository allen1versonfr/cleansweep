"""Builds CleanSweep.exe (PyInstaller) and, when Inno Setup is installed, CleanSweep-Setup.exe.

Run from the repo root with the build environment's Python:  python scripts/build.py
Output: dist/CleanSweep/ (the app folder), dist/CleanSweep-portable.zip, dist/CleanSweep-Setup.exe
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"


def version() -> str:
    ns: dict = {}
    exec((ROOT / "version.py").read_text(encoding="utf-8"), ns)
    return ns["VERSION"]


def find_iscc() -> str | None:
    for p in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"):
        if p.exists():
            return str(p)
    return shutil.which("ISCC.exe") or shutil.which("iscc")


def main() -> int:
    ver = version()
    print(f"Building CleanSweep {ver}")
    icon = ROOT / "assets" / "icon.ico"  # absolute: PyInstaller reads relative paths from the spec folder
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--onedir", "--windowed", "--name", "CleanSweep", "--icon", str(icon),
                    "--add-data", f"{ROOT / 'ui'};ui", "--add-data", f"{ROOT / 'assets'};assets",
                    "--collect-all", "pillow_heif", "--collect-all", "webview", "--hidden-import", "clr",
                    "--distpath", str(DIST), "--workpath", str(ROOT / "build"), "--specpath", str(ROOT / "build"),
                    str(ROOT / "app.py")], cwd=ROOT, check=True)
    exe = DIST / "CleanSweep" / "CleanSweep.exe"
    if not exe.exists():
        print("Build finished but CleanSweep.exe is missing.")
        return 1

    # The packaged app must open and have everything it needs.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "selftest.json"
        subprocess.run([str(exe), "--selftest", str(out)], timeout=120)
        got = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"error": "no self-test result"}
    print("Self-test:", got)
    missing = [k for k in ("pillow", "heif", "opencv", "icon", "ui", "viewer") if not got.get(k)]
    if got.get("error") or missing or got.get("version") != ver:
        print(f"Self-test failed: {got.get('error') or ''} missing {missing or 'nothing'}, version {got.get('version')}")
        if "too long" in str(got.get("error", "")):
            print("Windows couldn't load a file because this folder's path is too long. Build from a shorter path, "
                  "e.g. C:\\src\\cleansweep.")
        return 1

    shutil.copy(ROOT / "README.md", DIST / "CleanSweep" / "README.md")
    zip_base = DIST / "CleanSweep-portable"
    shutil.make_archive(str(zip_base), "zip", DIST, "CleanSweep")
    print(f"Portable zip: {zip_base}.zip")

    iscc = find_iscc()
    if iscc:
        subprocess.run([iscc, "/Q", f"/DAppVersion={ver}", str(ROOT / "installer" / "cleansweep.iss")], check=True)
        print(f"Installer: {DIST / 'CleanSweep-Setup.exe'}")
    else:
        print("Inno Setup isn't installed, so no installer was built (the app folder and zip are ready). "
              "Get it from https://jrsoftware.org/isinfo.php or: winget install JRSoftware.InnoSetup")
    return 0


if __name__ == "__main__":
    sys.exit(main())
