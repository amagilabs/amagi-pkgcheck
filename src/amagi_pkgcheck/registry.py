"""Registry lookups (stdlib urllib only) and the on-disk cache.

The network layer is one injectable function, `Fetcher(url, timeout) -> FetchResult`. It returns
a result for any definitive answer (200, 404) and raises `NetworkError` for everything else
(timeouts, DNS, 5xx, 429, a body that is not the JSON we expect). Callers treat NetworkError as
"unverified" and fail open.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from . import __version__
from .models import NPM, PYPI, Facts

MAX_BODY = 25 * 1024 * 1024
USER_AGENT = f"amagi-pkgcheck/{__version__} (+https://github.com/amagilabs/amagi-pkgcheck)"

FORGE_RE = re.compile(
    r"^(?:git\+)?(?:https?|ssh|git)://(?:[^/@]+@)?(?:www\.)?"
    r"(github\.com|gitlab\.com|bitbucket\.org|codeberg\.org|sr\.ht|git\.sr\.ht|hg\.sr\.ht|gitea\.com|sourceforge\.net|"
    r"launchpad\.net|salsa\.debian\.org|foss\.heptapod\.net|framagit\.org)(?:[:/]|$)",
    re.I,
)


class NetworkError(Exception):
    """The registry could not give a definitive answer."""


@dataclass
class FetchResult:
    status: int
    body: bytes = b""


Fetcher = Callable[[str, float], FetchResult]


def urllib_fetch(url: str, timeout: float) -> FetchResult:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise NetworkError("response too large")
            return FetchResult(r.status, body)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return FetchResult(404)
        raise NetworkError(f"HTTP {e.code}") from None
    except NetworkError:
        raise
    except (urllib.error.URLError, OSError, ValueError, TimeoutError) as e:
        reason = getattr(e, "reason", e)
        raise NetworkError(str(reason) or e.__class__.__name__) from None


def _json(res: FetchResult):
    if res.status != 200:
        raise NetworkError(f"HTTP {res.status}")
    try:
        data = json.loads(res.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise NetworkError("registry returned something that is not JSON") from None
    if not isinstance(data, dict):
        raise NetworkError("registry returned unexpected JSON")
    return data


_ISO_FRAC = re.compile(r"(\.\d{6})\d+")


def parse_time(value) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    s = _ISO_FRAC.sub(r"\1", value.strip())
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def _repo_from(urls) -> tuple:
    """(first URL that points at a known code host or None, number of non-empty URLs)."""
    clean = []
    for u in urls:
        if isinstance(u, str) and u.strip():
            clean.append(u.strip())
    for u in clean:
        if FORGE_RE.match(u):
            return u, len(clean)
    return None, len(clean)


def fetch_pypi(name: str, base: str, fetcher: Fetcher, timeout: float) -> Facts:
    res = fetcher(f"{base}/{quote(name, safe='')}/json", timeout)
    if res.status == 404:
        return Facts(PYPI, name, exists=False, fetched_at=time.time())
    data = _json(res)
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    releases = data.get("releases") if isinstance(data.get("releases"), dict) else {}
    earliest = None
    count = 0
    for files in releases.values():
        if not isinstance(files, list) or not files:
            continue
        count += 1
        for f in files:
            if isinstance(f, dict):
                dt = parse_time(f.get("upload_time_iso_8601") or f.get("upload_time"))
                if dt and (earliest is None or dt < earliest):
                    earliest = dt
    urls = list((info.get("project_urls") or {}).values()) if isinstance(info.get("project_urls"), dict) else []
    urls += [info.get("home_page"), info.get("project_url"), info.get("download_url")]
    repo, links = _repo_from(urls)
    return Facts(
        PYPI, name, exists=True, first_published=_iso(earliest), latest_version=info.get("version"),
        release_count=count if releases else None, repo_url=repo, link_count=links, fetched_at=time.time(),
    )


def _npm_url_part(name: str) -> str:
    return quote(name, safe="@")


def _npm_repo_urls(doc: dict) -> list:
    out = []
    for src in (doc, (doc.get("versions") or {}).get((doc.get("dist-tags") or {}).get("latest")) or {}):
        if not isinstance(src, dict):
            continue
        r = src.get("repository")
        out.append(r.get("url") if isinstance(r, dict) else r)
        out.append(src.get("homepage"))
        b = src.get("bugs")
        out.append(b.get("url") if isinstance(b, dict) else b)
    cleaned = []
    for u in out:
        if isinstance(u, str):
            u = u.strip()
            m = re.match(r"^(?:github:)?([\w.-]+/[\w.-]+)$", u)  # npm shorthand user/repo
            if m:
                u = "https://github.com/" + m.group(1)
            cleaned.append(u)
    return cleaned


def fetch_npm(name: str, base: str, downloads_base: str, fetcher: Fetcher, timeout: float) -> Facts:
    res = fetcher(f"{base}/{_npm_url_part(name)}", timeout)
    if res.status == 404:
        return Facts(NPM, name, exists=False, fetched_at=time.time())
    doc = _json(res)
    times = doc.get("time") if isinstance(doc.get("time"), dict) else {}
    versions = doc.get("versions") if isinstance(doc.get("versions"), dict) else {}
    if times.get("unpublished") or not versions:
        return Facts(NPM, name, exists=False, fetched_at=time.time())
    latest = (doc.get("dist-tags") or {}).get("latest") if isinstance(doc.get("dist-tags"), dict) else None
    created = parse_time(times.get("created"))
    if created is None:  # fall back to the oldest version timestamp
        stamps = [parse_time(v) for k, v in times.items() if k not in ("created", "modified") and isinstance(v, str)]
        stamps = [s for s in stamps if s]
        created = min(stamps) if stamps else None
    repo, links = _repo_from(_npm_repo_urls(doc))
    desc = str(doc.get("description") or "")
    hold = bool(latest and str(latest).endswith("-security")) or desc.lower().startswith("security holding package")
    weekly = None  # stays None when the downloads API is down: "unknown", never "zero"
    try:
        dl_res = fetcher(f"{downloads_base}/downloads/point/last-week/{quote(name, safe='@/')}", timeout)
        if dl_res.status == 200:
            d = _json(dl_res).get("downloads")
            weekly = d if isinstance(d, int) and not isinstance(d, bool) else None
        elif dl_res.status == 404:
            weekly = 0
    except NetworkError:
        pass
    return Facts(
        NPM, name, exists=True, first_published=_iso(created), latest_version=latest, release_count=len(versions),
        repo_url=repo, link_count=links, weekly_downloads=weekly, security_hold=hold, fetched_at=time.time(),
    )


# ---------------------------------------------------------------- cache


def default_cache_dir(env: Optional[dict] = None) -> Path:
    env = os.environ if env is None else env
    if env.get("AMAGI_PKGCHECK_CACHE_DIR"):
        return Path(env["AMAGI_PKGCHECK_CACHE_DIR"])
    if sys.platform == "win32":
        root = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        root = str(Path.home() / "Library" / "Caches")
    else:
        root = env.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(root) / "amagi-pkgcheck"


NEGATIVE_TTL = 900.0  # a "does not exist" answer is trusted for 15 minutes at most


class Cache:
    """Facts cached as small JSON files, keyed by registry URL + package. Failures never raise."""

    def __init__(self, directory: Optional[Path], ttl_hours: float = 6.0, enabled: bool = True):
        self.dir = Path(directory) if directory else None
        self.ttl = max(0.0, ttl_hours) * 3600
        self.enabled = enabled and self.dir is not None and self.ttl > 0

    def _path(self, ecosystem: str, name: str, base: str) -> Path:
        h = hashlib.sha256(f"{ecosystem}|{name}|{base}".encode()).hexdigest()[:24]
        return self.dir / f"{ecosystem}-{h}.json"

    def get(self, ecosystem: str, name: str, base: str, now: Optional[float] = None) -> Optional[Facts]:
        if not self.enabled:
            return None
        now = time.time() if now is None else now
        try:
            d = json.loads(self._path(ecosystem, name, base).read_text(encoding="utf-8"))
            facts = Facts.from_dict(d)
        except (OSError, ValueError, TypeError):
            return None
        ttl = self.ttl if facts.exists else min(self.ttl, NEGATIVE_TTL)
        if now - facts.fetched_at > ttl or facts.fetched_at > now + 60:
            return None
        return facts

    def put(self, facts: Facts, base: str) -> None:
        if not self.enabled:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            p = self._path(facts.ecosystem, facts.name, base)
            tmp = p.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(facts.to_dict()), encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass
