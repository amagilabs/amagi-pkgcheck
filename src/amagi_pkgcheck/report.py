"""Text and JSON output for results."""

from __future__ import annotations

from typing import Optional

from .models import BLOCK, INFO, NPM, WARN, PackageResult

TAGS = {BLOCK: "BLOCK", WARN: "WARN", INFO: "??", "ok": "ok"}


def status(res: PackageResult, strict: bool) -> str:
    return res.worst(strict)


def facts_line(res: PackageResult) -> Optional[str]:
    f = res.facts
    if f is None or not f.exists:
        return None
    parts = []
    if f.latest_version:
        parts.append(f"latest {f.latest_version}")
    if f.release_count is not None:
        parts.append(f"{f.release_count} release{'s' if f.release_count != 1 else ''}")
    parts.append(f"first published {f.first_published[:10]}" if f.first_published else "first publish date unknown")
    parts.append(f"repo {f.repo_url}" if f.repo_url else "no repo link")
    if f.ecosystem == NPM:
        parts.append(f"{f.weekly_downloads} downloads last week" if f.weekly_downloads is not None
                     else "download count unavailable")
    else:
        parts.append("downloads: not published by PyPI")
    return ", ".join(parts)


def format_text(results: list, strict: bool = False, verbose: bool = False, notes: Optional[list] = None) -> str:
    lines = []
    width = min(32, max((len(r.req.name) for r in results), default=0))
    for r in results:
        st = status(r, strict)
        tag = TAGS[st]
        eco = r.req.ecosystem
        head = f"{tag:<6} {r.req.name:<{width}}  {eco:<4}"
        pad = " " * (len(head) + 2)
        if r.findings:
            for i, f in enumerate(r.findings):
                label = f.code + (" (strict)" if strict and f.severity == WARN else "")
                lines.append(f"{head if i == 0 else pad[:-2]}  {label}: {f.message}")
        else:
            lines.append(f"{head}  {r.note or 'no findings'}")
        if verbose:
            fl = facts_line(r)
            if fl:
                lines.append(f"{pad}{fl}")
    counts = {BLOCK: 0, WARN: 0, INFO: 0, "ok": 0}
    for r in results:
        counts[status(r, strict)] += 1
    summary = f"{len(results)} checked: {counts[BLOCK]} blocked, {counts[WARN]} warned, {counts['ok']} ok"
    if counts[INFO]:
        summary += f", {counts[INFO]} unverified"
    lines.append("")
    lines.append(summary)
    for n in notes or []:
        lines.append(f"note: {n}")
    return "\n".join(lines)


def to_json(results: list, strict: bool = False, notes: Optional[list] = None) -> dict:
    out = []
    for r in results:
        out.append({
            "package": r.req.name,
            "ecosystem": r.req.ecosystem,
            "spec": r.req.spec,
            "source": r.req.source,
            "status": status(r, strict),
            "allowed": r.allowed,
            "popular_rank": r.popular_rank,
            "findings": [{"code": f.code, "severity": f.severity, "message": f.message} for f in r.findings],
            "facts": r.facts.to_dict() if r.facts else None,
            "note": r.note,
        })
    return {"strict": strict, "results": out, "notes": notes or []}
