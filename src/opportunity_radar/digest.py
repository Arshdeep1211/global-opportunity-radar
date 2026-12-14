"""Local Markdown digest of screened opportunities and source health."""
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlsplit


def _text(value):
    plain = escape(str(value or "").replace("\r", " ").replace("\n", " "), quote=False)
    for mark in ("\\", "*", "_", "`", "[", "]", "#"):
        plain = plain.replace(mark, "\\" + mark)
    return plain


def _date(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _entry(item):
    title = _text(item.get("title") or "Untitled")
    source = _text(item.get("source"))
    url = str(item.get("canonical_url") or item.get("url") or "")
    try:
        parsed = urlsplit(url)
        safe = parsed.scheme == "https" and parsed.hostname and not parsed.username and not any(c.isspace() or c in "<>" for c in url)
    except ValueError:
        safe = False
    link = f" — <{url}>" if safe else ""
    return f"- **{title}** ({source}){link}"


def build_digest(records, provider_runs, screening_reason, days=7, now=None):
    if not isinstance(days, int) or not 1 <= days <= 90:
        raise ValueError("days must be between 1 and 90")
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    eligible = [item for item in records if item.get("review_state") not in {"dismissed", "blocked", "submitted"} and screening_reason(item) is None]
    recent = [item for item in eligible if (seen := _date(item.get("first_seen"))) and cutoff <= seen <= now]
    saved = [item for item in eligible if item.get("review_state") in {"saved", "proposed"}]
    failures = [run for run in provider_runs if run.get("status") in {"error", "rate_limited"}]
    verified = [item for item in eligible if item.get("verification_state") == "verified"]
    lines = [f"# Opportunity digest — {now.date().isoformat()}", "", f"New screening-pass leads in the last {days} days: {len(recent)}. Verified by you: {len(verified)}. Saved or proposed: {len(saved)}. Sources needing attention: {len(failures)}.", "", "## Recently found", ""]
    lines += [_entry(item) for item in recent[:10]] or ["None."]
    lines += ["", "## Saved and proposed", ""]
    lines += [_entry(item) for item in saved[:10]] or ["None."]
    lines += ["", "## Sources needing attention", ""]
    lines += [f"- {_text(run.get('channel'))} / {_text(run.get('source'))}: {_text(run.get('error') or 'scan failed')}" for run in failures] or ["None."]
    lines += ["", "Review the source listing before applying. Unknown eligibility or application cost still needs checking.", ""]
    return "\n".join(lines)
