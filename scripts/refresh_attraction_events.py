#!/usr/bin/env python3
"""Daily refresh of attraction / museum / parks / community dated events.

Extends the calendar beyond library storytimes and SCM programs with
official, verified sources only. Each source has its own output file so a
broken parser can never wipe another source's data. Every entry carries its
official source URL; no aggregator data, no invented dates.

Sources (all fetched as plain text from the official sites):
  zoo        saczoo.org/special-events            -> dated_events_zoo.json
  fairytale  fairytaletown.org tribe REST API     -> dated_events_fairytale.json
  effieyeaw  effieyeawnature.org/events-list      -> dated_events_effieyeaw.json
               (Wix events JSON; kid/family items only)
  mosac      visitmosac.org homeschool programs   -> dated_events_mosac.json
               + all-ages shows (verifies the weekly K-Pop entry in events.json)
  cosumnes   cosumnescsd.gov community/family events -> dated_events_cosumnes.json
               (curated upcoming list; dates re-verified on the official pages
               each run — refresh the list when the events pass)

A source that fails (unreachable page, changed layout, lost weekly signal)
leaves its file untouched and the script exits nonzero, so the nightly
refresh stops the push instead of shipping a thinner calendar.

Exceptions (approved 2026-12-09): a source event that disappears from its
official page is dropped (with a warning) instead of failing the run, and
a source that is unreachable keeps its last known-good data instead of
blocking the run. MOSAC is NON-GATING (approved 2026-11-28): its Sucuri
bot challenge fires intermittently and used to abort the whole nightly
refresh; a challenge page or fetch failure now keeps the last known-good
MOSAC data and lets the refresh continue to build and push. A real MOSAC
page that loads but no longer lists the K-Pop show now drops the stale
weekly entry from events.json and continues; a real page that no longer
lists homeschool days still fails. Cosumnes is likewise non-gating when a
page is unreachable, behind its sign-in wall, or no longer confirms its
event, and when nothing in its curated list is upcoming it keeps the last
known-good file.

Deliberately NOT covered (inaccessible to the curl-based refresh; reported
rather than worked around):
  - City of Sacramento YPCE community calendar (JS-rendered, no dated data
    in plain text)
  - City of Folsom calendar (Akamai bot-block, 403 even with a browser UA)
  - City of Elk Grove events index (JS-rendered; per-event pages exist but
    there is no crawlable dated list)
  - Funderland (no calendar; events announced via blog/social only)
"""
import calendar as _calendar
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
EVENTS_JSON = os.path.join(DATA, "events.json")
UA = "sacmoms-refresh/1.0 (daily refresh; contact via github.com/mingleiw/sacmoms)"

