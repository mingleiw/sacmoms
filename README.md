# SacMoms

Where to take the kids in Sacramento County.

One page per city. Pick a city, get the places near it sorted by distance, with
the parking and weather notes that decide whether it's worth the drive.

```
/                    what's on this week, kinds of places, every city
/sacramento/         today's events and the places near Sacramento, closest first
/elk-grove/          the same, near Elk Grove
/folsom/  /rancho-cordova/  /citrus-heights/
```

How it looks and why is at the end of `DESIGN.md`.

`FOCUS_REGION` at the top of `build.py` is what limits this to five pages. It is
set to `'sac'`, so only Sacramento-region towns are generated, even though `data/`
still carries Bay Area towns and places from the site's earlier scope. Widening it
is a one-line change — but read *Which cities get a page* below first, because the
guards that are supposed to make extra pages safe do not currently bite.

## Files

```
build.py             generates every page — run this after editing data
data/places.json     places to go
data/events.json     recurring weekly events
data/towns.json      towns with coordinates
templates/           shared fragments (icon sprite, "Before you go")
assets/style.css     styles, shared by every page
assets/app.js        the one client script; blog and contact pages do without it
assets/photos/       <place, venue or event group>.webp, about 640px wide
assets/fonts/        National Park, the lettering (SIL Open Font License)
index.html           GENERATED — do not edit
<city-slug>/         GENERATED — do not edit
places/  classes/  blog/  contact/   GENERATED — do not edit
sitemap.xml          GENERATED
```

**Anything marked GENERATED is overwritten by `build.py`.** Edit the JSON, then
rebuild. Generated city directories carry a `.generated` marker file so the build
can clean up ones that no longer qualify.

## Building

```sh
python3 build.py
```

No dependencies — standard library only. The output is committed, so GitHub Pages
still serves plain static files and nothing runs on deploy.

Why a build step, when "no build step" used to be the point: a city page needs its
places sorted by distance *from that city*. Doing that here rather than in the
browser means each page ships genuinely different, crawlable content, and the
whole list still renders with JavaScript off.

## Deploying

**Settings → Pages → Deploy from a branch → `main` → `/ (root)`**

Once enabled, live at <https://mingleiw.github.io/sacmoms/>

Push to `main` and Pages redeploys. Run `build.py` and commit its output first, or
the live site won't reflect your data edits.

If the repo is ever renamed, or a custom domain is pointed at it, change
`BASE_URL` at the top of `build.py` and rebuild. It drives every canonical URL and
the sitemap, and a wrong value quietly tells search engines the pages live
somewhere they don't.

## Which cities get a page

Two thresholds in `build.py`:

| Constant | Value | What it controls |
| --- | --- | --- |
| `MIN_PLACES` | 4 | A city needs this many places within `MAX_MILES` to get a page at all |
| `MAX_MILES` | 25 | The radius that qualification is measured over |
| `LIST_MILES` | 30 | Nothing farther than this is listed on a city page |
| `MIN_NEARBY` | 6 | Places outside the city listed on every page, closest first |
| `CITY_TOTAL` / `VARIANT_TOTAL` | 12 / 8 | Cities with few places of their own get more nearby ones, up to this total |

All 5 Sacramento-region towns qualify; none are skipped.

Each city page, and its indoor, outdoor and free pages, lists its own places first
("In Elk Grove") and then a short nearby selection. The full list is only on
`/places/`. Intros and descriptions are generated from the same data, so they
cannot go stale. `/sacramento/free/` is the exception: `UNCHANGED_PAGES` keeps its
original list and copy.

This exists because pages that carry the same content in a different order are the
doorway-page pattern search engines demote. Events are still matched on `region`,
so all five pages share an event set and differ in distance and order. **Before
adding cities**, match events by distance too, and add places outside the
Sacramento core.

## Adding a place

Add an object to `data/places.json` and rebuild. It appears automatically on
its own city's page, and on others it is among the closest to.

