#!/usr/bin/env python3
"""Generate assets/activity.svg — a GitHub contribution activity card.

Self-contained: Python standard library only (no pip install in the workflow).
Reads GITHUB_TOKEN from the environment and pulls the contribution calendar via
the GitHub GraphQL API. The card is deterministic for the same input data, so
the workflow's "commit if it changed" step stays quiet on unchanged days.

Exit codes:
    0  success (including a legitimate "0 contributions" result)
    1  data source unavailable / invalid — do NOT overwrite a good SVG
"""

import datetime as dt
import html
import json
import os
import sys
import time
import urllib.error
import urllib.request

USER = (
    os.environ.get("ACTIVITY_USER")
    or os.environ.get("GITHUB_ACTOR")
    or "ms-seven"
)
TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUT = os.environ.get("ACTIVITY_SVG") or os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "activity.svg")
)

QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            contributionLevel
          }
        }
      }
    }
  }
}
"""

LEVEL_COLOR = {
    "NONE": "#161b22",
    "FIRST_QUARTILE": "#0e4429",
    "SECOND_QUARTILE": "#006d32",
    "THIRD_QUARTILE": "#26a641",
    "FOURTH_QUARTILE": "#39d353",
}
LEVEL_BORDER = "#30363d"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
          "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def gql_once(query, variables):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Authorization": "bearer " + TOKEN,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "ms-seven-activity-card",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    if "errors" in payload:
        raise RuntimeError("GraphQL errors: " + json.dumps(payload["errors"])[:400])
    data = payload.get("data") or {}
    if data.get("user") is None:
        raise RuntimeError("user not found (check ACTIVITY_USER / token scope)")
    return data["user"]["contributionsCollection"]["contributionCalendar"]


def gql(query, variables, tries=3):
    last = None
    for i in range(tries):
        try:
            return gql_once(query, variables)
        except Exception as exc:  # noqa: BLE001 - surface after retries
            last = exc
            if i + 1 < tries:
                time.sleep(2 * (i + 1))
    raise last


def parse_days(calendar):
    """Flatten weeks into a date-sorted list of {date, count, level}."""
    days = []
    for week in calendar.get("weeks", []):
        for d in week.get("contributionDays", []):
            days.append({
                "date": dt.date.fromisoformat(d["date"]),
                "count": int(d["contributionCount"]),
                "level": d["contributionLevel"],
            })
    days.sort(key=lambda x: x["date"])
    return days


def streaks(days):
    today = dt.date.today()
    # Current streak: start today, or yesterday if today is still empty.
    idx = len(days) - 1
    while idx >= 0 and days[idx]["date"] > today:  # skip future placeholder days
        idx -= 1
    if idx >= 0 and days[idx]["count"] == 0:
        idx -= 1
    current = 0
    while idx >= 0 and days[idx]["count"] > 0:
        current += 1
        idx -= 1

    longest = run = 0
    for d in days:
        if d["count"] > 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0
    return current, longest


def render(calendar, user):
    days = parse_days(calendar)
    if not days:
        raise RuntimeError("contribution calendar returned 0 weeks — source looks broken")

    total = int(calendar.get("totalContributions", 0))
    active = sum(1 for d in days if d["count"] > 0)
    current, longest = streaks(days)

    # ---- self-check: distinguish "0 hits" from "scanner failed" ------------
    sys.stderr.write(
        f"[activity-card] user={user} weeks={len(calendar.get('weeks', []))} "
        f"days={len(days)} active_days={active} total={total} "
        f"streak={current}/{longest}\n"
    )
    if len(days) < 300:
        raise RuntimeError(
            f"only {len(days)} days returned (expected ~371) — calendar looks truncated"
        )

    # ---- layout -------------------------------------------------------------
    cell, gap = 10, 3
    step = cell + gap
    cols = 53
    left, top = 46, 56
    grid_w = cols * step - gap
    grid_h = 7 * step - gap
    width = left + grid_w + 22
    height = top + grid_h + 40

    # Grid starts on the Sunday of the first week.
    first = days[0]["date"]
    start = first - dt.timedelta(days=first.weekday() + 1 if first.weekday() != 6 else 0)
    by_date = {d["date"]: d for d in days}

    out = []
    a = out.append
    a(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
      f'viewBox="0 0 {width} {height}" role="img" '
      f'aria-label="{html.escape(user)} GitHub activity">')
    a('<defs><style>'
      'text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}'
      '</style></defs>')
    a(f'<rect width="{width}" height="{height}" rx="10" fill="#0d1117" '
      f'stroke="#30363d"/>')

    # Header
    a(f'<text x="20" y="30" fill="#e6edf3" font-size="15" font-weight="700">'
      f'{html.escape(user)}\'s GitHub activity</text>')
    a(f'<text x="20" y="48" fill="#8b949e" font-size="11">'
      f'{total:,} contributions in the last year</text>')

    # Month labels
    seen_months = {}
    for d in days:
        key = (d["date"].year, d["date"].month)
        if key not in seen_months:
            col = (d["date"] - start).days // 7
            seen_months[key] = col
    for (year, month), col in seen_months.items():
        if 0 <= col <= cols - 2:
            a(f'<text x="{left + col * step}" y="{top - 8}" fill="#8b949e" '
              f'font-size="10">{MONTHS[month - 1]}</text>')

    # Cells
    for col in range(cols):
        for row in range(7):
            date = start + dt.timedelta(weeks=col, days=row)
            d = by_date.get(date)
            level = d["level"] if d else "NONE"
            color = LEVEL_COLOR.get(level, LEVEL_COLOR["NONE"])
            x = left + col * step
            y = top + row * step
            title = f'{date.isoformat()}: {d["count"]} contribution(s)' if d else date.isoformat()
            a(f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2" '
              f'fill="{color}" stroke="{LEVEL_BORDER}" stroke-width="0.6">'
              f'<title>{html.escape(title)}</title></rect>')

    # Legend
    legend_y = top + grid_h + 22
    a(f'<text x="{left}" y="{legend_y + 8}" fill="#8b949e" font-size="10">Less</text>')
    for i, level in enumerate(["NONE", "FIRST_QUARTILE", "SECOND_QUARTILE",
                               "THIRD_QUARTILE", "FOURTH_QUARTILE"]):
        a(f'<rect x="{left + 30 + i * 13}" y="{legend_y}" width="10" height="10" rx="2" '
          f'fill="{LEVEL_COLOR[level]}" stroke="{LEVEL_BORDER}" stroke-width="0.6"/>')
    a(f'<text x="{left + 30 + 5 * 13 + 4}" y="{legend_y + 8}" fill="#8b949e" '
      f'font-size="10">More</text>')

    # Right-side summary
    rx = left + grid_w + 14
    a(f'<text x="{rx}" y="{top + 14}" fill="#e6edf3" font-size="11" font-weight="700">'
      f'{active} active days</text>')
    a(f'<text x="{rx}" y="{top + 32}" fill="#8b949e" font-size="10">'
      f'streak {current} / max {longest}</text>')

    a('</svg>')
    return "\n".join(out) + "\n"


def main():
    if not TOKEN:
        sys.stderr.write(
            "[activity-card] FATAL: GITHUB_TOKEN is empty — cannot read the "
            "contribution calendar (this is a config failure, not 0 contributions)\n"
        )
        return 1
    try:
        calendar = gql(QUERY, {"login": USER})
        svg = render(calendar, USER)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"[activity-card] FATAL: {exc}\n")
        return 1

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(svg)
    sys.stderr.write(f"[activity-card] wrote {OUT} ({len(svg)} bytes)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
