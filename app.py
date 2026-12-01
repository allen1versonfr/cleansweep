"""CleanSweep desktop app: the screens are ui/index.html in a native window (pywebview, Edge WebView2).
Run: python app.py"""

import base64
import io
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from collections import OrderedDict
from pathlib import Path

import webview

import core
import mediaserver
import updater
import videomatch
from core import VIDEO_EXTS
from session import Session
from version import VERSION

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = ImageOps = None

try:
    import cv2
except ImportError:
    cv2 = None

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "CleanSweep"
SETTINGS = DATA_DIR / "settings.json"
ERROR_LOG = DATA_DIR / "error.log"
CACHE = DATA_DIR / "cache.db"  # fingerprints remembered between scans
THUMB = 520  # preview size in pixels (longest side); cards show them at up to 260 CSS px on 2x screens


def resource(*parts: str) -> Path:
    """A file shipped with the app, both from source and inside the PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base, *parts) if base else Path(__file__).parent.joinpath(*parts)


def log_error(text: str) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} CleanSweep {VERSION}\n{text}\n")
    except OSError:
        pass


def log_info(text: str) -> None:
    """Update checks and downloads: kept out of the error log unless something fails."""


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def make_thumb(path: Path) -> str | None:
    """A JPEG data URL preview of a photo or video frame, or None."""
    if Image is None:
        return None
    try:
        if path.suffix.lower() in VIDEO_EXTS:
            if cv2 is None:
                return None
            cap = cv2.VideoCapture(videomatch._cv_path(path))
            try:
                n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, n // 3))
                ok, frame = cap.read()
            finally:
                cap.release()
            if not ok:
                return None
            img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        else:
            with Image.open(path) as src:
                src.draft("RGB", (THUMB * 2, THUMB * 2))
                img = ImageOps.exif_transpose(src).convert("RGB")
        img.thumbnail((THUMB, THUMB), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


class Api:
    """Everything the page can ask Python for. Each call runs on its own thread in pywebview."""

    def __init__(self):
        self._session = Session()
        self._window: webview.Window | None = None
        self._thumbs: OrderedDict[str, str | None] = OrderedDict()
        self._thumb_lock = threading.Lock()
        self._selftest_out: Path | None = None
        self._media = mediaserver.MediaServer()

    # ---------- start-up ----------

    def init(self) -> dict:
        s = load_settings()
        can_similar = core.Image is not None or videomatch.available()
        return {"version": VERSION, "folder": s.get("folder", ""), "mode": s.get("mode", "review"),
                "all_files": bool(s.get("all_files", False)), "similar": bool(s.get("similar", True)) and can_similar,
                "can_similar": can_similar, "pillow": core.Image is not None, "opencv": videomatch.available(),
                "selftest": self._selftest_out is not None}

    def pick_folder(self, current: str = "") -> str | None:
        start = current if current and Path(current).is_dir() else ""
        got = self._window.create_file_dialog(webview.FileDialog.FOLDER, directory=start)
        return got[0] if got else None

    # ---------- scanning ----------

    def scan(self, folder: str, mode: str, all_files: bool, similar: bool) -> dict:
        root = Path(folder).expanduser()
        if not folder or not root.is_dir():
            return {"ok": False, "error": "That folder doesn't exist. Choose the folder that holds your subfolders."}
        root = root.resolve()
        top = list(root.iterdir())
        if not any(p.is_dir() and p.name != core.TRASH_NAME or p.is_file() and core.wanted(p, all_files) for p in top):
            return {"ok": False, "error": f"{root.name} has no photos or videos, in it or in its subfolders. "
                                         "Choose the folder that holds them."}
        save_settings({"folder": str(root), "mode": mode, "all_files": all_files, "similar": similar})
        with self._thumb_lock:
            self._thumbs.clear()
        self._media.forget_all()
        self._session.start_scan(root, all_files, similar, on_error=log_error, cache_path=CACHE)
        return {"ok": True}

    def status(self) -> dict:
        return self._session.status()

    def overview(self) -> dict:
        return self._session.overview()

    def group(self, i: int) -> dict:
        return self._session.group(int(i))

    def thumb(self, path: str) -> str | None:
        with self._thumb_lock:
            if path in self._thumbs:
                self._thumbs.move_to_end(path)
                return self._thumbs[path]
        url = make_thumb(Path(path))
        with self._thumb_lock:
            self._thumbs[path] = url
            while len(self._thumbs) > 300:
                self._thumbs.popitem(last=False)
        return url

    # ---------- deciding ----------

    def set_dry_run(self, on: bool) -> None:
        s = self._session
        if s.dry_run != bool(on):
            s.dry_run = bool(on)
            # Dry-run decisions were only previews: start the real run from a clean slate.
            s.results = {i: r for i, r in s.results.items() if not r["dry"]}

    def merge(self, i: int, keep: str) -> dict:
        try:
            r = self._session.merge(int(i), keep)
            return {"ok": True, **r}
        except Exception as e:
            log_error(traceback.format_exc())
            return {"ok": False, "error": str(e)}

    def skip(self, i: int) -> None:
        self._session.skip(int(i))

    def merge_all_exact(self) -> dict:
        try:
            self._session.merge_all_exact()
            return {"ok": True}
        except Exception as e:
            log_error(traceback.format_exc())
            return {"ok": False, "error": str(e)}

    def summary(self) -> dict:
        return self._session.summary()

    # ---------- files ----------

    def media(self, path: str) -> dict:
        """Where the viewer loads a photo or video from. Only files found by the current scan are served."""
        p = Path(path)
        res = self._session.res
        if res is None or p not in res.owner or not p.is_file():
            return {"ok": False, "error": "That file is no longer where the scan found it."}
        video = p.suffix.lower() in VIDEO_EXTS
        return {"ok": True, "url": self._media.url(p), "video": video,
                "playable": not video or mediaserver.playable(p)}

    def open_file(self, path: str) -> None:
        if Path(path).exists():
            os.startfile(path)

    def show_in_folder(self, path: str) -> None:
        if Path(path).exists():
            subprocess.Popen(["explorer", "/select,", path])

    def open_recycle_bin(self) -> None:
        subprocess.Popen(["explorer", "shell:RecycleBinFolder"])

    def open_folder(self, path: str) -> None:
        if Path(path).is_dir():
            os.startfile(path)

    def report_error(self, text: str) -> str:
        log_error(f"page: {text}")
        return str(ERROR_LOG)

    # ---------- updates ----------

    def update_view(self) -> dict:
        return updater.view()

    def update_check(self) -> dict:
        return updater.check(log=log_info)

    def update_set_auto(self, on: bool) -> dict:
        updater.set_auto(bool(on))
        return updater.view()

    def update_install(self) -> dict:
        """Download the new Setup, start it, and close: Setup reopens CleanSweep once it has upgraded it."""
        if not updater.installed():
            return {"ok": False, "error": "This copy wasn't installed with Setup. Download the update from GitHub instead."}

        def work():
            try:
                updater.launch_installer(updater.download(log=log_info), log=log_info)
                time.sleep(1.0)  # let the page show "Installing"
                self._window.destroy()
            except Exception:
                log_error(traceback.format_exc())

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def open_release_page(self) -> None:
        page = updater.view()["page"]
        if page.startswith("https://github.com/"):  # only ever GitHub, whatever the release data says
            os.startfile(page)

    # ---------- build check ----------

    def selftest_media_url(self) -> str:
        return self._media.url(resource("ui", "icon.png"))

    def selftest_done(self, rendered: bool, viewer: bool = False) -> None:
        try:
            import pillow_heif  # noqa: F401
            heif = True
        except ImportError:
            heif = False
        self._selftest_out.write_text(json.dumps({
            "version": VERSION, "pillow": core.Image is not None, "heif": heif, "opencv": videomatch.available(),
            "icon": resource("assets", "icon.ico").exists(), "ui": bool(rendered), "viewer": bool(viewer)}),
            encoding="utf-8")
        self._window.destroy()


def selftest_update(out: Path) -> None:
    """Used by the build: check, download and start the installer the way "Update now" does, without a window.
    Point CLEANSWEEP_UPDATE_API at a test release first."""
    v = updater.check(log=log_info)
    result = {"checked": v["state"] != "error", "available": v["available"], "latest": v["latest"],
              "can_install": v["can_install"], "error": v["error"]}
    try:
        path = updater.download(log=log_info)
        result["downloaded"] = path.is_file()
        updater.launch_installer(path, log=log_info)
        result["launched"] = True
    except Exception as e:
        result["error"] = str(e)
    out.write_text(json.dumps(result), encoding="utf-8")


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest-update":
        selftest_update(Path(sys.argv[2]))
        return
    api = Api()
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        api._selftest_out = Path(sys.argv[2])
    else:
        updater.start_background(log=log_info)
    api._window = webview.create_window(
        # pywebview serves only this page's folder, so everything the page loads lives in ui/.
        f"CleanSweep {VERSION}", str(resource("ui", "index.html")), js_api=api,
        width=1240, height=820, min_size=(900, 600), background_color="#0e1413" if dark_mode() else "#f3f6f5",
        hidden=api._selftest_out is not None)
    webview.start(icon=str(resource("assets", "icon.ico")), private_mode=True)


def dark_mode() -> bool:
    """Windows' app theme, so the window doesn't flash the wrong colour before the page loads."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log_error(traceback.format_exc())
        if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
            # Report and exit instead of leaving the build waiting on an error dialog.
            chain, err = [], e
            while err is not None and len(chain) < 6:  # the root cause is often a few errors down
                chain.append(f"{type(err).__name__}: {err}")
                err = err.__cause__ or err.__context__
            Path(sys.argv[2]).write_text(json.dumps({"error": " <- ".join(chain)}), encoding="utf-8")
            sys.exit(1)
        raise