```jsonc
{
  "name": "Fairytale Town",
  "where": "William Land Park, Sacramento",   // shown under the name; the part
                                // after the last comma is the place's city
  "city": "Sacramento",         // OPTIONAL. Only when "where" doesn't end in the
                                // city ("Old Sacramento", "East Sacramento")
  "desc": "Storybook sets built at child scale…",
  "note": "Shares the park with the zoo…",     // the "Before you go" line
  "cta": "Map, hours &amp; tickets",
  "mapq": "Fairytale+Town+Sacramento+CA",      // Google Maps search query
  "icon": "i-play",                            // see templates/sprite.svg
  "cat": "play",                               // colour coding
  "age": "0-2 3-5 6-9",                        // space separated
  "region": "sac",
  "env": "outdoor",                            // "indoor", "outdoor", or both
  "lat": 38.535, "lon": -121.503,              // required: drives everything
  "ages": "Under 10", "envlabel": "Outdoors"   // human labels for the tags
}
```

`age` and `env` must match the filter's values exactly (`0-2` `3-5` `6-9` `10+`,
and `indoor` `outdoor`) or the place can never be filtered to. `cat` and `cta`
are not shown anywhere today.

**Coordinates are the important field.** They decide which city pages the place
appears on, in what order, and what distance is printed. The current ones are
hand-entered approximations — good enough to rank 5 miles against 40, not
surveyed.

## Adding a weekly event

Add to `data/events.json`. Events show on city pages whose region matches.

```jsonc
{
  "day": 6,                     // 0=Sun … 6=Sat
  "time": "08:00",              // OPTIONAL. 24h. Omit if the hour is genuinely
                                // unknown — never guess it; see below
  "timeLabel": "Mornings",      // OPTIONAL. Shown instead of a clock when `time`
                                // is absent but the period IS sourced
  "until": "12:00",             // optional
  "title": "Elk Grove Certified Farmers' Market",
  "venue": "Laguna Gateway Center", "city": "Elk Grove",
  "region": "sac", "ages": "All ages",
  "blurb": "Year-round Saturday market…",
  "price": "Free",              // OPTIONAL. Only what the source says. "Free"
                                // shows on the tile, a price in its details
  "source": "https://…"         // REQUIRED
}
```

**`source` is not optional.** Every listing links to it ("Official listing" in
the details), so a parent can verify it. No source, no listing.

**`time` is optional, and that is deliberate.** A confirmed day at a confirmed
venue is worth listing even when the hour isn't known; a guessed clock time is
not, because a family drives to it. Omit `time` and the row renders "Time not
confirmed", sorts after the timed events, and shows its source link so the hour
can be checked. Do not fill it in with a plausible-looking value.

If the source says something real but vague — "each Saturday morning" — put that
in `timeLabel` and leave `time` out. It carries what is known and no more.

### What does not fit this model

**Sacramento Public Library storytimes** are the dated exception to the rule
above — they are covered in the next section, not here. Do not encode them as
weekly recurrences: they are scheduled per date and rotate between branches,
so a "Saturdays at Franklin" rule would be wrong most weeks.

**Registered classes** (Cosumnes CSD Toddler Time, Buddy Bunch). You enrol in
those; they are not drop-in, so they do not belong on a "what's on today" page.

**The Elk Grove library** has a grand opening on **10 October 2026** at its new
address, 9260 Elk Grove Blvd. Nothing is listed there until it is open and a
schedule is published.

### Why recurring events, not a dated calendar

A static site has no editor to retire stale entries. A one-off date is wrong
forever once it passes. A weekday rule — *"Saturdays at 8"* — stays true for
months, and the browser works out which dates it lands on. It's the version of an
events calendar that a static site can keep honest.

### The dated exception: library storytimes, refreshed daily

**Sacramento Public Library storytimes** rotate between branches on a per-date
schedule, so they cannot be encoded as weekday rules. Instead they are scraped
as dated instances:

- `scripts/refresh_storytimes.py` fetches the library's public event listing
  and writes real instances — each with its own per-event source URL — to
  `data/dated_events_sac.json`. Cancelled and rescheduled instances are dropped.
  Stdlib only; reads the public listing, nothing else.

