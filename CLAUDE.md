# SacMoms

Static site. One page per city: pick a city, get places near it sorted by
distance. `README.md` has the full detail; this file is the things that bite.

Scope is Sacramento County — 5 city pages, set by `FOCUS_REGION = 'sac'` in
`build.py`. `data/` still carries Bay Area towns, places and Marin events from the
site's earlier scope; they are filtered out at build time, not deleted.

## Generated files — never edit by hand

`index.html`, every `<city-slug>/` directory, `places/`, `classes/`, `blog/`,
`contact/`, `sitemap.xml` and `robots.txt` are written by `build.py`. Editing them
directly works until the next build, then silently disappears.

Source of truth is `data/*.json` plus `templates/`.

```sh
python3 build.py     # stdlib only, no dependencies
```

**Run it after any data edit and commit its output**, or the live site won't
reflect the change. Generated city directories carry a `.generated` marker so the
build can remove ones that stop qualifying.

## Deploying

Push to `main`. Pages serves `/ (root)` from it.

`BASE_URL` at the top of `build.py` drives every canonical link and the sitemap.
If the repo is renamed or a domain is pointed at it, change that one line and
rebuild — a stale value produces no error, it just tells search engines the pages
live somewhere they don't.

## Rules that are not style preferences

**Events need a `source` URL.** Every listing links to it so a parent can verify
it. No source, no listing. This exists because
invented listings were shipped once already, and a fabricated storytime sends a
family on a real drive.

**Dated events come from the daily refresh, never from memory.** Sacramento
Public Library storytimes live in `data/dated_events_sac.json`, written by
`scripts/refresh_storytimes.py` (scrapes the library's public listing; stdlib
only). Mill Valley Public Library storytimes live in
`data/dated_events_marin.json`, written by
`scripts/refresh_marin_storytimes.py` (reads the library's public LibCal
JSON feed; stdlib only). One file per source, so a broken scraper can never
wipe another source's data. Do not hand-add dated instances — the scrapers
own those files. Do not encode library storytimes as weekly recurrences in
`data/events.json` either: they are published per date. Recurring
(non-library) weekly events from the Marin Mommies calendar were imported
once via `scripts/import_marin_mommies.py` (2026-09-16, 40 events); re-run
manually when they go stale. One-off dated events (Maker Faire, Goblin
Jamboree, museum free days) live in `data/dated_events_curated.json`,
hand-maintained, loaded by `build.py` alongside the scraper files.
`build.py` writes
each day's events into the page as HTML; `assets/app.js` only shows, hides and
sorts them.

**No opening hours, prices or one-off dates.** They change constantly and there
is no editor here to retire a stale value. Cards carry only slow-changing facts
plus a map link, which is always current. Map links are Google Maps *search*
links, never specific URLs, so they cannot 404.

**Event JSON-LD must match the page.** `events_jsonld` in `build.py` describes
exactly the events the page shows, over the same window (7 days on a city page,
14 on its calendar) — never more. A city page's HTML also holds `SPARE_DAYS` for
the day after a build; the markup leaves them out.
No guessed clock times (date-only `startDate` when the hour is not sourced) and
no UTC offset (Sacramento switches PDT/PST; a fixed offset is wrong half the
year). Structured data that disagrees with the visible page is an SEO liability,
not a win.

**Outbound links carry UTM tags; canonical URLs never do.** `utm()` in
`build.py` appends `utm_source=sacmoms&utm_medium=referral` to venue links —
place cards, ticket links and event `source` links — so a venue can see the
referral in its own analytics. That number, verifiable on their side, is what a
sponsorship conversation runs on. Tagging happens at render time only: JSON-LD,
`canonical` and `og:url` stay clean, because pointing search engines at a tagged
URL gets the tagged one indexed. Google Maps links are left alone. Event
payloads are tagged through `ev_tagged()`, which copies — the event dicts are
shared across city pages, so tagging in place appends the parameters again on
every later page.

**Event distances come from `data/venues.json`, never from memory.** Written by
`scripts/geocode_venues.py` (needs `nominatim.openstreetmap.org`; non-fatal in
the daily refresh). Matches outside Sacramento County are rejected — "Elk Grove
Library" geocodes to **Illinois** — and an unresolved venue is stored with
`"lat": null` so its events show no distance rather than a guessed one. Missing
file means no distances anywhere, which is a supported state. Do not hand-write
coordinates into it without setting `"locked": true` and checking them.

**Event details live in a dialog, not generated pages.** Dated storytimes
rotate daily, so a page per event would 404 within a week of being indexed and
would be thin content besides. The crawlable surface is the city and calendar
pages, whose HTML and `Event` JSON-LD hold every event. A tile shows time, venue,
distance and ages; the rest of it (`.more`) shows in the dialog. Without JS it
shows in the tile, so nothing is lost.

**Weather is an enhancement, never a dependency.** Any failure — blocked request,
bad status, unexpected shape, timeout — leaves it unknown, and the shortlist
ranks on distance alone while claiming nothing about the sky. Test that path
first; it is the one that runs when the network is hostile.

**Coordinates decide everything.** `lat`/`lon` on a place determine which city
pages it appears on, in what order, and what distance is printed. Current values
are hand-entered approximations: fine for 5 miles versus 40, not surveyed.

## Load-bearing details