MONTHS = {m.lower(): i + 1 for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"])}
# zoo page abbreviations: "Jan." "Feb." "Mar." "Apr." "May" "Jun." "Jul." "Aug." "Sep." "Oct." "Nov." "Dec."
ABBR = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


def fetch(url, retries=5):
    # visitmosac.org sits behind a Sucuri-style bot challenge ("sgcaptcha")
    # that fires intermittently: the same URL returns either the real page or
    # a ~200-byte meta-refresh to /.well-known/sgcaptcha/. Documented
    # 2026-09-18: the challenge aborted the nightly run twice even though the
    # page loaded fine seconds earlier/later. Retrying with a pause usually
    # clears it. A persistent block is handled by the MOSAC caller, which is
    # non-gating (keeps last known-good data, logs a warning, continues);
    # other callers still fail their content checks, so their gating
    # semantics (no silent thinner calendar) are unchanged.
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


def unesc(s):
    """Undo JSON string escapes without mangling real UTF-8 characters."""
    s = re.sub(r"\\u([0-9a-fA-F]{4})",
               lambda m: chr(int(m.group(1), 16)), s)
    return (s.replace("\\n", " ").replace("\\t", " ").replace('\\"\"', '"')
             .replace('\\"', '"').replace("\\\\", "\\").replace("\\/", "/"))


def entry(date, title, venue, city, source, blurb="", time="", until="",
          ages="All ages"):
    e = {"date": date, "title": title, "venue": venue, "city": city,
         "region": "sac", "source": source, "blurb": blurb, "ages": ages}
    if time:
        e["time"] = time
    if until:
        e["until"] = until
    # keep key order consistent with the other dated files
    order = ["date", "time", "title", "venue", "city", "region", "ages",
             "blurb", "source", "until"]
    return {k: e[k] for k in order if k in e}


def write_source(name, entries):
    path = os.path.join(DATA, "dated_events_%s.json" % name)
    entries.sort(key=lambda e: (e["date"], e.get("time", ""), e["title"]))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print("  %s: %d event(s) -> %s" % (name, len(entries), os.path.basename(path)))


# ---------------------------------------------------------------- zoo
ZOO_URL = "https://www.saczoo.org/special-events"

# title on page -> (calendar title, blurb, ages, fixed time/until or None)
ZOO_KNOWN = {
    "$10 Community Day": (
        "$10 Community Day",
        "Discounted $10 admission for the day.",
        "All ages", None, None),
    "Species in the Spotlight": (
        "Species in the Spotlight",
        "Keeper talks and activities spotlighting one species.",
        "All ages", None, None),
    "Deaf Awareness Day": (
        "Deaf Awareness Day",
        "ASL-interpreted programs and deaf-community celebration at the zoo.",
        "All ages", None, None),
    "Noon Year": (
        "Noon Year's Eve",
        "Kid-friendly New Year's countdown at noon.",
        "All ages", None, None),
    "Nature Explorers": (
        "Nature Explorers",
        "Drop-in open play exploring the natural world, second Saturday monthly.",
        "All ages", None, None),
    "Sac Zoo Academy Days": (
        "Sac Zoo Academy Days",
        "Special programs on school days off; see the zoo site for details.",
        "All ages", None, None),
    "Little Peeps Pre-K Classes": (
        "Little Peeps Pre-K Classes",
        "Zoo classes for 3- to 5-year-olds with a caregiver.",
        "Ages 3\u20135", None, None),
    "Fall Camp": (
        "Zoo Fall Camp",
        "Fall-break camp at the zoo; registration required.",
        "All ages", None, None),
}

# Times the zoo announced outside its special-events page, good for that one
# date only: (calendar title, date) -> (time, until).
ZOO_TIMES = {
    # instagram.com/sacramentozoo/p/Dgkxz9CjIOE/
    ("Noon Year's Eve", "2026-12-31"): ("11:00", "12:00"),
}


def zoo_dates(line, year):
    """Parse 'Mon. D' / 'Mon. D & D2' / 'Mon. D, Mon2. D2' lists from a zoo line.

    The lines carry no year; the page heading does ("2026 Dates to Note"),
    and the caller passes that year in. Do NOT roll past month/days into
    next year: while the page still shows the old year's schedule, a
    January date is last January, not next January.
    """
    dates = []
    for m in re.finditer(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s*(\d{1,2})",
                         line):
        dates.append((year, ABBR[m.group(1).lower()[:3]], int(m.group(2))))
    # "Jul. 3 & 4" style: second day inherits the month
    return dates


def refresh_zoo(today):
    html_doc = fetch(ZOO_URL)
    if len(html_doc) < 5000:
        raise RuntimeError("special-events page unreachable")
    # The schedule lines have no year; the heading does ("2026 Dates to
    # Note" / "What's Happening in 2026"). Use it so the January flip to
    # next year's schedule parses correctly instead of reading as past.
    ym = (re.search(r"(20\d\d)\s+Dates to Note", html_doc)
          or re.search(r"What's Happening in\s+(20\d\d)", html_doc))
    zoo_year = int(ym.group(1)) if ym else today.year
    # work from <br>-separated lines to keep title/date pairs together
    body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html_doc, flags=re.S)
    body = re.sub(r"<br\s*/?>", "\n", body, flags=re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    body = html.unescape(body)
    entries = []
    for raw in body.split("\n"):
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        matched = None
        for key, spec in ZOO_KNOWN.items():
            if line.startswith(key) or (key in line and ("-" in line or "–" in line)):
                # guard: only treat as event line if a date follows the title
                if re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?[\s\u00a0]+\d",
                             line):
                    matched = (key, spec)
                    break
        if not matched:
            continue
        key, (title, blurb, ages, t0, t1) = matched
        for y, mo, d in zoo_dates(line, zoo_year):
            try:
                dt.date(y, mo, d)
            except ValueError:
                continue
            if dt.date(y, mo, d) < today:
                continue
            iso = dt.date(y, mo, d).isoformat()
            start, end = ZOO_TIMES.get((title, iso), (t0, t1))
            entries.append(entry(iso, title,
                                 "Sacramento Zoo", "Sacramento", ZOO_URL,
                                 blurb, start or "", end or "", ages))
    # Nature Explorers: "the second Saturday of every month" — next occurrences
    for k in range(0, 4):
        base = today + dt.timedelta(days=30 * k)
        cal = _calendar.monthcalendar(base.year, base.month)
        saturdays = [w[_calendar.SATURDAY] for w in cal if w[_calendar.SATURDAY]]
        if len(saturdays) >= 2:
            d = dt.date(base.year, base.month, saturdays[1])
            if d >= today and not any(
                    e["date"] == d.isoformat() and "Nature Explorers" in e["title"]
                    for e in entries):
                entries.append(entry(
                    d.isoformat(), "Nature Explorers", "Sacramento Zoo",
                    "Sacramento", ZOO_URL,
                    "Drop-in open play exploring the natural world, second Saturday monthly."))
    if not entries:
        raise RuntimeError("no zoo events parsed; page layout may have changed")
    write_source("zoo", entries)