**Mill Valley Public Library storytimes** are published as dated instances
through the library's public LibCal calendar:

- `scripts/refresh_marin_storytimes.py` queries that JSON feed day-by-day and
  writes the storytime instances to `data/dated_events_marin.json`. Each source
  owns its own file so a broken scraper can never wipe another source's data.
- **Nothing it writes is rendered today.** `FOCUS_REGION = 'sac'` filters towns
  to the Sacramento region, and events match on `region`, so the Marin files are
  kept warm for a future scope widening and nothing more.

- `build.py` writes the coming days of dated and weekly events into each town page
  of the matching region, as HTML. `assets/app.js` only shows, hides and sorts
  what is there.
- Closures, cancellations and full sessions that venues publish as calendar
  entries are dropped by `drop_unavailable()` in `build.py`, for every source.
- A daily cron (`scripts/daily_refresh.sh`) runs the scrapers, rebuilds, commits
  and pushes. Each script exits non-zero without touching its file when its
  source yields zero storytimes, so a bad scrape reports instead of publishing an
  empty calendar.
- **The Sacramento scrapers gate that run; the Marin ones deliberately do not.**
  The script is `set -e`, so before this was split, a Mill Valley outage aborted
  the refresh and left Sacramento un-rebuilt and un-pushed over data that is not
  even rendered. The Marin calls now carry `|| echo warning`. If `FOCUS_REGION`
  ever widens to include Marin, move them back above the line in that script so
  their failures gate the push again.

If the scrape ever fails or the listing markup changes, the site falls back to
the weekly events — it never invents storytimes to fill the gap. Do not add
library storytimes to `data/events.json` as weekly recurrences.

## Event distances

Events carry a venue name and a city but no coordinates, so a parent in Elk
Grove used to see a storytime in North Highlands with nothing to say it was a
long drive — while every place card beside it showed a distance badge.

`scripts/geocode_venues.py` resolves each distinct (venue, city) once and writes
`data/venues.json`; `build.py` joins that onto events and bakes the distance from
the town into each tile, the same way place distances are baked.

```sh
python3 scripts/geocode_venues.py            # fill in what is missing
python3 scripts/geocode_venues.py --dry-run  # list what it would look up
python3 scripts/geocode_venues.py --recheck  # re-resolve everything
```

It needs to reach `nominatim.openstreetmap.org`, which the daily-refresh VM can
and some sandboxes cannot. It runs from `daily_refresh.sh` and is **non-fatal**:
a geocoder outage must not block the push.

Guards, because a wrong coordinate sends a family across the county:

- **A match outside Sacramento County is rejected.** Searching "Elk Grove
  Library" returns Elk Grove Village, **Illinois** — this project has already
  been caught by that once. Anything outside roughly 38.0–39.1N, 121.9–120.8W
  is discarded rather than stored.
- **An unresolved venue is stored with `"lat": null`** and skipped by the build,
  so its events show no distance. Never a guessed one.
- Every entry records the query, what the geocoder matched and when, so a bad
  match is auditable. Hand-fix one and add `"locked": true` to keep it.
- A run that would resolve **fewer** venues than the existing file refuses to
  write, so an outage cannot quietly wipe every distance off the site.

**No `data/venues.json` means no distances** and the site behaves exactly as it
did before — the join is optional at every step.

This is also what finally makes the five city pages differ in substance: the
same storytime is 3 miles from Sacramento and 34 from Elk Grove, so each page
leads with different events instead of a byte-identical copy.

## Event details

A tile shows the time, title, venue, distance and ages. Tapping it opens a dialog
with the rest: the full date, the blurb, directions, the source link, "Add to
calendar" and "Share". `Esc`, the close button, the backdrop or Back shuts it.
Places work the same way.

Opening one puts `#event=<key>` in the URL, so a listing can be linked. The key is
the date plus title and venue (`town_days()` in `build.py`), so it survives a
rebuild. A key that has passed opens the next date of the same event if there is
one, and otherwise the page as usual. Older links to weekly events
(`#event=w6-...`) work too.

