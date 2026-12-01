"""Development only: serves the UI to a normal browser, answering its api calls with the real app.Api.

    python scripts/devserver.py [port] [--fake-update]      then open http://localhost:8765/ui/index.html

The page's window.pywebview.api is replaced by fetch calls to /api/<method>. The folder picker has no window
here, so type the folder path instead. --fake-update pretends GitHub has a version 9.9.9, to see the update screens.
"""

import json
import os
import sys
import tempfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Settings, the scan cache and update downloads go to a throwaway folder, never the installed app's own
# %LOCALAPPDATA%\CleanSweep: testing here mustn't change the real app's remembered folder or cache.
os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="cleansweep-dev-")

if "--fake-update" in sys.argv:
    sys.argv.remove("--fake-update")
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_release import serve
    _asset = Path(tempfile.mkdtemp()) / "setup.bin"
    _asset.write_bytes(os.urandom(2_000_000))
    os.environ["CLEANSWEEP_UPDATE_API"] = serve("9.9.9", _asset) + "/latest"

import app  # noqa: E402
import updater  # noqa: E402

API = app.Api()
updater.start_background(log=lambda *_: None)  # as the real window does at start-up

SHIM = b"""<script>
window.pywebview = { api: new Proxy({}, { get: (_, name) => async (...args) => {
  const r = await fetch('/api/' + name, { method: 'POST', body: JSON.stringify(args) });
  if (!r.ok) throw new Error(await r.text());
  return r.json();
} }) };
window.addEventListener('load', () => window.dispatchEvent(new Event('pywebviewready')));
</script>
"""


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.split("?")[0] == "/ui/index.html":
            html = (ROOT / "ui" / "index.html").read_bytes().replace(b'<script src="app.js">', SHIM + b'<script src="app.js">')
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_POST(self):
        name = self.path.removeprefix("/api/")
        args = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"[]")
        fn = getattr(API, name, None)
        if name.startswith("_") or name in {"pick_folder", "selftest_done"} or not callable(fn):
            out = None
        else:
            try:
                out = fn(*args)
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(repr(e).encode())
                return
        body = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"http://localhost:{port}/ui/index.html", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