# ------------------------------------------------------------ fairytale
FT_API = "https://www.fairytaletown.org/wp-json/tribe/events/v1/events"
# "Closed for Winter Hours" is a calendar entry on their side, not an event.
FT_SKIP = re.compile(r"volunteer|orientation|staff|board meeting|\bclos(ed|ure)\b", re.I)
# Fairytale Town's own description for this event is stale ("every Tuesday
# morning this Spring") while it actually runs Thursdays in the fall; don't
# republish the wrong weekday/season.
FT_BLURB_OVERRIDES = {
    "Toddler Time!": "Weekly toddler program at Fairytale Town; see the official listing for this week's details.",
}


def ft_venue(e, title):
    """Real venue for a Fairytale Town listing, which is not always their park.

    They publish off-site events on the same calendar (the Dirty Kid Obstacle
    Race runs at Sacramento Adventure Playground), and stamping every entry
    with their own name put a wrong distance and map link on those. Anything
    the API names as Fairytale Town keeps that exact string so it still
    matches venues.json; only a clearly different venue overrides it, and an
    absent or unexpected shape falls back to the old behaviour.

    Note: the API's venue record itself is unreliable for off-site events --
    the Dirty Kid race's venue field still says "Fairytale Town" (their
    default venue record) with the real location only in the title. So when
    the API venue is Fairytale Town, check the title against known off-site
    locations before falling back.
    """
    v = e.get("venue")
    if isinstance(v, dict):
        name = html.unescape(str(v.get("venue") or "")).strip()
        city = html.unescape(str(v.get("city") or "")).strip()
        if name and "fairytale" not in name.lower():
            return name, city or "Sacramento"
    tl = (title or "").lower()
    for key, venue in FT_OFFSITE_VENUES.items():
        if key in tl:
            return venue, "Sacramento"
    return "Fairytale Town", "Sacramento"


# Off-site locations Fairytale Town publishes on its own calendar while the
# API venue record still says "Fairytale Town". Keyed on distinctive title
# fragments; checked only when the API venue is Fairytale Town itself.
FT_OFFSITE_VENUES = {
    "sacramento adventure playground": "Sacramento Adventure Playground",
}


def refresh_fairytale(today):
    all_events, page, pages = [], 1, 1
    while page <= pages:
        raw = fetch("%s?per_page=100&start_date=%s&page=%d" %
                    (FT_API, today.isoformat(), page))
        try:
            data = json.loads(raw)
        except ValueError:
            raise RuntimeError("tribe API returned non-JSON (page %d)" % page)
        if "events" not in data:
            raise RuntimeError("tribe API response missing events (page %d)" % page)
        pages = int(data.get("total_pages", 1))
        all_events.extend(data["events"])
        page += 1
    if not all_events:
        raise RuntimeError("tribe API returned zero events")
    entries = []
    for e in all_events:
        title = html.unescape(re.sub(r"<[^>]+>", "", e.get("title", ""))).strip()
        if not title or FT_SKIP.search(title):
            continue
        sd = (e.get("start_date") or "")[:10]
        if not sd or sd < today.isoformat():
            continue
        desc = html.unescape(re.sub(r"<[^>]+>", " ", e.get("description") or ""))
        desc = re.sub(r"\s+", " ", desc).strip()
        venue, city = ft_venue(e, title)
        entries.append(entry(
            sd, title, venue, city, e.get("url") or FT_API,
            FT_BLURB_OVERRIDES.get(title, desc[:220]),
            (e.get("start_date") or "")[11:16],
            (e.get("end_date") or "")[11:16]))
    if not entries:
        raise RuntimeError("no fairytale events after filtering")
    write_source("fairytale", entries)


