#!/usr/bin/env python3
"""Daily refresh of kids classes (data/classes_sac.json).

Drops classes whose session has ended and checks the rest against their
official source page. Each class is handled independently: one provider's site
being down never wipes another provider's listing.

Per class:
  1. Parse the session end date from the `session` field
     ("Oct 4 - Dec 6, 2026" -> 2026-12-06; "Ongoing enrollment" -> none).
  2. End date in the past -> drop it, whatever the page says. It used to be kept
     and flagged for review, and nobody reviewed it: by late December almost
     every class on the page had finished. build.py filters on the same date, so
     this only keeps the file tidy.
  3. Otherwise fetch the official `source` URL. Unreachable or unreadable
     (JS-rendered, bot-blocked) -> keep, flagged NEEDS REVIEW. We never drop a
     running class over a fetch failure.

An empty list is a valid result (between seasons) and must not block the nightly
push; the page then says there are no current sessions.

Deliberately NOT automated (reported for a human instead):
  - price / schedule / openings changes (too easy to mis-scrape)
  - next season's sessions (added by hand from the registration sites)
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CLASSES_JSON = os.path.join(DATA, "classes_sac.json")
UA = "sacmoms-refresh/1.0 (daily refresh; contact via github.com/mingleiw/sacmoms)"

MONTHS = {m.lower(): i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"])}
# 3-letter lookups for session strings like "Oct 4 - Dec 6, 2026"
MONTH_ABBR = {k[:3]: v for k, v in MONTHS.items()}

SESSION_RE = re.compile(
    r"([A-Za-z]{3,9})\s+(\d{1,2})\s*[-\u2013\u2014]\s*"
    r"(?:([A-Za-z]{3,9})\s+)?(\d{1,2}),?\s*(\d{4})")


def fetch(url, retries=4):
    body = ""
    for _ in range(retries):
        r = subprocess.run(["curl", "-sL", "--max-time", "40", "-A", UA, url],
                           capture_output=True, text=True)
        body = r.stdout or ""
        if body and "sgcaptcha" not in body:
            return body
        time.sleep(10)
    return body


def page_text(html_doc):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html_doc, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    return re.sub(r"\s+", " ", t)


def session_end(session):
    """End date of a session string, or None for ongoing/unknown."""
    if not session:
        return None
    m = SESSION_RE.search(session)
    if not m:
        return None
    end_month = m.group(3) or m.group(1)
    try:
        return dt.date(int(m.group(5)), MONTH_ABBR[end_month.lower()[:3]], int(m.group(4)))
    except (KeyError, ValueError):
        return None


def significant_words(name):
    stop = {"kids", "kid", "youth", "junior", "jr", "little", "tiny", "class",
            "classes", "club", "team", "league", "level", "lessons", "lesson"}
    return [w for w in re.findall(r"[A-Za-z0-9]+", name.lower())
            if w not in stop and len(w) > 2]


def name_on_page(name, text):
    tl = text.lower()
    if name.lower() in tl:
        return True
    words = significant_words(name)
    return len(words) >= 2 and all(w in tl for w in words)


def refresh_class(cls, today):
    """Returns (keep: bool, note: str)."""
    name = cls.get("name", "?")
    url = cls.get("source") or cls.get("registration_url") or ""
    end = session_end(cls.get("session", ""))
    if end is not None and end < today:
        return False, "session ended %s" % end.isoformat()

    if not url:
        return True, "no source URL; kept (NEEDS REVIEW)"

    text = page_text(fetch(url))
    if len(text) < 1500:
        # JS-rendered, bot-blocked, or down: unverifiable, never drop.
        return True, "page unverifiable; kept (NEEDS REVIEW)"

    on_page = name_on_page(name, text)
    if end:
        return True, "session current through %s" % end.isoformat()
    if on_page:
        return True, "ongoing; listed on source page"
    return True, "ongoing; name not found on page (layout may have changed), kept"


def main():
    today = dt.date.today()
    try:
        with open(CLASSES_JSON, encoding="utf-8") as f:
            classes = json.load(f)
    except (OSError, ValueError) as ex:
        print("ERROR: cannot read %s: %s" % (CLASSES_JSON, ex), file=sys.stderr)
        return 1
    if not isinstance(classes, list):
        print("ERROR: %s is not a list" % CLASSES_JSON, file=sys.stderr)
        return 1

    kept, dropped, review = [], [], []
    for cls in classes:
        try:
            keep, note = refresh_class(cls, today)
        except Exception as ex:  # noqa: BLE001 - per-class fail-soft
            keep, note = True, "verification crashed (%s); kept" % ex
        print("  [%s] %s -- %s" % ("keep" if keep else "DROP", cls.get("name"), note))
        (kept if keep else dropped).append(cls)
        if "NEEDS REVIEW" in note:
            review.append(cls.get("name"))

    with open(CLASSES_JSON, "w", encoding="utf-8") as f:
        json.dump(kept, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print("classes refresh: %d kept, %d dropped, %d need review" %
          (len(kept), len(dropped), len(review)))
    if len(kept) < 5:
        print("  NEEDS REVIEW: only %d class(es) left; add the next season's sessions" % len(kept))
    for n in review:
        print("  NEEDS REVIEW: %s" % n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
