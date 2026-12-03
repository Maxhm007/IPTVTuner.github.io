"""Refresh the generated channel status table in the repository README."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from iptv_self_heal import (approved_free_url, catalog_key, credential_style, is_restricted, load_approved_free,
                            parse_playlist)


START = "<!-- CHANNEL-STATUS:START -->"
END = "<!-- CHANNEL-STATUS:END -->"
DHAKA = ZoneInfo("Asia/Dhaka")


def table_cell(value):
    return str(value).replace("|", r"\|").replace("\n", " ")


def playlist_url_dates(playlist_path):
    """Track when a channel/URL pair first appeared in its current stint."""
    def git(*arguments):
        return subprocess.check_output(
            ["git", "-C", str(playlist_path.parent), *arguments], text=True, encoding="utf-8"
        )

    if git("rev-parse", "--is-shallow-repository").strip() == "true":
        raise ValueError("Full playlist history is required for link update dates.")
    filename = playlist_path.name
    commits = git("log", "--first-parent", "--reverse", "--format=%H %cI", "--", filename)
    dates = {}
    for line in commits.splitlines():
        commit, timestamp = line.split(maxsplit=1)
        files = git("ls-tree", "--name-only", commit, "--", filename)
        if not files.strip():
            dates = {}
            continue
        entries = parse_playlist(git("show", f"{commit}:./{filename}"))
        current = {(catalog_key(entry), entry["url"]) for entry in entries}
        dates = {pair: dates.get(pair, timestamp) for pair in current}
    return dates


PAGE_URL = "https://maxhm007.github.io/IPTVTuner.github.io/"
REPORT_URL = "https://github.com/Maxhm007/IPTVTuner.github.io/blob/iptv-state/IPTV-V008-health.md"
# Broadcaster-provided viewing links, not stream URLs. Never export these to the M3U.
BROWSER_LINKS = {
    # Listed at https://channeli.us/live/ for the Dhaka broadcast.
    "id:channeli.bd": (
        ("Watch on YouTube", "https://www.youtube.com/channel/UCA9CI-VL_LzlIROr2_n4iqA/live"),
        ("Broadcaster’s live page", "https://channeli.us/live/"),
    ),
}
STALE_AFTER = timedelta(hours=2)
STATUSES = {
    "working": "Verified working",
    "unverified": "Unverified",
    "offline": "Offline",
    "unapproved": "No approved stream",
}


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def format_date(value):
    t = timestamp(value)
    return t.astimezone(DHAKA).strftime("%d %b %Y, %I:%M %p") if t else "—"


def classify(entry, record, approved):
    if entry["inactive"]:
        needs_approval = is_restricted(entry) or credential_style(entry["url"])
        return "unapproved" if needs_approval and not approved_free_url(entry, approved) else "offline"
    if (record.get("status") == "active" and record.get("probe_status") == "healthy"
            and record.get("last_working_url") == entry["url"]):
        return "working"
    return "unverified"


def snapshot(playlist_path, state_path=None):
    entries = parse_playlist(playlist_path.read_text(encoding="utf-8"))
    if not entries:
        raise ValueError("Cannot generate a channel table from an empty playlist.")
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path else {}
    approved = load_approved_free()
    dates = playlist_url_dates(playlist_path)
    rows = []
    for entry in entries:
        key = catalog_key(entry)
        rec = state.get("channels", {}).get(key, {})
        # last_checked is a processing timestamp; restricted channels with no approved
        # URL are not playback-tested. Do not present that timestamp as a playback check.
        status = classify(entry, rec, approved)
        checked = rec.get("last_checked") if status != "unapproved" else None
        rows.append((entry["display"], entry.get("group") or "—", status,
                     dates.get((key, entry["url"])), checked, BROWSER_LINKS.get(key, ())))
    latest = state.get("last_run")
    return rows, latest if timestamp(latest) else None


def is_stale(value, now=None):
    t = timestamp(value)
    return not t or (now or datetime.now(timezone.utc)) - t >= STALE_AFTER


def counts_text(data):
    counts = Counter(row[2] for row in data)
    return " | ".join([f"Total: {len(data)}"] +
                      [f"{label}: {counts[key]}" for key, label in STATUSES.items()])


def refresh(readme_path, playlist_path, state_path=None):
    data, latest = snapshot(playlist_path, state_path)
    rows = [START, "## Channel Status", "", f"**{counts_text(data)}**", "",
            f"**Last completed check (Dhaka):** {format_date(latest)}."]
    if is_stale(latest):
        rows.extend(["", "**Warning:** No completed check in the last two hours, or no report is available."])
    rows.extend(["", "Verified working means confirmed in the last available check; Unverified means enabled but not confirmed. Watch links open external players and are not part of the M3U. Last link change comes from playlist history, not routine checks. Times are in Dhaka.",
                 "", "| # | Channel | Category | Status | Last link change | Last checked |",
                 "| ---: | --- | --- | --- | --- | --- |"])
    for i, (name, category, status, changed, checked, watch) in enumerate(data, 1):
        channel = table_cell(name)
        for label, url in watch:
            channel += f" · [{label}]({url})"
        rows.append(f"| {i} | {channel} | {table_cell(category)} | {STATUSES[status]} | "
                    f"{format_date(changed)} | {format_date(checked)} |")
    rows.extend(["", f"[Open the live status page]({PAGE_URL}) · [Latest health report]({REPORT_URL})", END])
    before, rem = readme_path.read_text(encoding="utf-8").split(START, 1)
    _, after = rem.split(END, 1)
    readme_path.write_text(before + "\n".join(rows) + after, encoding="utf-8")


def render_html(output_path, playlist_path, state_path):
    data, latest = snapshot(playlist_path, state_path)
    counts = Counter(row[2] for row in data)
    cards = "".join(f"<div><strong>{counts[k]}</strong><span>{label}</span></div>"
                    for k, label in STATUSES.items())
    body = []
    for i, (name, category, status, changed, checked, watch) in enumerate(data, 1):
        channel = escape(name)
        if watch:
            channel += "<br>" + " · ".join(
                f"<a href='{escape(url, quote=True)}'>{escape(label)}</a>" for label, url in watch
            )
        body.append(f"<tr><td>{i}</td><th scope='row'>{channel}</th><td>{escape(category)}</td>"
                    f"<td><span class='badge {status}'>{STATUSES[status]}</span></td>"
                    f"<td>{format_date(changed)}</td><td>{format_date(checked)}</td></tr>")
    latest_display = (f"<time id='last-run' datetime='{escape(latest)}'>{format_date(latest)}</time>"
                      if latest else "No report available")
    initially_hidden = "" if is_stale(latest) else " hidden"
    output_path.write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>IPTV Tuner · Channel Status</title>
<style>
:root {{color-scheme:dark; font:16px system-ui,sans-serif; background:#0b1220; color:#eef4ff}}
main {{max-width:76rem; margin:auto; padding:clamp(1rem,4vw,3rem)}}
h1 {{font-size:clamp(1.9rem,5vw,3rem);margin:.2em 0}} p {{line-height:1.55}}
a {{color:#9ddcff}} .muted {{color:#b9c8dd}}
.cards {{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));gap:.75rem;margin:1.2rem 0}}
.cards div {{background:#152238;padding:1rem;border-radius:.7rem}}
.cards strong,.cards span {{display:block}} .cards strong {{font-size:1.65rem}}
.warning {{background:#44340d;color:#ffecab;border:1px solid #927027;border-radius:.55rem;padding:.75rem}}
.scroll {{overflow:auto;border:1px solid #334460;border-radius:.7rem}}
table {{border-collapse:collapse;width:100%;text-align:left;min-width:44rem}}
th,td {{padding:.65rem .75rem;border-bottom:1px solid #263750}}
thead {{background:#192944}} tbody tr:nth-child(even) {{background:#101a2c}}
.badge {{display:inline-block;padding:.23rem .55rem;border-radius:.35rem;white-space:nowrap}}
.working {{background:#153e34;color:#a7f6ce}} .unverified {{background:#4d3b14;color:#ffe5a0}}
.offline {{background:#4e2431;color:#ffd0d7}} .unapproved {{background:#2d3650;color:#dde5fa}}
</style></head>
<body><main>
<p class="muted">IPTV V008 · {len(data)} channels</p>
<h1>Channel status</h1>
<p>Last completed check: {latest_display} (Dhaka time)</p>
<p id="stale-warning" class="warning" role="status"{initially_hidden}>Checks are stale or no report is available. These results may no longer reflect playback.</p>
<div class="cards" aria-label="Channel totals">{cards}</div>
<p class="muted">Unverified means enabled in the playlist but not confirmed by the checker. Watch links open external players and are not part of the M3U. Last link change and last checked are separate. Times are in Dhaka.</p>
<p><a href="IPTV-V008.m3u">Download playlist</a> · <a href="{REPORT_URL}">Health report</a></p>
<div class="scroll" role="region" aria-label="Channel status table" tabindex="0"><table>
<thead><tr><th scope="col">#</th><th scope="col">Channel</th><th scope="col">Category</th><th scope="col">Status</th><th scope="col">Last link change</th><th scope="col">Last checked</th></tr></thead>
<tbody>{''.join(body)}</tbody></table></div>
</main><script>
const lastRun = document.getElementById("last-run");
const banner = document.getElementById("stale-warning");
function updateFreshness() {{
  const checkedAt = lastRun ? Date.parse(lastRun.dateTime) : NaN;
  banner.hidden = Number.isFinite(checkedAt) && Date.now() - checkedAt < 2 * 60 * 60 * 1000;
}}
updateFreshness();
setInterval(updateFreshness, 60000);
</script></body></html>
""", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("playlist", type=Path)
    parser.add_argument("--health-state", type=Path)
    parser.add_argument("--html", action="store_true")
    args = parser.parse_args()
    if args.html:
        if not args.health_state:
            parser.error("--html requires --health-state")
        render_html(args.output, args.playlist, args.health_state)
    else:
        refresh(args.output, args.playlist, args.health_state)
