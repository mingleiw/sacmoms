#!/usr/bin/env python3
"""Daily check of Sacramento Children's Museum recurring programs.

Fetches the museum's program pages and keeps the hand-added weekly SCM entries
in data/events.json (tagged origin="scm") in sync. Verifies each program page
still describes a weekly recurrence; updates day/time if the museum changed the
schedule. Programs can be seasonal ("This August, September, October, and
November, every Tuesday"): the months the page names are stored on the entry and
build.py lists it only in those. A page that loads but no longer describes a
weekly program gets an empty month list, which hides it until the page says
otherwise. An unreachable page exits nonzero and leaves events.json untouched.
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVENTS_JSON = os.path.join(ROOT, "data", "events.json")
ORIGIN = "scm"
UA = "sacmoms-refresh/1.0 (daily refresh; contact via github.com/mingleiw/sacmoms)"

# program page -> expected weekly signal (regex, case-insensitive)
PROGRAMS = {
    "Tiny Tuesday": {
        "url": "https://sackids.org/programs/tiny-tuesday/",
        "weekly": r"every tuesday",
    },
}

WEEKDAY = {"monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4,
           "friday": 5, "saturday": 6, "sunday": 0}


MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


def program_months(text, weekly):
    """Month numbers the weekly program runs in; None = all year, [] = not weekly."""
    hits = list(re.finditer(weekly, text, re.I))
    if not hits:
        return []
    named = []
    for m in hits:
        # Only the sentence making the weekly promise, so a date elsewhere on
        # the page isn't read as the season. Case matters: "may" is also a verb.
        before = re.split(r"[.!?]", text[max(0, m.start() - 200):m.start()])[-1]
        after = re.split(r"[.!?]", text[m.end():m.end() + 200])[0]
        named += re.findall(r"\b(%s)\b" % "|".join(MONTHS), before + " " + after)
    return sorted({MONTHS.index(n) + 1 for n in named}) or None


def fetch(url):
    return subprocess.run(
        ["curl", "-sL", "--max-time", "30", "-A", UA, url],
        capture_output=True, text=True,
    ).stdout


def main():
    events = json.load(open(EVENTS_JSON))
    by_title = {e["title"]: e for e in events if e.get("origin") == ORIGIN}
    problems, checked = [], []

    for title, spec in PROGRAMS.items():
        html = fetch(spec["url"])
        if not html or len(html) < 1000:
            problems.append(f"{title}: program page unreachable")
            continue
        # Scripts first: the SEO metadata says "every Tuesday" with no season.
        text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text)
        months = program_months(text, spec["weekly"])
        if title in by_title:
            if months is None:
                by_title[title].pop("months", None)
            else:
                by_title[title]["months"] = months
            print(f"  {title}: months {'all year' if months is None else months or 'none, hidden'}")
        m = re.search(r"every (monday|tuesday|wednesday|thursday|friday|saturday|sunday)",
                      text, re.I)
        if m and title in by_title:
            want_day = WEEKDAY[m.group(1).lower()]
            e = by_title[title]
            if e.get("day") != want_day:
                print(f"  RESCHEDULED: {title} day {e.get('day')} -> {want_day}")
                e["day"] = want_day
        checked.append(title)

    if problems:
        for p in problems:
            print(f"ERROR: {p}", file=sys.stderr)
        return 1

    json.dump(events, open(EVENTS_JSON, "w"), indent=1, ensure_ascii=False)
    open(EVENTS_JSON, "a").write("\n")
    print(f"scm refresh: checked {len(checked)} program(s): {', '.join(checked)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