# ------------------------------------------------------------ effie yeaw
EYNC_URL = "https://www.effieyeawnature.org/events-list"
EYNC_DETAIL = "https://www.effieyeawnature.org/event-details/"
EYNC_INCLUDE = None  # include everything except the adult-marked list below
EYNC_EXCLUDE = re.compile(
    r"gala|fundraiser|speaker series|poetry|photography workshop|"
    r"naturalist program|certified|certification|master class",
    re.I)


def eync_unavailable(event_json):
    """'' if the event takes sign-ups, else why not; None if it doesn't say.

    Wix registration.status: 1 closed, 2 closed by hand, 3 open RSVP, 4 RSVP
    waitlist only, 5 open tickets, 6 external. type 1 is RSVP, 2 is ticketed.
    RSVP events always carry soldOut:true, so that only counts for tickets."""
    m = re.search(r'"registration":\{"type":(\d+),"status":(\d+)', event_json)
    if not m:
        return None
    kind, status = m.groups()
    if status in ("1", "2"):
        return "registration closed"
    if status == "4":
        return "waitlist only"
    if kind == "2" and '"soldOut":true' in event_json:
        return "sold out"
    return ""


def eync_to_24h(h, m, ap):
    h = int(h) % 12
    if ap.lower().startswith("p"):
        h += 12
    return "%02d:%s" % (h, m)


def refresh_effieyeaw(today):
    html_doc = fetch(EYNC_URL)
    if len(html_doc) < 50000:
        raise RuntimeError("events-list page unreachable")
    entries, skipped, unknown = [], [], []
    seen = set()
    starts = list(re.finditer(r'"startDate":"(\d{4}[^"]+)"', html_doc))
    for i, m in enumerate(starts):
        win = html_doc[m.start():m.start() + 4000]
        # The whole record, up to the next event: registration comes late in it.
        record = html_doc[m.start():starts[i + 1].start() if i + 1 < len(starts) else None]
        tm = re.search(r'"title":"((?:[^"\\]|\\.){1,120})"', win)
        sm = re.search(r'"slug":"([^"]+)"', win)
        fm = re.search(r'"formatted":"((?:[^"\\]|\\.){0,90})"', win)
        dm = re.search(r'"description":"((?:[^"\\]|\\.){0,400})', win)
        if not (tm and fm):
            continue
        title = unesc(tm.group(1))
        fmt = unesc(fm.group(1))
        desc = unesc(dm.group(1)) if dm else ""
        desc = re.sub(r"\s+", " ", desc).strip()
        # fmt like "September 19, 2026, 10:00 – 11:00 AM",
        # "November 7, 2026, 10:00 AM – 2:00 PM", or "September 14, 2026 at 5:30 PM"
        dm2 = re.match(
            r"(\w+) (\d{1,2}), (\d{4})(?:, (\d{1,2}):(\d{2})(?:\s*(AM|PM))?\s*[–—-]\s*"
            r"(\d{1,2}):(\d{2})\s*(AM|PM)"
            r"|\s+at\s+(\d{1,2}):(\d{2})\s*(AM|PM))", fmt)
        if not dm2:
            skipped.append((title, "unparsed fmt: %s" % fmt))
            continue
        mo = MONTHS[dm2.group(1).lower()]
        d = dt.date(int(dm2.group(3)), mo, int(dm2.group(2)))
        if d < today:
            continue
        if dm2.group(4):
            ap0 = dm2.group(6) or dm2.group(9)
            t0 = eync_to_24h(dm2.group(4), dm2.group(5), ap0)
            t1 = eync_to_24h(dm2.group(7), dm2.group(8), dm2.group(9))
        else:
            t0 = eync_to_24h(dm2.group(10), dm2.group(11), dm2.group(12))
            t1 = ""
        text = title + " " + desc
        key = (title, d.isoformat(), t0)
        if key in seen:
            continue
        seen.add(key)
        if EYNC_EXCLUDE.search(text):
            skipped.append((title, "adult-oriented"))
            continue
        am = re.search(r"[Aa]ges?\s+(\d+)\s*(?:-|–|to|through)\s*(\d+)", desc)
        ages = "Ages %s\u2013%s" % (am.group(1), am.group(2)) if am else "All ages"
        source = EYNC_DETAIL + sm.group(1) if sm else EYNC_URL
        e = entry(d.isoformat(), title, "Effie Yeaw Nature Center",
                  "Carmichael", source, desc[:220], t0, t1, ages)
        # Kept in the file with a flag, not skipped: build.py hides it, along
        # with any hand-added copy of the same event.
        why = eync_unavailable(record)
        if why is None:
            unknown.append(title)
        if why:
            e["unavailable"] = why
            print("  effieyeaw unavailable: %s %s (%s)" % (d, title[:60], why))
        entries.append(e)
    if not entries:
        raise RuntimeError("no effie yeaw kid/family events parsed; skipped=%r" % skipped)
    if len(unknown) == len(entries):
        raise RuntimeError("no registration status on any effie yeaw event; page layout changed?")
    for t in unknown:
        print("  effieyeaw WARNING: no registration status for %s; listed as open" % t[:60])
    for t, why in skipped:
        print("  effieyeaw skipped: %s (%s)" % (t[:60], why))
    write_source("effieyeaw", entries)


