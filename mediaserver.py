"""Shows photos and videos inside the app window.

The page can't read files from disk, so a small web server on this PC (127.0.0.1 only) hands it the files it asks
for. Only files registered by the app are served, under a random key made at start-up, so no other program or page
can use it to read anything. Videos support seeking (HTTP range requests). Photo formats the window can't show
(HEIC, TIFF, RAW) are converted to JPEG on the fly.
"""

import io
import mimetypes
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:
    Image = ImageOps = None

SHOWN_AS_IS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif"}  # the window shows these itself
PLAYABLE = {".mp4", ".m4v", ".mov", ".webm", ".mkv"}  # usually H.264, HEVC or VP9: the window can play most
CONVERT_SIDE = 4096   # converted photos are made at most this big (long side)
CHUNK = 256 * 1024

_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm",
          ".mkv": "video/webm", ".avif": "image/avif", ".webp": "image/webp"}


class MediaServer:
    def __init__(self):
        self._key = secrets.token_urlsafe(24)
        self._files: dict[str, Path] = {}
        self._ids: dict[Path, str] = {}
        self._lock = threading.Lock()
        self._converted: dict[Path, bytes] = {}
        self._httpd = None

    # ---------- the app's side ----------

    def url(self, path: Path) -> str:
        """The address the page can load `path` from. Starts the server the first time."""
        path = Path(path)
        with self._lock:
            if self._httpd is None:
                self._start()
            fid = self._ids.get(path)
            if fid is None:
                fid = secrets.token_urlsafe(9)
                self._ids[path], self._files[fid] = fid, path
            port = self._httpd.server_address[1]
        return f"http://127.0.0.1:{port}/{self._key}/{fid}/{_safe_name(path)}"

    def forget_all(self) -> None:
        """A new scan: earlier files are no longer served."""
        with self._lock:
            self._files.clear()
            self._ids.clear()
            self._converted.clear()

    def stop(self) -> None:
        if self._httpd:
            self._httpd.shutdown()

    def _start(self) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                server._serve(self, body=True)

            def do_HEAD(self):
                server._serve(self, body=False)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    # ---------- the page's side ----------

    def _serve(self, h: BaseHTTPRequestHandler, body: bool) -> None:
        parts = h.path.split("?")[0].split("/")
        with self._lock:
            path = self._files.get(parts[2]) if len(parts) >= 3 and secrets.compare_digest(parts[1], self._key) else None
        if path is None or not path.is_file():
            h.send_error(404)
            return
        try:
            ext = path.suffix.lower()
            if ext in SHOWN_AS_IS or ext in PLAYABLE or Image is None:
                self._send_file(h, path, body)
            else:
                self._send_bytes(h, self._convert(path), "image/jpeg", body)
        except (ConnectionError, OSError):
            pass  # the page moved on (next photo, closed the viewer) mid-transfer
        except Exception:
            h.send_error(415)

    def _convert(self, path: Path) -> bytes:
        with self._lock:
            if path in self._converted:
                return self._converted[path]
        with Image.open(path) as src:
            src.draft("RGB", (CONVERT_SIDE, CONVERT_SIDE))
            img = ImageOps.exif_transpose(src).convert("RGB")
        img.thumbnail((CONVERT_SIDE, CONVERT_SIDE), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        data = buf.getvalue()
        with self._lock:
            if len(self._converted) > 8:
                self._converted.pop(next(iter(self._converted)))
            self._converted[path] = data
        return data

    def _send_bytes(self, h, data: bytes, ctype: str, body: bool) -> None:
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(data)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        if body:
            h.wfile.write(data)

    def _send_file(self, h, path: Path, body: bool) -> None:
        size = path.stat().st_size
        ctype = _TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start, end = 0, size - 1
        rng = h.headers.get("Range", "")
        if rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            try:
                if a:
                    start, end = int(a), (int(b) if b else size - 1)
                elif b:
                    start = max(0, size - int(b))
            except ValueError:
                h.send_error(416)
                return
            end = min(end, size - 1)
            if start > end:
                h.send_response(416)
                h.send_header("Content-Range", f"bytes */{size}")
                h.end_headers()
                return
            h.send_response(206)
            h.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(end - start + 1))
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        if not body:
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(CHUNK, left))
                if not chunk:
                    break
                h.wfile.write(chunk)
                left -= len(chunk)


def _safe_name(path: Path) -> str:
    """The file name for the address, so the page's own messages name the file (ASCII only)."""
    from urllib.parse import quote
    return quote(path.name)


def playable(path: Path) -> bool:
    """Whether the window can probably play this video itself."""
    return path.suffix.lower() in PLAYABLE