- **Fields starting with `_` never reach a page.** `public()` strips them. The
  `_jev` field in `data/` is written by a tool outside this repo.
- **`.wait` hides what `app.js` arranges until it has run** (`style.css`), because
  the script picks the day to open on. Without it everything below jumps after
  first paint: that was a CLS of 0.71 on phones.
- **Today is the visitor's, not the build's.** The nightly build runs in the
  evening, so `app.js` drops past days and ended events before showing anything.
- `[hidden] { display: none !important; }` in `style.css` — some tiles are
  `display:grid`, which would otherwise override the `hidden` attribute and break
  filtering entirely.
- Distances from the town are baked into `data-mi` at build time, so the full list
  is in order with JavaScript off. `assets/app.js` only works out others once a
  visitor gives a zip or their location.
- `localStorage` access is wrapped in `try/catch` — private browsing throws.
- Event text is escaped by `build.py`; `app.js` only sets `textContent`. Venue names
  contain apostrophes.
- `scripts/daily_refresh.sh` is `set -e`, and the scrapers exit non-zero when
  their source yields nothing. Only the **Sacramento** scrapers may gate that
  run; the Marin ones are called with `|| echo warning` because they feed data
  `FOCUS_REGION` filters out, and an outage at a Mill Valley library used to
  abort the refresh and leave Sacramento un-rebuilt. Adding a scraper means
  deciding which side of that line it belongs on.
- Scraped titles are reproduced verbatim, including source-side typos. Four
  `Hora de Cuentos Bilingüe ? Bilingual Storytime` entries carry a literal ASCII
  `?` that is in the library's own listing — not a decoding bug (`ü` decodes
  fine). Do not "fix" it here; the page would then disagree with the source it
  links to.

## The page and the script must not drift

`build.py` aborts if a generated city page is missing any element id that
`assets/app.js` looks up with `getElementById`. Do not weaken this. Elements that
only other pages have are looked up with `querySelector`.

It exists because they drifted once, silently. A stale `build.py` was committed
over a newer one while `assets/` was left untouched, which dropped the
`<dialog>` markup but kept the script that opens it. The Details button still
rendered, `app.js` still looked up `#evDialog`, the null guard returned early,
and clicking an event on the live site did nothing at all. No error, no failed
build — it just quietly stopped working.

If the guard fires, the fix is to restore whichever half is stale, not to delete
the id from the check.

**Pointing the site at a domain is one line.** `BASE_URL` in `build.py`, then
rebuild; `CNAME` holds the domain for Pages. Never hand-edit generated HTML to
change URLs, and never overwrite `build.py` wholesale from an older copy —
that is exactly how the drift above happened.

## Things that end must leave by themselves

Nobody retires stale entries by hand, so the build does it. `check_output()`
aborts if any of this regresses, and the nightly job then pushes nothing.

- **Closures and full sessions are not events.** `drop_unavailable()` runs before
  any page, payload or JSON-LD. A scraper that knows a session is full writes
  `"unavailable": "<why>"` on it instead of skipping it, so the build can also
  drop a hand-added copy of the same event.
- **Weekly events** take `months` (a program that runs part of the year, set from
  the museum's page by `refresh_scm_events.py`) and `skip` (dates the venue says
  it is closed). `weekly_runs()` in `build.py` is the only copy of the rule.
- **Classes** need a session ending in a full date (`Jan 5 – Jan 26, 2027`) or
  `Ongoing enrollment`. Ended ones drop off the page and its count.
- **Homepage picks** live in `data/carousel.json` and carry no dates. They name
  a curated event by `group` and `title`, and expire with it. The week's own
  events come before them.
- **Places**: `status: "closed"` with `reopens` for a seasonal closure, `notice`
  with `until` for a dated one. Only change `last_checked` after actually
  checking the official site.

## Why there are thresholds in build.py

`MIN_PLACES` (4) and `MAX_MILES` (25) decide whether a city gets a page at all.
A page lists every place in its own city, then the closest few elsewhere
(`pick_places()`: `MIN_NEARBY`, topped up to `CITY_TOTAL` or `VARIANT_TOTAL`,
never past `LIST_MILES`). `/places/` is the only full list. A place's city is the
last part of `where`; set `city` when `where` is a neighbourhood.
`UNCHANGED_PAGES` holds back `/sacramento/free/`, which keeps its original list
and copy on purpose.

These are not tuning knobs. They exist because pages that carry the same content
in a different order are the doorway-page pattern search engines demote — and the
stated long-term plan is ads, so indexability is load-bearing.

Events still match on `region`, so all five pages carry the same events with
different distances (the calendar list puts the city's own first). Folsom and
Citrus Heights have few places of their own and share most of their nearby ones.

So: **do not add city pages until the pages differ in substance.** The fixes are
per-town event matching (by distance, not region) and more dispersed places. A
lower threshold is not a fix. Detail in `README.md` under *Which cities get a
page*.

## Verify before pushing

`python3 -m unittest discover tests` covers the expiry rules above with made-up
dates. There is no CI. What else has caught real bugs:

- Horizontal overflow at 320px — the header has broken twice this way. Tablet
  widths (600–899px) have their own layout, so look there too.
- A city page other than the first one (orders and descriptions must differ).
- The raw HTML with JS off: distances must ascend.
- Every root link resolving to a real generated file.