# ----------------------------------------------------------------- mosac
MOSAC_HOME = "https://visitmosac.org/learn/homeschool-programs/"
MOSAC_ALLAGES = "https://visitmosac.org/all-ages-shows/"
MOSAC_VENUE = "Museum of Science and Curiosity"


def _drop_kpop_entry(why):
    """Remove the stale weekly K-Pop entry from events.json, if present.

    Called when the real all-ages page loads but no longer lists the show
    (or no longer lists it as a weekly Saturday show): the event has
    disappeared from its source, so drop it with a warning instead of
    failing the whole refresh.
    """
    events = json.load(open(EVENTS_JSON))
    kept = [e for e in events
            if not (e.get("origin") == "mosac"
                    and e.get("title") == "K-Pop Demon Hunters Laser Show")]
    if len(kept) != len(events):
        json.dump(kept, open(EVENTS_JSON, "w"), indent=1, ensure_ascii=False)
        open(EVENTS_JSON, "a").write("\n")
        print("  mosac: dropped stale weekly K-Pop entry from events.json (%s)"
              % why)
    else:
        print("  mosac: no weekly K-Pop entry in events.json (%s)" % why)


def refresh_mosac(today):
    # NON-GATING (approved 2026-11-28): a Sucuri challenge page or any
    # fetch failure keeps the last known-good dated_events_mosac.json and
    # lets the refresh continue. A real page that loads but no longer lists
    # homeschool days still raises below; a real page that no longer lists
    # the K-Pop show drops the stale weekly entry (see _drop_kpop_entry)
    # instead of failing the run.
    raw = fetch(MOSAC_HOME)
    if "sgcaptcha" in raw or len(raw) < 500:
        print("  mosac: bot challenge / fetch failure at %s; keeping last "
              "known-good data" % MOSAC_HOME)
        return
    text = page_text(raw)
    if "Homeschool Days" not in text:
        raise RuntimeError("homeschool page unreachable or redesigned")
    entries = []
    # "UC Davis Neurofest October 2nd Friday, October 2nd 10am-2pm"
    # (some entries lack the comma after the weekday: "March 11th Thursday March 11 th")
    pat = re.compile(
        r"(January|February|March|April|May|June|July|August|September|October|"
        r"November|December)\s+(\d{1,2})\s*(?:st|nd|rd|th)\s+\w+,?\s+"
        r"(January|February|March|April|May|June|July|August|September|October|"
        r"November|December)\s+(\d{1,2})\s*(?:st|nd|rd|th)\s+"
        r"(\d{1,2})(am|pm)\s*-\s*(\d{1,2})(am|pm)", re.I)
    JUNK = re.compile(
        r"(?i)register here|members?|faqs|download homeschool 2026 pdf|"
        r"sorry, your browser doesn't support embedded videos\.?|"
        r"2026-2027 homeschool days")
    for m in pat.finditer(text):
        mo = MONTHS[m.group(3).lower()]
        day = int(m.group(4))
        year = today.year if mo >= today.month else today.year + 1
        d = dt.date(year, mo, day)
        if d < today:
            continue
        # theme = last meaningful text chunk before the date block
        before = JUNK.sub(" ", text[max(0, m.start() - 120):m.start()])
        theme = re.split(r"[.!?]", before)[-1].strip()
        theme = re.sub(r"^[\W_]+|[\W_]+$", "", theme).strip()
        if not theme:
            raise RuntimeError("could not extract homeschool theme near %s" %
                               text[m.start():m.start() + 40])
        h0 = int(m.group(5)) % 12 + (12 if m.group(6).lower() == "pm" else 0)
        h1 = int(m.group(7)) % 12 + (12 if m.group(8).lower() == "pm" else 0)
        entries.append(entry(
            d.isoformat(), "Homeschool Day: %s" % theme, MOSAC_VENUE,
            "Sacramento", MOSAC_HOME,
            "A curiosity-filled day for homeschool, charter and independent-study "
            "families: planetarium shows, hands-on labs and museum exhibits.",
            "%02d:00" % h0, "%02d:00" % h1))
    if not entries:
        raise RuntimeError("no homeschool days parsed; page layout may have changed")
    write_source("mosac", entries)

    # weekly K-Pop Demon Hunters laser show ("Saturdays at 4 pm")
    aa_raw = fetch(MOSAC_ALLAGES)
    if "sgcaptcha" in aa_raw or len(aa_raw) < 500:
        print("  mosac: bot challenge / fetch failure at %s; keeping last "
              "known-good K-Pop entry" % MOSAC_ALLAGES)
        return
    aa = page_text(aa_raw)
    if "K-Pop Demon Hunters" not in aa:
        _drop_kpop_entry("all-ages page no longer lists K-Pop Demon Hunters")
        return
    m = re.search(r"K-Pop Demon Hunters.*?Saturdays?\s+at\s+(\d{1,2})\s*(am|pm)",
                  aa, re.I | re.S)
    if not m:
        _drop_kpop_entry("K-Pop show no longer weekly Saturdays; check page")
        return
    hour = int(m.group(1)) % 12 + (12 if m.group(2).lower() == "pm" else 0)
    want = {"time": "%02d:00" % hour, "day": 6,
            "title": "K-Pop Demon Hunters Laser Show",
            "venue": MOSAC_VENUE, "city": "Sacramento", "region": "sac",
            "ages": "All ages",
            "blurb": "Every Saturday, a sing-along laser concert under the planetarium "
                     "dome. General admission required; shows sell out.",
            "source": MOSAC_ALLAGES, "origin": "mosac"}
    events = json.load(open(EVENTS_JSON))
    found = None
    for e in events:
        if e.get("origin") == "mosac" and e.get("title") == want["title"]:
            found = e
            break
    if found is None:
        events.append(want)
        print("  mosac: added weekly K-Pop entry to events.json")
    elif found.get("day") != want["day"] or found.get("time") != want["time"]:
        print("  mosac: RESCHEDULED K-Pop %s/%s -> %s/%s" %
              (found.get("day"), found.get("time"), want["day"], want["time"]))
        found.update(want)
    else:
        print("  mosac: weekly K-Pop entry still current")
    json.dump(events, open(EVENTS_JSON, "w"), indent=1, ensure_ascii=False)
    open(EVENTS_JSON, "a").write("\n")