**Why a dialog and not a page per event.** Dated storytimes rotate daily, so
generated pages would be created and deleted every morning and anything indexed
would 404 within the week. Each would also carry a venue, a time and about two
lines of text, which is exactly the thin content `MIN_PLACES` and `LIST_MILES`
exist to keep off this domain. Search engines already receive every event in the
HTML and `Event` JSON-LD of the city and calendar pages, which is the crawlable
surface that does not rot. If durable event pages are ever wanted, the honest candidates are the seven
*recurring weekly* events, which have no expiry date — not the scraped instances.

With JavaScript off there is no dialog: the tile links to the source, and the
details (`.more`) show in the tile.

## Editorial rule

**No opening hours, admission prices or one-off dates anywhere on the page.**

They change constantly and a stale value sends a family on a wasted trip. Cards
carry only things that rarely change, plus a map link that's always current.

Map links are Google Maps *search* links, not specific URLs, so they can't 404 and
survive a venue redesigning its website.

## Ads

A comment marker on each city page, under the day's events, sits where an ad unit
would go. Search for `ad slot` in `build.py`.

If ads happen, the SEO notes above stop being theoretical: revenue tracks traffic,
traffic tracks whether these pages are worth indexing, and that is exactly what
`MIN_PLACES` and `LIST_MILES` protect.

### Structured data

Each city page carries schema.org `Event` markup (`events_jsonld` in `build.py`)
for the 7 days it shows, and each calendar page for the 14 days it
lists, so storytimes and markets are eligible for
event rich results. Two rules keep it from becoming a liability, because
structured data that disagrees with the visible page is worse than none:

- **It describes only what the page already lists.** Same event set, same window.
  It can never advertise more than a visitor would see. (A city page's HTML holds
  `SPARE_DAYS` more, for the day after a build. The markup leaves those out.)
- **Nothing is invented to satisfy the schema.** An event with no sourced hour
  gets a date-only `startDate` instead of a guessed time, and **no UTC offset is
  emitted at all** — Sacramento moves between PDT and PST, and a hardcoded offset
  would be silently wrong half the year. Local time with no offset is valid
  ISO 8601 and is read as local to the venue.

The markup is currently identical across all five city pages, for the same reason
the pages are: the event set is region-wide. Fixing that is the *Which cities get
a page* problem, not a structured-data problem.

## Implementation notes — don't remove these

- `[hidden] { display: none !important; }` is **load-bearing**. Some tiles are
  `display:grid`, which would otherwise override the `hidden` attribute and break
  filtering entirely.
- Distances from the town are baked into `data-mi` at build time. `app.js` only
  works out others once a visitor gives a zip or their location.
- `.wait` in `style.css` keeps what `app.js` fills in out of sight until it has
  run, because it decides which day to open on. Without it the page jumps after
  first paint. If the script never arrives, everything shows after three seconds.
- The day a page opens on comes from the visitor's clock, not the build's. The
  nightly build runs in the evening, so its first day is over by morning.
- Weather is an enhancement, never a dependency. A blocked request, bad status,
  unexpected shape or 4s timeout all leave it unknown, and the shortlist ranks on
  distance alone while claiming nothing about the sky.
- `localStorage` access is wrapped in `try/catch` — private browsing throws, and
  the site must still work.
- Event text is escaped by `build.py`, and `app.js` only ever sets `textContent`, so
  an apostrophe or `&` in a venue name can't break the markup.
- The header has no slack at 320px. Any change to its links, font size or padding
  must be re-measured there.

## Possible next steps

- [ ] Match events by distance from the town rather than by `region`. This gates any
      increase in city count; see *Which cities get a page*.
- [ ] More Sacramento-region places, especially outside the central cluster —
      9 places across 5 cities is what makes the pages duplicate each other
- [ ] Storytimes for the Elk Grove library after its **10 October 2026** grand
      opening at 9260 Elk Grove Blvd; nothing is listed there until a schedule
      is published
- [ ] The hour for the A Seat at the Table Books storytime, which is listed
      without one
- [ ] Per-city `<title>` tuning if search traffic ever becomes the goal
