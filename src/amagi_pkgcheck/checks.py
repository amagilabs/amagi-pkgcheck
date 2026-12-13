"""Turn a requested package into findings.

Severity model: `block` for a package that does not exist, one an npm security placeholder has
replaced, or one that looks like a popular package without being one. `warn` for new packages,
barely downloaded npm packages and packages with no source repo (promoted to block by strict mode).
`info` when the registry could not be reached; that never blocks.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timezone
from typing import Optional

from .config import Config
from .models import BLOCK, INFO, NPM, PYPI, WARN, Facts, Finding, PackageResult, Req
from .registry import Cache, Fetcher, NetworkError, fetch_npm, fetch_pypi, parse_time
from .typo import find_lookalikes, popular_rank

REGISTRY_LABEL = {PYPI: "PyPI", NPM: "npm"}


def _base(cfg: Config, eco: str) -> str:
    return cfg.pypi_url if eco == PYPI else cfg.npm_url


def get_facts(req: Req, cfg: Config, fetcher: Fetcher, cache: Optional[Cache]) -> Facts:
    base = _base(cfg, req.ecosystem)
    if cache is not None:
        hit = cache.get(req.ecosystem, req.key, base)
        if hit is not None:
            return hit
    if req.ecosystem == PYPI:
        facts = fetch_pypi(req.key, base, fetcher, cfg.timeout)
    else:
        facts = fetch_npm(req.name, base, cfg.npm_downloads_url, fetcher, cfg.timeout)
    complete = facts.ecosystem == PYPI or not facts.exists or facts.weekly_downloads is not None
    if cache is not None and complete:
        cache.put(facts, base)
    return facts


def age_days(iso: Optional[str], now: Optional[datetime] = None) -> Optional[float]:
    dt = parse_time(iso)
    if dt is None:
        return None
    now = now or datetime.now(timezone.utc)
    return (now - dt).total_seconds() / 86400


def _ago(days: float) -> str:
    if days < 1:
        return "less than a day ago"
    if days < 2:
        return "1 day ago"
    return f"{int(days)} days ago"


def check_package(req: Req, cfg: Config, fetcher: Fetcher, cache: Optional[Cache] = None,
                  now: Optional[datetime] = None) -> PackageResult:
    res = PackageResult(req)
    eco, label = req.ecosystem, REGISTRY_LABEL[req.ecosystem]
    if cfg.is_allowed(eco, req.name):
        res.allowed = True
        res.note = "allowlisted"
        return res
    res.popular_rank = popular_rank(eco, req.name)
    if res.popular_rank is not None:
        res.note = f"in the bundled {label} top list (rank {res.popular_rank}); registry not queried"
        return res

    if cfg.typo_check:
        for la in find_lookalikes(eco, req.name):
            how = "one edit away from" if la.kind == "edit" else "looks like"
            res.findings.append(Finding(
                "typosquat", BLOCK,
                f"{how} the popular {label} package {la.target!r} (rank {la.rank}); not on the popular list itself",
            ))

    try:
        facts = get_facts(req, cfg, fetcher, cache)
    except NetworkError as e:
        res.findings.append(Finding("unverified", INFO, f"could not reach the {label} registry ({e}); not checked"))
        return res
    res.facts = facts

    if not facts.exists:
        res.findings.append(Finding(
            "not-found", BLOCK,
            f"not on {label}. If an AI suggested it, the name may be invented (slopsquatting)",
        ))
        return res
    if facts.security_hold:
        res.findings.append(Finding(
            "security-hold", BLOCK,
            "npm replaced this package with a security placeholder (the original was removed as malicious)",
        ))
        return res
    d = age_days(facts.first_published, now)
    if d is not None and d < cfg.new_days:
        res.findings.append(Finding(
            "new-package", WARN,
            f"first published {_ago(d)} ({facts.first_published[:10]}); threshold is {cfg.new_days} days",
        ))
    if eco == NPM and facts.weekly_downloads is not None and facts.weekly_downloads < cfg.min_downloads:
        res.findings.append(Finding(
            "low-downloads", WARN,
            f"{facts.weekly_downloads} downloads in the last week; threshold is {cfg.min_downloads}",
        ))
    if not facts.repo_url:
        extra = f" ({facts.link_count} other link(s), none to a known code host)" if facts.link_count else ""
        res.findings.append(Finding("no-repo", WARN, f"no source repository link in the registry metadata{extra}"))
    return res


def check_many(reqs: list, cfg: Config, fetcher: Fetcher, cache: Optional[Cache] = None,
               budget: Optional[float] = None, workers: int = 8) -> list:
    """Check packages in parallel, keeping input order. Lookups still running after `budget`
    seconds come back as `unverified` (fail open)."""
    if not reqs:
        return []
    if len(reqs) == 1 or workers <= 1:
        return [check_package(r, cfg, fetcher, cache) for r in reqs]
    pool = ThreadPoolExecutor(max_workers=min(workers, len(reqs)))
    futs = [pool.submit(check_package, r, cfg, fetcher, cache) for r in reqs]
    done, _ = wait(futs, timeout=budget)
    pool.shutdown(wait=False, cancel_futures=True)
    out = []
    for r, f in zip(reqs, futs):
        if f in done and not f.exception():
            out.append(f.result())
        else:
            pr = PackageResult(r)
            why = "time budget used up" if f not in done else f"internal error: {f.exception()!r}"
            pr.findings.append(Finding("unverified", INFO, f"not checked ({why})"))
            out.append(pr)
    return out