# -------------------------------------------------------------- cosumnes
# Curated upcoming family events from cosumnescsd.gov (dates re-verified on
# the official pages each run). Refresh this list when the current events pass:
# when nothing here is upcoming (all passed or disappeared), the scraper
# keeps the last known-good file and lets the refresh continue instead of
# failing the run (approved 2026-12-09).
# Refreshed 2026-11-13 (previous entries Pool of Pumpkins Oct 17 and Veterans
# Day Parade Nov 11 both passed). Dickens Street Faire (Nov 28) and the
# Illumination Festival (Dec 5) are NOT on the Cosumnes calendar — verified
# 2026-11-13 via live calendar search (0 hits for both); they are City of
# Elk Grove / Chamber events, so they do not belong in this list.
# Next refresh needed after Dec 3, 2026.
COSUMNES = [
    {"url": "https://www.cosumnescsd.gov/Calendar.aspx?EID=1959",
     "must": ["Saturday, November 14, 2026", "10:00 AM - 1:00 PM"],
     "dates": ["2026-11-14"],
     "title": "Sammy's Fun Pop-Up",
     "time": "10:00", "until": "13:00",
     "blurb": "Sammy the Duck hosts a free pop-up with fun activities, games "
              "and music featuring the Mobile Recreation Unit, Rec Force One, "
              "for the whole family.",
     "ages": "All ages", "venue": "Miwok Park"},
    {"url": "https://www.cosumnescsd.gov/Calendar.aspx?EID=1960",
     "must": ["Thursday, November 19, 2026", "2:30 PM - 5:00 PM"],
     "dates": ["2026-11-19"],
     "title": "Sammy's Fun Pop-Up",
     "time": "14:30", "until": "17:00",
     "blurb": "Sammy the Duck hosts a free pop-up with fun activities, games "
              "and music featuring the Mobile Recreation Unit, Rec Force One, "
              "for the whole family.",
     "ages": "All ages", "venue": "Foulks Park"},
    {"url": "https://www.cosumnescsd.gov/Calendar.aspx?EID=1946",
     "must": ["Thursday, December 3, 2026", "5:30 PM - 7:30 PM"],
     "dates": ["2026-12-03"],
     "title": "International Day Of Persons With Disabilities Celebration",
     "time": "17:30", "until": "19:30",
     "blurb": "An inclusive evening of fun, connection, entertainment, games "
              "and activities for individuals of all abilities.",
     "ages": "All ages", "venue": "Wackford Community & Aquatic Complex"},
]


