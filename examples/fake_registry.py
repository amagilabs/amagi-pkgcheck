#!/usr/bin/env python3
"""A tiny offline stand-in for PyPI and npm, so amagi-pkgcheck can be tried (and tested) with no network.

    python examples/fake_registry.py            # serves on http://127.0.0.1:18431
    python examples/fake_registry.py --port 0   # pick a free port

It prints the environment variables to set, then serves until Ctrl-C. The packages below are
made up; dates are computed from "now" so "published 2 days ago" stays true. Every name not
listed answers 404, exactly like a package that does not exist on the real registry.

Routes (PyPI JSON shape, npm packument shape, npm downloads shape):
    /pypi/<name>/json
    /npm/<name>                      (scoped names arrive as @scope%2fname)
    /npm-api/downloads/point/last-week/<name>
"""

from __future__ import annotations

import argparse
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

# name -> (days since first release, release count, repo URL or None, weekly downloads (npm only))
PYPI_PACKAGES = {
    "acme-parser-demo": (420, 6, "https://github.com/example/acme-parser-demo", None),
    "fresh-widget-demo": (2, 1, "https://github.com/example/fresh-widget-demo", None),
    "mystery-pkg-demo": (200, 3, None, None),
    "requets": (1, 1, None, None),  # one edit from "requests": a typosquat that really is registered
}
NPM_PACKAGES = {
    "left-padder-demo": (800, 12, "https://github.com/example/left-padder-demo", 48213),
    "tiny-npm-demo": (400, 2, "https://github.com/example/tiny-npm-demo", 3),
    "brand-new-npm-demo": (1, 1, "https://github.com/example/brand-new-npm-demo", 12),
    "@acme/widgets-demo": (300, 9, "https://github.com/example/widgets-demo", 5120),
    "lodahs": (3, 1, None, 7),  # one edit from "lodash"
}
NPM_SECURITY_HELD = {"held-by-npm-demo"}
FLAKY = {"flaky-demo"}  # answers 503: the "registry is having a bad day" case


def _stamp(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def pypi_doc(name: str, days: float, releases: int, repo):
    files = {f"1.{i}.0": [{"upload_time_iso_8601": _stamp(days - i * 0.5 if days > releases else days)}]
             for i in range(releases)}
    urls = {"Source": repo} if repo else {}
    return {"info": {"name": name, "version": f"1.{releases - 1}.0", "project_urls": urls or None,
                     "home_page": None, "summary": "demo package"}, "releases": files}


def npm_doc(name: str, days: float, releases: int, repo):
    versions = {f"1.{i}.0": {"name": name, "version": f"1.{i}.0"} for i in range(releases)}
    doc = {"name": name, "dist-tags": {"latest": f"1.{releases - 1}.0"}, "versions": versions,
           "time": {"created": _stamp(days), "modified": _stamp(0)}}
    if repo:
        doc["repository"] = {"type": "git", "url": f"git+{repo}.git"}
    return doc


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep demos quiet
        pass

    def _send(self, code: int, body) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = unquote(self.path.split("?", 1)[0])
        self.server.requests.append(path)
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "pypi" and parts[2] == "json":
            name = parts[1]
            if name in FLAKY:
                return self._send(503, {"error": "unavailable"})
            if name in PYPI_PACKAGES:
                days, n, repo, _ = PYPI_PACKAGES[name]
                return self._send(200, pypi_doc(name, days, n, repo))
            return self._send(404, {"message": "Not Found"})
        if parts and parts[0] == "npm" and len(parts) >= 2:
            name = "/".join(parts[1:])
            if name in FLAKY:
                return self._send(503, {"error": "unavailable"})
            if name in NPM_SECURITY_HELD:
                return self._send(200, {"name": name, "description": "security holding package",
                                        "dist-tags": {"latest": "0.0.1-security"},
                                        "versions": {"0.0.1-security": {}}, "time": {"created": _stamp(30)}})
            if name in NPM_PACKAGES:
                days, n, repo, _ = NPM_PACKAGES[name]
                return self._send(200, npm_doc(name, days, n, repo))
            return self._send(404, {"error": "Not found"})
        if parts[:4] == ["npm-api", "downloads", "point", "last-week"] and len(parts) >= 5:
            name = "/".join(parts[4:])
            if name in NPM_PACKAGES:
                return self._send(200, {"downloads": NPM_PACKAGES[name][3], "package": name})
            return self._send(404, {"error": f"package {name} not found"})
        self._send(404, {"error": "unknown route"})


class FakeRegistry:
    """Context manager / helper used by the tests and the demo."""

    def __init__(self, port: int = 0):
        self.server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def requests(self) -> list:
        return self.server.requests

    def env(self) -> dict:
        return {
            "AMAGI_PKGCHECK_PYPI_URL": f"{self.url}/pypi",
            "AMAGI_PKGCHECK_NPM_URL": f"{self.url}/npm",
            "AMAGI_PKGCHECK_NPM_DOWNLOADS_URL": f"{self.url}/npm-api",
        }

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=18431)
    args = ap.parse_args()
    with FakeRegistry(args.port) as reg:
        print(f"fake registry on {reg.url}  (Ctrl-C to stop)\n")
        print("bash:        " + " ".join(f"{k}={v}" for k, v in reg.env().items()))
        print("PowerShell:  " + "; ".join(f"$env:{k}='{v}'" for k, v in reg.env().items()))
        print("cmd:         " + " & ".join(f"set {k}={v}" for k, v in reg.env().items()), flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
