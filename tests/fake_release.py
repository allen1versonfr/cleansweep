"""A stand-in for GitHub's releases API, for testing the updater without the internet.

    serve(version, asset_path, port) -> base URL; the release JSON is at <base>/latest

The release says `version`, and its CleanSweep-Setup.exe asset serves `asset_path` with a correct sha256 digest
(or a wrong one with bad_digest=True), the way GitHub's API describes release assets.
"""

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def serve(version: str, asset: Path, port: int = 0, bad_digest: bool = False, tag: str | None = None) -> str:
    data = asset.read_bytes()
    digest = hashlib.sha256(data + (b"x" if bad_digest else b"")).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if self.path == "/latest":
                body = json.dumps({
                    "tag_name": tag if tag is not None else f"v{version}",
                    "html_url": "https://github.com/allen1versonfr/cleansweep/releases/latest",
                    "body": f"## What's new\n\n- **Faster** scans in `{version}`\n\n---\n**Download:** footer",
                    "assets": [{"name": "CleanSweep-Setup.exe", "size": len(data), "digest": f"sha256:{digest}",
                                "browser_download_url": f"{base}/CleanSweep-Setup.exe"}],
                }).encode()
                ctype = "application/json"
            elif self.path == "/CleanSweep-Setup.exe":
                body, ctype = data, "application/octet-stream"
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"


if __name__ == "__main__":
    import sys
    import time
    url = serve(sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 8790)
    print(f"{url}/latest", flush=True)
    while True:
        time.sleep(3600)