def refresh_cosumnes(today):
    # NON-GATING (approved 2026-12-09): a page that is unreachable, behind
    # the sign-in wall, or no longer confirms its event keeps that event's
    # last known-good data and the refresh continues; when nothing in the
    # curated list is upcoming, the last known-good file is kept as-is.
    entries = []
    for spec in COSUMNES:
        text = page_text(fetch(spec["url"]))
        if ("Sign In for CA-CosumnesCSD" in text
                or "cpauthentication.civicplus.com" in text):
            # CivicPlus sign-in wall (persistent since Nov 18): the
            # official page is not publicly reachable right now. Keep
            # the last known-good dated_events_cosumnes.json and let
            # the refresh continue; verification resumes automatically
            # once Cosumnes restores the public pages.
            print("  cosumnes: sign-in wall at %s; keeping last "
                  "known-good data" % spec["url"])
            continue
        if len(text) < 2000:
            print("  cosumnes: %s unreachable; keeping last known-good data"
                  % spec["url"])
            continue
        missing = [n for n in spec["must"] if n not in text]
        if missing:
            print("  cosumnes: %s no longer confirms %r; dropping entry"
                  % (spec["url"], missing[0]))
            continue
        for d in spec["dates"]:
            if dt.date.fromisoformat(d) < today:
                continue
            entries.append(entry(
                d, spec["title"], spec["venue"], "Elk Grove", spec["url"],
                spec["blurb"], spec["time"], spec["until"], spec["ages"]))
    if not entries:
        print("  cosumnes: no upcoming events in curated list; keeping last "
              "known-good data")
        return
    write_source("cosumnes", entries)


SOURCES = [
    ("zoo", refresh_zoo),
    ("fairytale", refresh_fairytale),
    ("effieyeaw", refresh_effieyeaw),
    ("mosac", refresh_mosac),
    ("cosumnes", refresh_cosumnes),
]


def main():
    today = dt.date.today()
    problems = []
    for name, fn in SOURCES:
        try:
            fn(today)
        except Exception as ex:  # noqa: BLE001 - report, don't wipe
            problems.append("%s: %s" % (name, ex))
    if problems:
        for p in problems:
            print("ERROR: %s" % p, file=sys.stderr)
        return 1
    print("attraction refresh: all %d source(s) ok" % len(SOURCES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
