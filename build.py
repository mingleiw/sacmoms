#!/usr/bin/env python3
"""
Generate the site: one page per city, plus the pages around them.

    python3 build.py

Reads data/*.json and templates/*, writes index.html and <city-slug>/index.html.
Everything it writes is committed, so GitHub Pages still serves plain static
files with no build running anywhere.

Why a build step at all: a city page needs its places sorted by distance from
that city. Doing it here rather than in the browser means each page ships
genuinely different, crawlable content and still works with JavaScript off.
"""

import collections, json, math, os, re, shutil, html, datetime, hashlib
from urllib.parse import quote_plus

ROOT = os.path.dirname(os.path.abspath(__file__))
SITE_NAME = 'SacMoms'

# Sacramento branch: build only Sacramento-region city pages.
# main builds every region; this branch focuses on Sacramento first.
FOCUS_REGION = 'sac'
FOCUS_LABEL = 'Sacramento County'


def _asset_v(rel):
    with open(os.path.join(ROOT, rel), 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]

# Cache-buster for CSS/JS: the hash changes only when the file's contents do,
# so daily data-only rebuilds keep using the cached assets while a code change
# always fetches fresh. Without this, browsers sit on the old app.js after a
# deploy and the page and its script disagree.
APP_JS_V = _asset_v('assets/app.js')
STYLE_V = _asset_v('assets/style.css')

# Change this if the repo is renamed or a custom domain is pointed at the site:
# it drives every canonical URL and the sitemap, and a wrong value silently tells
# search engines the pages live somewhere they don't.
BASE_URL = 'https://sacmoms.com/'

# A city needs at least this many places within MAX_MILES to get its own page.
# Below that the page would be mostly other cities' content — thin, duplicated,
# and worth less than no page at all.
MIN_PLACES = 4
MAX_MILES = 25

# A city page lists only places within this radius. Without a cap every page
# carries all 30 places in a different order, which is 38 near-duplicate pages
# padded with destinations nobody would drive to from there.
LIST_MILES = 30

# A page lists all of its own city's places, then the closest ones elsewhere:
# at least MIN_NEARBY, more when the city has few places of its own.
MIN_NEARBY = 6
CITY_TOTAL = 12
VARIANT_TOTAL = 8

# How many days a city page and a calendar page write out as HTML and describe
# in their JSON-LD.
CITY_DAYS = 7
CAL_DAYS = 14

# A city page carries two more days than it shows, so the week is still full the
# day after a build that ran before midnight, or that was missed.
SPARE_DAYS = 2

# How far ahead a calendar's date grid can go.
CAL_REACH = 182

# (city slug, page slug) pairs whose title, copy and list stay as they are.
UNCHANGED_PAGES = {('sacramento', 'free')}


def load(name):
    with open(os.path.join(ROOT, 'data', name), encoding='utf-8') as f:
        return json.load(f)


def read(path):
    with open(os.path.join(ROOT, path), encoding='utf-8') as f:
        return f.read()


def public(events):
    """Events without '_' keys: bookkeeping some tools leave in data/ (such as
    '_jev') that must never reach a page."""
    return [{k: v for k, v in e.items() if not k.startswith('_')} for e in events]


def slugify(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def miles(a, b, c, d):
    R, r = 3958.8, math.pi / 180
    dla, dlo = (c - a) * r, (d - b) * r
    s = math.sin(dla / 2) ** 2 + math.cos(a * r) * math.cos(c * r) * math.sin(dlo / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(s), math.sqrt(1 - s))


def show_miles(d):
    return ('%.1f' % max(d, .1)) if d < 10 else str(int(round(d)))


def today_iso():
    return str(datetime.date.today())


def fmt_checked(iso):
    # 2026-09-17 -> Sep 17, 2026
    try:
        y, m, d = iso.split('-')
        months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
                  'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        return '%s %d, %s' % (months[int(m) - 1], int(d), y)
    except Exception:
        return iso


# ---------------------------------------------------------------- availability
# A venue's own calendar also lists its closures and its full sessions. Neither
# is something to do, so main() drops them before any page, payload or JSON-LD
# is built. Titles are matched broadly; blurbs only on phrases that can't be
# about something else ("the lot is full of leaves").
UNAVAILABLE_TITLE = re.compile(
    r'\b(closed(?! caption)|closure|cancell?ed|postponed|sold[ -]?out|'
    r'fully booked|wait-?list(ed)?|registration (is )?full|no (storytime|class|program)s?)\b', re.I)


UNAVAILABLE_BLURB = re.compile(
    r'\b(is|are|has been|now) (now )?(cancell?ed|postponed|sold[ -]?out|fully booked)\b|'
    r'\bregistration (is )?(now )?closed\b|\bwill be closed (on|for)\b', re.I)


def unavailable(e):
    """Why an event can't be attended, or '' if it can.

    Scrapers that know a session is full set e['unavailable'] themselves."""
    if e.get('unavailable'):
        return e['unavailable']
    m = (UNAVAILABLE_TITLE.search(e.get('title') or '')
         or UNAVAILABLE_BLURB.search(e.get('blurb') or ''))
    return m.group(0).lower() if m else ''


def drop_unavailable(events):
    """Remove closures, cancellations and full sessions.

    A full session also takes out any hand-added copy of itself: same date and
    either the same listing URL or the same title and venue."""
    def keys(e):
        d = e.get('date')
        return {(d, e.get('source')),
                (d, slugify(e.get('title') or ''), slugify(e.get('venue') or ''))}
    gone = set()
    for e in events:
        if e.get('unavailable') and e.get('date'):
            gone |= keys(e)
    kept = []
    for e in events:
        why = unavailable(e)
        if not why and e.get('date') and keys(e) & gone:
            why = 'listed as unavailable by its source'
        if why:
            print('unavailable: dropped %r %s (%s)' % (e.get('title'), e.get('date', 'weekly'), why))
        else:
            kept.append(e)
    return kept


def weekly_runs(e, d):
    """Does weekly event e happen on date d?

    'months' limits a program to part of the year; 'skip' lists dates the venue
    says it is closed."""
    return (d.weekday() == (e['day'] - 1) % 7
            and d.month in e.get('months', range(1, 13))
            and str(d) not in e.get('skip', ()))


def load_venues():
    """{venue|city: (lat, lon)} for events, or {} when not geocoded yet.

    Written by scripts/geocode_venues.py. Entries it could not resolve carry a
    null lat and are skipped here, so an unresolved venue shows no distance
    rather than a made-up one. Absent file = the site behaves as it did before
    distances existed.
    """
    try:
        rows = load('venues.json')
    except FileNotFoundError:
        return {}
    return {'%s|%s' % (r['venue'], r['city']): (r['lat'], r['lon'])
            for r in rows if r.get('lat') is not None and r.get('lon') is not None}


VENUES = load_venues()


def load_classes():
    """Sports/activity classes from data/classes_sac.json (scraper-owned)."""
    try:
        return load('classes_sac.json')
    except FileNotFoundError:
        return []


CLASSES = load_classes()


def load_towns():
    """(towns that get a page, [(town name, places near it)] for the rest)."""
    places, keep, skipped = load('places.json'), [], []
    for t in load('towns.json'):
        if FOCUS_REGION and t.get('region') != FOCUS_REGION:
            continue
        n = sum(miles(t['lat'], t['lon'], p['lat'], p['lon']) <= MAX_MILES for p in places)
        if n >= MIN_PLACES:
            keep.append(t)
        else:
            skipped.append((t['name'], n))
    return keep, skipped


TOWNS, SKIPPED_TOWNS = load_towns()

PHOTO_DIR = os.path.join(ROOT, 'assets', 'photos')


def photo_for(slug):
    p = os.path.join(PHOTO_DIR, '%s.webp' % slug)
    return 'assets/photos/%s.webp' % slug if os.path.exists(p) else None


# Extra photos for a coming-up event's details, keyed by group. Only the main
# photo (photo_for) shows on the tile; these appear as thumbnails in the dialog,
# tap one to swap the big photo. Paths are site-root relative.
SEASONAL_GALLERY = {
    'house-of-bread': [
        'assets/photos/house-of-bread-herald.webp',
        'assets/photos/house-of-bread-firepit.webp',
        'assets/photos/house-of-bread-family.webp',
        'assets/photos/house-of-bread-craft.webp',
    ],
}


# Event venues whose photo file doesn't match slugify(venue). The file on the
# right already exists in assets/photos; the key is slugify(venue name).
VENUE_PHOTO_ALIASES = {
    'central-library': 'sacramento-public-library',
    'sacramento-children-s-museum': 'sacramento-children-rsquo-s-museum',
    'keema-s-pumpkin-farm': 'keemas-pumpkin-2026',
    'cool-patch-pumpkins': 'cool-patch-2026',
    'dave-s-pumpkin-patch': 'daves-pumpkin-2026',
    'museum-of-science-and-curiosity': 'smud-museum-of-science-and-curiosity',
    # Farmers markets each have their own real photo now.
    'laguna-gateway-center': 'elk-grove-farmers-market',
    'old-town-elk-grove': 'old-town-elk-grove-farmers-market',
    'historic-folsom-plaza': 'historic-folsom-farmers-market',
}


def event_photo(venue):
    """Photo of an event's venue (assets/photos/....webp), or None.

    Drop a <venue-slug>.webp into assets/photos to cover another venue. A
    library branch without a photo gets the book tile, not a picture of a
    different building."""
    slug = slugify(venue or '')
    return photo_for(VENUE_PHOTO_ALIASES.get(slug, slug))


# ------------------------------------------------------------------- the frame
HEAD = '''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="google-site-verification" content="dm2Pu9RXpaVxuBA3NeG7Tp5krl5A987svIRWzIHpHtE" />
<title>{title}</title>
<meta name="description" content="{desc}" />
<link rel="canonical" href="{canonical}" />

<meta property="og:type" content="website" />
<meta property="og:title" content="{title}" />
<meta property="og:description" content="{desc}" />
<meta property="og:url" content="{canonical}" />
{og_image}
<link rel="icon" href="{up}assets/favicon-48.png" sizes="48x48" type="image/png" />
<link rel="apple-touch-icon" href="{up}assets/apple-touch-icon.png" />
<link rel="preload" href="{up}assets/fonts/national-park.woff2" as="font" type="font/woff2" crossorigin />
<link rel="stylesheet" href="{up}assets/style.css?v={style_v}" />
<script>document.documentElement.className = 'js';</script>
{script}</head>
<body>
<a class="skip" href="#top">Skip to content</a>
<header class="wrap top">
  <a href="{up}"><img src="{up}assets/logo-lockup.png" width="600" height="163" alt="SacMoms" /></a>
  <nav aria-label="Main">{nav}</nav>
</header>
<main id="top"{main}>
'''

FOOT = '''</main>
<footer>
  <div class="scene" aria-hidden="true"><i></i></div>
  <div class="wrap">
    <nav aria-label="Cities">{cities}</nav>
    <nav aria-label="More">{nav}<a href="{up}contact/">Contact</a></nav>
    <p><a href="mailto:hello@sacmoms.com">hello@sacmoms.com</a> &mdash; event tips and corrections welcome.</p>
    <p>&copy; 2026 SacMoms</p>
  </div>
</footer>
<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{{"token": "96be0c24d1da427b89065462a3b5fc07"}}'></script><!-- End Cloudflare Web Analytics -->
</body>
</html>
'''

SECTIONS = (('places', 'Places'), ('classes', 'Classes'), ('blog', 'Blog'))


def render(base, path, title, desc, body, og_image='', main='', script=True, dialogs='', after=''):
    """A whole page. path is relative to the site root and ends in a slash
    ('' for the homepage); body goes inside <main>."""
    up = '../' * path.count('/')
    nav = ''.join('<a href="%s%s/"%s>%s</a>' % (
        up, s, ' aria-current="page"' if path == s + '/' else '', name) for s, name in SECTIONS)
    out = HEAD.format(
        title=html.escape(title, quote=True), desc=html.escape(desc, quote=True), canonical=base + path,
        up=up, og_image='<meta property="og:image" content="%s%s" />' % (base, og_image) if og_image else '',
        style_v=STYLE_V, nav=nav, main=main,
        script='<script src="%sassets/app.js?v=%s" defer></script>\n' % (up, APP_JS_V) if script else '')
    out += body + dialogs
    icons = [s for s in read('templates/sprite.svg').splitlines(True)
             if '#%s"' % s.split('"')[1] in out]
    if icons:
        out += '<svg hidden aria-hidden="true">\n%s</svg>\n' % ''.join(icons)
    cities = ''.join('<a href="%s%s/">%s</a>' % (up, slugify(t['name']), html.escape(t['name'])) for t in TOWNS)
    foot = FOOT.format(up=up, cities=cities, nav=nav)
    return out + foot.replace('</main>\n', '</main>\n' + after, 1)


def label(big, before='', after=''):
    """The sunburst banner with the page's heading. `big` is lettered to fill
    the width; `before` or `after` is the rest of the sentence."""
    return ('<div class="label"><div class="wrap"><h1 style="--n:%d">%s%s%s</h1></div></div>\n'
            % (len(html.unescape(big)), '<small>%s</small> ' % before if before else '', big,
               ' <small>%s</small>' % after if after else ''))


def hill(inner, name, cls='picks'):
    """The green band under the banner, where you choose a day, city or kind."""
    return ('<nav class="hill" aria-label="%s"><div class="wrap %s">%s</div></nav>\n' % (name, cls, inner))


def icon(name):
    return '<svg class="ico" aria-hidden="true"><use href="#%s"/></svg>' % name


def tile(title, href, lines=(), photo=None, art='i-play', plate='', more='', attrs='', up='',
         alt='', h='h3', offsite=True, flags=()):
    """One picture tile: an event, a place, a post. The whole tile is the link;
    where there is `more`, app.js opens it in a dialog instead. `flags` are lines
    that stand out, such as a closure."""
    pic = ('<div class="pic"><img src="%s%s" alt="%s" width="400" height="300" loading="lazy" /></div>'
           % (up, photo, html.escape(alt, quote=True)) if photo else
           '<div class="pic art">%s</div>' % icon(art))
    return ('<article class="tile"%s>%s%s<%s><a href="%s"%s>%s</a></%s>%s%s%s</article>\n'
            % (attrs, pic, plate, h, html.escape(href, quote=True),
               ' target="_blank" rel="noopener"' if offsite else '', title, h,
               ''.join('<p>%s</p>' % line for line in lines if line),
               ''.join('<p class="flag">%s</p>' % flag for flag in flags),
               '<div class="more">%s</div>' % more if more else ''))


def data_attrs(**values):
    """' data-mi="0.4" data-env="indoor"', leaving out whatever is empty."""
    return ''.join(' data-%s="%s"' % (k, html.escape(str(v), quote=True))
                   for k, v in values.items() if v not in (None, ''))


def dots(*facts):
    """'4.4 mi · Ages 0–5'. No-break spaces keep each short fact on one line."""
    return '&nbsp;&middot; '.join(f.replace(' ', '&nbsp;') if len(f) < 16 else f for f in facts if f)


def mi_span(dist):
    return '<span class="mi">%s&nbsp;mi</span>' % show_miles(dist)


def acts(*links):
    """The buttons at the end of a place's details."""
    return '<div class="acts">%s</div>' % ''.join(
        '<a href="%s" target="_blank" rel="noopener">%s</a>' % (html.escape(url, quote=True), name)
        for name, url in links if url)


MAPS = 'https://www.google.com/maps/search/?api=1&query='


# --------------------------------------------------------------------- places
SPEC_ROWS = (('price', 'Price'), ('toddler', 'Toddlers'),
             ('restrooms', 'Restrooms'), ('shade', 'Shade'),
             ('parking', 'Parking'), ('visit', 'Typical visit'))


def spec_html(p):
    """Structured facts lifted out of the prose, so places compare at a glance.

    Only rows with a sourced value render -- a missing fact is omitted, never
    invented. Values come from data/places.json 'spec', extracted from each
    place's own description or its official site.
    """
    spec = p.get('spec') or {}
    rows = ''.join('<div><dt>%s</dt><dd>%s</dd></div>' % (name, html.escape(spec[k]))
                   for k, name in SPEC_ROWS if spec.get(k))
    return '<dl class="spec">%s</dl>' % rows if rows else ''


def place_city(p):
    """The city a place is in: 'city' when 'where' is a neighbourhood, else the
    last part of 'where' ('William Land Park, Sacramento')."""
    return p.get('city') or p['where'].split(',')[-1].strip()


def pick_places(town, places, total, want=lambda p: True):
    """(local, nearby) lists of (miles, place), each closest first."""
    ranked = sorted(((miles(town['lat'], town['lon'], p['lat'], p['lon']), p) for p in places),
                    key=lambda x: x[0])
    ranked = [(d, p) for d, p in ranked if d <= LIST_MILES and want(p)]
    local = [(d, p) for d, p in ranked if place_city(p) == town['name']]
    rest = [(d, p) for d, p in ranked if place_city(p) != town['name']]
    return local, rest[:max(MIN_NEARBY, total - len(local))]


def name_list(group, n=2):
    """'A, B and 9 more' from a list of (miles, place). Names are HTML already."""
    names = [p['name'] for _, p in group]
    if len(names) > n + 1:
        names = names[:n] + ['%d more' % (len(names) - n)]
    return ' and '.join(filter(None, [', '.join(names[:-1]), names[-1]]))


def place_card(p, dist=None, up='../', city=True):
    """A place: photo, distance, name and who it suits. Everything else is in
    its details, which are plain page text when JavaScript is off."""
    closed = (p.get('status') or '').lower() == 'closed' and p.get('reopens', '') > today_iso()
    flags = []
    if closed:
        flags.append('Closed for the season &middot; %s' % html.escape(
            p.get('reopens_label') or 'reopens ' + fmt_checked(p['reopens'])))
    # A dated notice (a closure, holiday hours) removes itself once it is over.
    notice = p.get('notice') or {}
    if notice.get('until', '') >= today_iso():
        flags.append(html.escape(notice['text']))
    checked = ''
    if p.get('last_checked') and (closed or (p.get('status') or '').lower() == 'open'):
        checked = '<p class="fine">%sLast checked %s</p>' % (
            '' if closed else 'Open &middot; ', fmt_checked(p['last_checked']))
    # Directions goes to Google Maps; hours and tickets live on the venue's
    # own site, so that link is separate instead of pretending Maps has them.
    more = ('<p>%s &middot; %s</p><p>%s</p>%s<p><b>Before you go</b> %s</p>%s%s'
            % (p['where'], p['envlabel'], p['desc'], spec_html(p), p['note'], checked,
               acts(('Directions', MAPS + p['mapq']), ('Official site', p.get('url')),
                    ('Tickets', (p.get('spec') or {}).get('tickets_url')))))
    lines = [html.escape(place_city(p)) if city else '',
             dots(p['ages'], 'Free' if is_free(p) else '')]
    return tile(p['name'], p.get('url') or MAPS + p['mapq'], lines, photo_for(slugify(p['name'])), p['icon'],
                '<b class="plate mi"%s</b>' % (' hidden>' if dist is None else '>%s&nbsp;mi' % show_miles(dist)),
                more, ' id="place=%s"' % slugify(html.unescape(p['name']).replace('’', "'"))
                + data_attrs(at='%s,%s' % (p['lat'], p['lon']), mi=None if dist is None else round(dist, 1),
                             age=p['age'], env=p['env'], free='1' if is_free(p) else ''), up, flags=flags)


def place_groups(town, local, nearby, up, what='', cls='tiles'):
    """The 'In Elk Grove' and 'Near Elk Grove' lists."""
    out = ''
    for where, group in (('in', local), ('near', nearby)):
        if group:
            out += '<section class="group"><h2>%s %s</h2>\n<div class="%s">\n%s</div></section>\n' % (
                (what + ' ' + where).strip() if what else where.capitalize(), html.escape(town['name']), cls,
                ''.join(place_card(p, d, up, city=where == 'near') for d, p in group))
    return out


def variant_links(town, places, slugs, up, cls=''):
    """Short links to this city's indoor/outdoor/free pages, skipping any not
    built. The accessible name says which city."""
    return ''.join('<a%s href="%s%s/" aria-label="%s near %s">%s</a>'
                   % (cls, up, fp['slug'], fp['link'], html.escape(town['name']), fp['slug'].capitalize())
                   for fp in FILTER_PAGES
                   if fp['slug'] in slugs and any(pick_places(town, places, VARIANT_TOTAL, fp['filter'])))


# --------------------------------------------------------------------- events
# What the age filter knows about an event. Unknown means every age: an event is
# never hidden for something we have no data about.
AGE_BANDS = (('0-2', 0, 2), ('3-5', 3, 5), ('6-9', 6, 9), ('10+', 10, 99))
EVENT_AGE_RANGES = {'Babies 0–18 mo': (0, 1), '24 months & under': (0, 2), 'Under 6': (0, 5), 'Under 8': (0, 7)}


def event_ages(ages):
    """The age bands an event suits, from 'Ages 6–7', '2-5' or 'Ages 5+'."""
    m = re.fullmatch(r'(?:Ages )?(\d+)(?:[–-](\d+)|\+)', ages or '')
    low, high = (int(m[1]), int(m[2] or 99)) if m else EVENT_AGE_RANGES.get(ages, (0, 99))
    return ' '.join(band for band, a, b in AGE_BANDS if low <= b and high >= a)


def event_env(e):
    """Indoor/outdoor for an event, from venue and title keywords.

    Returns '' when nothing matches: app.js treats unknown as matching any
    setting filter rather than hiding the event for missing data.
    """
    t = (e.get('title') or '').lower()
    v = (e.get('venue') or '').lower()
    if 'outdoor' in t:
        return 'outdoor'
    if 'library' in v or 'museum' in v or 'book' in v:
        return 'indoor'
    if 'market' in t or 'market' in v or 'plaza' in v or 'old town' in v:
        return 'outdoor'
    return ''


def is_library(e):
    return 'library' in e.get('venue', '').lower()


def events_jsonld(ev, town, week_dates):
    """schema.org Event markup for what the page actually lists.

    The stated long-term plan is ads, so event rich results are worth having.
    Two rules keep this honest, because structured data that disagrees with the
    page is an SEO liability rather than a win:

    - Only events already rendered on this page are described, over the same
      window, so the markup can never advertise more than the page shows.
    - Nothing is invented to satisfy the schema. An event whose hour is not
      sourced gets a date-only startDate rather than a guessed clock time, and
      no offset is emitted at all: Sacramento switches between PDT and PST, and
      a hardcoded offset would be silently wrong for half the year. Local time
      without an offset is valid ISO 8601 and reads as local to the venue.
    """
    items = []
    for e in ev:
        # Weekly events recur, so resolve them to the concrete dates they land
        # on inside the window; dated events already carry one.
        if 'date' in e:
            dates = [e['date']] if e['date'] in week_dates else []
        elif 'day' in e:
            dates = [d for d in sorted(week_dates)
                     if weekly_runs(e, datetime.date.fromisoformat(d))]
        else:
            continue
        for d in dates:
            item = {
                '@type': 'Event',
                'name': e['title'],
                'startDate': '%sT%s' % (d, e['time']) if e.get('time') else d,
                'eventAttendanceMode': 'https://schema.org/OfflineEventAttendanceMode',
                'eventStatus': 'https://schema.org/EventScheduled',
                'location': {
                    '@type': 'Place',
                    'name': e['venue'],
                    'address': {
                        '@type': 'PostalAddress',
                        'addressLocality': e.get('city', town['name']),
                        'addressRegion': 'CA',
                        'addressCountry': 'US',
                    },
                },
            }
            if e.get('time') and e.get('until'):
                item['endDate'] = '%sT%s' % (d, e['until'])
            if e.get('blurb'):
                item['description'] = e['blurb']
            if e.get('source'):
                item['url'] = e['source']
            items.append(item)
    if not items:
        return ''
    items.sort(key=lambda i: i['startDate'])
    for i in items:
        i['@context'] = 'https://schema.org'
    # </script> inside a JSON string would close the tag early.
    blob = json.dumps(items, ensure_ascii=False, indent=1).replace('</', '<\\/')
    return '<script type="application/ld+json">\n%s\n</script>\n' % blob


def places_jsonld(places):
    """Schema.org TouristAttraction markup for the place cards on a city page."""
    items = []
    for p in places:
        items.append({
            '@type': 'TouristAttraction',
            'name': p['name'],
            'description': html.unescape(p['desc']),
            'url': 'https://www.google.com/maps/search/?api=1&query=%s' % p['mapq'],
            'geo': {
                '@type': 'GeoCoordinates',
                'latitude': p['lat'],
                'longitude': p['lon'],
            },
            'address': {
                '@type': 'PostalAddress',
                'addressLocality': p['where'],
                'addressRegion': 'CA',
                'addressCountry': 'US',
            },
        })
    if not items:
        return ''
    for i in items:
        i['@context'] = 'https://schema.org'
    # </script> inside a JSON string would close the tag early.
    blob = json.dumps(items, ensure_ascii=False, indent=1).replace('</', '<\\/')
    return '<script type="application/ld+json">\n%s\n</script>\n' % blob


def _month_day(d):
    """'Oct 3' — no leading zeros, no platform-dependent strftime flags."""
    months = ['Jan','Feb','Mar','Apr','May','Jun',
              'Jul','Aug','Sep','Oct','Nov','Dec']
    return '%s %d' % (months[d.month - 1], d.day)


def format_date_range(dates):
    ds = sorted(datetime.date.fromisoformat(d) for d in dates)
    if len(ds) == 1:
        return _month_day(ds[0])
    all_weekend = all(d.weekday() in (5, 6) for d in ds)
    first, last = ds[0], ds[-1]
    if all_weekend and len(ds) > 2:
        return 'Weekends %s &ndash; %s' % (_month_day(first), _month_day(last))
    if first.month == last.month:
        return '%s &ndash; %s' % (_month_day(first), last.day)
    return '%s &ndash; %s' % (_month_day(first), _month_day(last))


def short_range(dates):
    """'Jan 23–31': format_date_range() without the spaces, to fit a plate."""
    return format_date_range(dates).replace(' &ndash; ', '&ndash;')


def group_seasonal(events, town):
    """Curated special events as one entry per group, soonest first."""
    groups = collections.OrderedDict()
    for e in events:
        groups.setdefault(e.get('group', e['title']), []).append(e)
    result = []
    for key, entries in groups.items():
        entries.sort(key=lambda e: e['date'])
        g = dict(entries[0], group_key=key, dates=[e['date'] for e in entries])
        lat, lon = VENUES.get('%s|%s' % (g.get('venue', ''), g.get('city', '')), (g.get('lat'), g.get('lon')))
        if lat is None or lon is None:
            continue
        g['lat'], g['lon'] = lat, lon
        g['dist'] = round(miles(town['lat'], town['lon'], lat, lon), 1)
        if g['dist'] <= LIST_MILES:
            result.append(g)
    result.sort(key=lambda g: g['dates'][0])
    return result


def seasonal_section_html(groups):
    """'Coming up'. The homepage links straight to #<group>, so the id, the
    gallery and the fuller details all ride on the tile itself."""
    tiles = ''
    for g in groups:
        key = g['group_key']
        when = format_date_range(g['dates'])
        if g.get('time'):
            when += ' &middot; ' + html.escape(event_time(g))
        where = '%s, %s' % (g['venue'], g['city'])
        ages = html.escape(short_ages(g.get('ages', 'All ages')))
        more = '<p class="when">%s</p><p>%s</p>%s%s' % (
            when, html.escape(g.get('blurb', '')),
            '<p>%s</p>' % html.escape(g['details']) if g.get('details') else '',
            acts(('Directions', MAPS + quote_plus('%s %s' % (g['venue'], g['city']))),
                 ('Official site', g.get('source'))))
        tiles += tile(
            html.escape(g['title']), g.get('source') or MAPS + quote_plus(where),
            [html.escape(where), dots(mi_span(g['dist']), ages)], photo_for(key), 'i-spark',
            '<b class="plate">%s</b>' % short_range(g['dates']), more,
            ' id="%s"' % html.escape(key, quote=True) + data_attrs(
                ends=g['dates'][-1], at='%s,%s' % (g['lat'], g['lon']), mi=g['dist'],
                gallery=','.join('../' + p for p in SEASONAL_GALLERY.get(key, []))), '../')
    return ('<section class="wrap wait" id="seasonal">\n<h2 class="head">Coming up</h2>\n'
            '<div class="tiles shelf">\n%s</div>\n</section>\n' % tiles)


def check_app_contract(page_html, slug):
    """Fail the build if app.js reaches for an element the page does not emit.

    Every getElementById() in app.js must resolve on a city page, the one page
    that uses all of them. This exists because the two drifted once: a stale
    build.py was committed over a newer one, which dropped the <dialog> markup
    while leaving assets/ untouched. The Details button still rendered, app.js
    still looked up the dialog, the null guard returned early, and clicking a
    card silently did nothing on the live site. Nothing failed -- it just
    quietly stopped working.
    """
    needed = set(re.findall(r"getElementById\('([A-Za-z0-9_-]+)'\)", read('assets/app.js')))
    missing = sorted(i for i in needed if ('id="%s"' % i) not in page_html)
    if missing:
        raise SystemExit(
            'build aborted: %s/ is missing element id(s) %s that assets/app.js '
            'looks up. The page template and the script have drifted apart.'
            % (slug, ', '.join(missing)))


def check_js_scope_contract():
    """Fail the build if app.js uses a name it never declares.

    One such slip once threw a ReferenceError that a try/catch swallowed, so
    filters were never saved and no details dialog opened. The script looked
    fine and the tests passed. This reads declarations with regular expressions,
    so app.js sticks to `var` and `function`.
    """
    src = read('assets/app.js')
    # strip strings, regex literals, then comments
    src = re.sub(r"'(?:[^'\\\n]|\\.)*'", "''", src)
    src = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', src)
    src = re.sub(r'([=(:,!&|?]\s*|return\s+)/((?![/*])(?:[^/\\\n\[]|\\.|\[[^\]\n]*\])+/[gimsuy]*)',
                 r"\1''", src)
    src = re.sub(r'/\*[\s\S]*?\*/', ' ', src)
    src = re.sub(r'//[^\n]*', ' ', src)
    keywords = set('break case catch class const continue debugger default delete do else '
                   'export extends finally for function if import in instanceof new return super '
                   'switch this throw try typeof var void while with yield let static '
                   'true false null undefined NaN Infinity'.split())
    allowed_globals = {'window', 'document', 'navigator', 'location', 'history',
                       'localStorage', 'JSON', 'Math', 'Date', 'Array', 'Object', 'String',
                       'Number', 'RegExp', 'encodeURIComponent', 'decodeURIComponent',
                       'parseInt', 'parseFloat', 'isNaN', 'setTimeout', 'clearTimeout',
                       'console', 'arguments'}
    declared = set()
    for m in re.finditer(r'\bvar\s+([^;]+);', src):
        for part in m.group(1).split(','):
            d = re.match(r'\s*([A-Za-z_$][\w$]*)', part)
            if d:
                declared.add(d.group(1))
    declared.update(re.findall(r'\bfunction\s+([A-Za-z_$][\w$]*)', src))
    for m in re.finditer(r'\bfunction(?:\s+[A-Za-z_$][\w$]*)?\s*\(([^)]*)\)', src):
        declared.update(p.strip() for p in m.group(1).split(','))
    declared.update(re.findall(r'\bcatch\s*\(\s*([A-Za-z_$][\w$]*)\s*\)', src))
    code = re.sub(r'\.[A-Za-z_$][\w$]*', '', src)                     # obj.prop
    code = re.sub(r'([{,]\s*)[A-Za-z_$][\w$]*(?=\s*:)', r'\1', code)  # object keys
    used = set(re.findall(r'\b[A-Za-z_$][\w$]*\b', code))
    bad = sorted(used - keywords - allowed_globals - declared)
    if bad:
        raise SystemExit('build aborted: assets/app.js uses undeclared name(s): ' + ', '.join(bad))


def clock(t):
    h, m = t.split(':')
    return '%d%s %s' % (int(h) % 12 or 12, '' if m == '00' else ':' + m, 'pm' if int(h) >= 12 else 'am')


def clock_range(a, b):
    """'10:30–11 am', or '11 am–12 pm' across noon."""
    a, b = clock(a), clock(b)
    return '%s–%s' % (a[:-3] if a[-2:] == b[-2:] else a, b)


def event_time(e):
    if e.get('time') and e.get('until'):
        return clock_range(e['time'], e['until'])
    return clock(e['time']) if e.get('time') else e.get('timeLabel') or 'Time not confirmed'


def start_end(e):
    """'10:30-11:00' for app.js, which works out what is over."""
    return '-'.join(filter(None, [e['time'], e.get('until')])) if e.get('time') else ''


def full_ages(ages):
    """'Ages 6–15 (5 & under area too)' from '6-15 (5 & under area too)'."""
    ages = re.sub(r'(\d)-(\d)', r'\1–\2', ages)
    return 'Ages ' + ages if re.match(r'\d+(–\d|\+)', ages) else ages


def short_ages(ages):
    """The same without what is in brackets, which only the details have room for."""
    return re.sub(r'\s*\(.*\)$', '', full_ages(ages))


WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def next_days(n):
    today = datetime.date.fromisoformat(today_iso())
    return [str(today + datetime.timedelta(days=i)) for i in range(n)]


def town_days(town, events, dated, dates):
    """[(iso date, [events])] for every date given. A day starts with the town's
    own events, by time, then the rest from closest to farthest.

    The events are copies: the source dicts are shared by all five city pages,
    so a distance written in place would be whichever city was built last."""
    days = []
    for d in dates:
        day = datetime.date.fromisoformat(d)
        on, seen = [], collections.Counter()
        for e in events + dated:
            if e['region'] != town['region'] or not (
                    e['date'] == d if 'date' in e else weekly_runs(e, day)):
                continue
            e = dict(e, date=d, photo=event_photo(e.get('venue')))
            if '%s|%s' % (e.get('venue', ''), e.get('city', '')) in VENUES:
                e['lat'], e['lon'] = VENUES['%s|%s' % (e['venue'], e['city'])]
                e['dist'] = round(miles(town['lat'], town['lon'], e['lat'], e['lon']), 1)
            on.append(e)
        on.sort(key=lambda e: e.get('time') or '99:99')
        for e in on:
            # Shared links are #event=<date>-<title>-<venue>; a second session of
            # the same thing that day gets a number.
            e['id'] = '%s-%s' % (d, slugify('%s-%s' % (e['title'], e.get('venue', '')))[:60])
            seen[e['id']] += 1
            if seen[e['id']] > 1:
                e['id'] += '-%d' % seen[e['id']]
        on.sort(key=lambda e: 0 if e.get('city') == town['name'] else e.get('dist', 99) + 1)
        days.append((d, on))
    return days


def event_tile(e, town, up):
    venue, city, price = e.get('venue', ''), e.get('city', ''), e.get('price', '')
    where = venue
    if city and city not in venue and city != town['name']:
        where += ', ' + city
    ages = short_ages(e.get('ages', ''))
    # What the tile had no room for.
    full = dots(html.escape(full_ages(e['ages'])) if '(' in e.get('ages', '') else '',
                html.escape(price) if price != 'Free' else '')
    return tile(
        html.escape(e['title']), e.get('source') or MAPS + quote_plus('%s %s' % (venue, city)),
        [html.escape(where), dots(mi_span(e['dist']) if 'dist' in e else '', html.escape(ages),
                                  'Free' if price == 'Free' else '')],
        e['photo'], 'i-book' if is_library(e) else 'i-spark',
        '<b class="plate">%s</b>' % html.escape(event_time(e)),
        '<p>%s</p>%s' % (html.escape(e.get('blurb', '')), '<p>%s</p>' % full if full else ''),
        ' id="event=%s"' % e['id'] + data_attrs(
            t=start_end(e), city=city,
            at='%s,%s' % (e['lat'], e['lon']) if 'dist' in e else '', mi=e.get('dist'),
            age=event_ages(e.get('ages')), env=event_env(e), lib='1' if is_library(e) else ''), up)


def day_sections(days, town, up, cls='tiles'):
    out = ''
    for d, on in days:
        day = datetime.date.fromisoformat(d)
        out += '<section class="day group" id="d-%s" data-date="%s"><h2>%s, %s</h2>\n%s</section>\n' % (
            d, d, WEEKDAYS[day.weekday()], _month_day(day),
            '<div class="%s">\n%s</div>' % (cls, ''.join(event_tile(e, town, up) for e in on)) if on
            else '<p class="none">Nothing listed.</p>')
    return out


def day_class(day):
    return {5: ' class="sat"', 6: ' class="sun"'}.get(day.weekday(), '')


def day_strip(dates):
    """A city page's week. Without JavaScript these are links down the page."""
    cells = ''
    for d in dates:
        day = datetime.date.fromisoformat(d)
        cells += '<a%s href="#d-%s" data-date="%s"><span>%s</span> <b>%d</b></a>\n' % (
            day_class(day), d, d, WEEKDAYS[day.weekday()][:3], day.day)
    return hill('<div class="days" id="days">\n%s</div>' % cells, 'Pick a day', 'wait')


def day_grid(days):
    """A calendar's weeks, from this Sunday to the last date with an event.
    app.js shows three at a time."""
    count = {d: len(on) for d, on in days}
    first = datetime.date.fromisoformat(days[0][0])
    start = first - datetime.timedelta(days=(first.weekday() + 1) % 7)
    end = datetime.date.fromisoformat(max([d for d, n in count.items() if n], default=days[0][0]))
    cells = ''.join('<i aria-hidden="true">%s</i>' % c for c in 'SMTWTFS')
    for i in range(((end - start).days // 7 + 1) * 7):
        day = start + datetime.timedelta(days=i)
        d = str(day)
        inner = ('<small>%s</small>' % _month_day(day)[:3] if day.day == 1 or not i else '') + '<b>%d</b>' % day.day
        if not count.get(d):
            cells += '<span%s data-date="%s" aria-hidden="true">%s</span>\n' % (day_class(day), d, inner)
        else:
            # A date past the written-out list opens only with JavaScript.
            link = ' href="#d-%s"' % d if (day - first).days < CAL_DAYS else ''
            cells += '<a%s%s data-date="%s" data-n="%d">%s</a>\n' % (day_class(day), link, d, count[d], inner)
    return hill('<div class="pager"><button type="button" data-step="-1" aria-label="Earlier dates">%s</button>'
                '<b aria-live="polite"></b><button type="button" data-step="1" aria-label="Later dates">%s</button></div>\n'
                '<div class="days cal" id="days">%s</div>' % (icon('i-left'), icon('i-right'), cells),
                'Pick a date', 'wait')


# -------------------------------------------------------------------- dialogs
AGE_OPTIONS = (('0-2', '0&ndash;2'), ('3-5', '3&ndash;5'), ('6-9', '6&ndash;9'), ('10+', '10+'))
ENV_OPTIONS = (('indoor', 'Indoors'), ('outdoor', 'Outdoors'))
DIST_OPTIONS = (('5', '5 mi'), ('10', '10 mi'), ('20', '20 mi'))
COST_OPTIONS = (('1', 'Free'),)

DETAILS = '''<dialog id="details" aria-labelledby="dTitle">
  <button class="x" type="button" data-close aria-label="Close">&times;</button>
  <img id="dPic" alt="" width="800" height="450" />
  <div id="dThumbs"></div>
  <div class="in"><h2 id="dTitle"></h2><div id="dBody"></div></div>
</dialog>
'''


def radios(name, legend, options):
    return '<fieldset data-f="%s"><legend>%s</legend><div class="opts">%s</div></fieldset>\n' % (
        name, legend, ''.join(
            '<label><input type="radio" name="%s" value="%s"%s /><span>%s</span></label>'
            % (name, v, '' if v else ' checked', text) for v, text in (('', 'Any'),) + options))


def filter_sheet(cost=False):
    """Every filter lives in this one sheet, and applies to events and places
    alike."""
    return DETAILS + '''<dialog id="sheet" aria-labelledby="sTitle"><div class="in">
  <button class="x" type="button" data-close aria-label="Close">&times;</button>
  <h2 id="sTitle">Filter</h2>
%s  <form id="near"><h3>Distance from</h3>
    <div><button class="pill" type="button" id="geo">My location</button>
    <input id="zip" type="text" inputmode="numeric" maxlength="5" placeholder="Zip code" aria-label="Zip code" autocomplete="postal-code" />
    <button class="pill">Go</button></div>
    <p id="nearNote" role="status"></p></form>
  <button class="go" type="button" id="go" data-close>Show results</button>
</div></dialog>
''' % (radios('age', 'Age', AGE_OPTIONS) + radios('env', 'Setting', ENV_OPTIONS)
       + (radios('free', 'Cost', COST_OPTIONS) if cost else '') + radios('dist', 'Within', DIST_OPTIONS))


# The filters in use show up as chips beside the button.
FILTER_BAR = '''<div class="bar"><div id="active"></div>\
<button class="pill needs-js" type="button" data-sheet aria-haspopup="dialog">%s Filter</button></div>
<p class="sr" id="status" role="status"></p>
''' % icon('i-filter')


def town_attrs(town):
    return data_attrs(name=town['name'], at='%s,%s' % (town['lat'], town['lon']))


# ---------------------------------------------------------------------- pages


def calendar_page(town, places, events, dated, base):
    slug, name = slugify(town['name']), html.escape(town['name'])
    mine = [e for e in dated if e['region'] == town['region'] and e['date'] >= today_iso()]
    dates = next_days(CAL_DAYS)
    last = max([e['date'] for e in mine] + [dates[-1]])
    days = town_days(town, events, dated, [d for d in next_days(CAL_REACH) if d <= last])
    later = [(d, on) for d, on in days[CAL_DAYS:] if on]

    title = "Kids' Events in %s This Week · %s" % (town['name'], SITE_NAME)
    desc = ("Kids' events in and around %s, %s, listed by day with the time, place, ages "
            'and a link to each official listing.'
            % (town['name'], html.unescape(format_date_range([dates[0], dates[-1]]))))

    body = label('Kids&rsquo; events', after='in ' + name)
    body += day_grid(days)
    body += '<section class="wrap list wait" id="list">\n%s<div id="events">\n%s</div>\n' % (
        FILTER_BAR, day_sections(days[:CAL_DAYS], town, '../../', 'tiles rows'))
    if later:
        # Dates further out, opened from the grid.
        body += '<template id="later">\n%s</template>\n' % day_sections(later, town, '../../', 'tiles rows')
    body += '<div class="pills">%s<a class="pill" href="../" aria-label="All places near %s">All places</a></div>\n</section>\n' % (
        variant_links(town, places, ('indoor', 'free'), '../', ' class="pill"'), name)

    ev = [e for e in events if e['region'] == town['region']] + mine
    return render(base, '%s/calendar/' % slug, title, desc, body, main=town_attrs(town),
                  dialogs=filter_sheet(), after=events_jsonld(ev, town, set(dates)))


def is_free(p):
    return (p.get('spec') or {}).get('price', '').startswith('Free')


FILTER_PAGES = [
    {
        'slug': 'indoor',
        'filter': lambda p: p.get('env') == 'indoor',
        'link': 'Indoor activities',
        'h1': ('Indoor activities', 'for kids near %s'),
        'title': 'Indoor activities for kids near %s · %s',
        'desc': 'Indoor play spaces, museums and activities for kids near %s — '
                'perfect for rainy days or hot afternoons.',
    },
    {
        'slug': 'outdoor',
        'filter': lambda p: p.get('env') == 'outdoor',
        'link': 'Outdoor activities',
        'h1': ('Outdoor activities', 'for kids near %s'),
        'title': 'Outdoor activities for kids near %s · %s',
        'desc': 'Parks, playgrounds and outdoor spots for kids near %s — '
                'the ones in town first, then the closest nearby.',
    },
    {
        'slug': 'free',
        'filter': is_free,
        'link': 'Free things to do',
        'h1': ('Free things to do', 'with kids near %s'),
        'title': 'Free things to do with kids near %s · %s',
        'desc': 'Free parks, playgrounds and splash pads for kids near %s — '
                'no tickets, no entry fee, just show up.',
    },
]


def filter_page(town, places, fp, base):
    slug, name = slugify(town['name']), html.escape(town['name'])
    unchanged = (slug, fp['slug']) in UNCHANGED_PAGES
    if unchanged:
        listed = sorted(((miles(town['lat'], town['lon'], p['lat'], p['lon']), p) for p in places),
                        key=lambda x: x[0])
        listed = [(d, p) for d, p in listed if d <= LIST_MILES and fp['filter'](p)]
    else:
        local, nearby = pick_places(town, places, VARIANT_TOTAL, fp['filter'])
        listed = local + nearby
    if not listed:
        return None

    tabs = '<a href="../" aria-label="All places near %s">All</a>' % name
    tabs += variant_links(town, places, [f['slug'] for f in FILTER_PAGES], '../')
    tabs = tabs.replace('<a href="../%s/"' % fp['slug'], '<a href="../%s/" aria-current="page"' % fp['slug'])
    body = label(fp['h1'][0], after=fp['h1'][1] % name)
    body += hill(tabs, 'Kinds of places')
    body += '<section class="wrap list full wait" id="list">\n' + FILTER_BAR
    if unchanged:
        body += ('<p class="lede">No entry fee, no tickets &mdash; just show up. %d free spots for kids near %s.</p>\n'
                 '<section class="group"><div class="tiles">\n%s</div></section>\n'
                 % (len(listed), name, ''.join(place_card(p, d, '../../') for d, p in listed)))
    else:
        body += place_groups(town, local, nearby, '../../')
    body += '<p class="none" id="none" hidden>No places match.</p>\n</section>\n'

    return render(base, '%s/%s/' % (slug, fp['slug']), fp['title'] % (town['name'], SITE_NAME),
                  fp['desc'] % town['name'], body, first_photo(listed), town_attrs(town),
                  dialogs=filter_sheet(), after=places_jsonld([p for _, p in listed]))


def first_photo(listed):
    return next(filter(None, (photo_for(slugify(p['name'])) for _, p in listed)), '')


_MONTHS = {m: i for i, m in enumerate(
    ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'], 1)}


def class_session_end(session):
    """ISO end date from a session like 'Oct 5 – Oct 28, 2026', else ''.

    The page compares it with the viewer's own date, so a class that has run
    its course reads as ended even when the daily build has not run since."""
    m = re.search(r'([A-Z][a-z]{2})[a-z]* (\d{1,2}), (\d{4})\s*$', session or '')
    if not m or m.group(1) not in _MONTHS:
        return ''
    return '%s-%02d-%02d' % (m.group(3), _MONTHS[m.group(1)], int(m.group(2)))


def current_classes(classes):
    """Classes that have not finished. A session that has no readable end date and
    isn't 'Ongoing...' aborts the build, or it could never expire."""
    out = []
    for c in classes:
        ends = class_session_end(c.get('session', ''))
        if not ends and not (c.get('session') or '').lower().startswith('ongoing'):
            raise SystemExit('build aborted: class %r has no readable end date in session %r '
                             "(want 'Jan 5 – Jan 26, 2027' or 'Ongoing enrollment')"
                             % (c.get('name'), c.get('session')))
        if not ends or ends >= today_iso():
            out.append(c)
    return out


def class_card_html(c):
    ages = html.escape(c.get('ages', 'All'))
    return '''<article class="class-card" data-sport="%s" data-city="%s" data-ends="%s">
<p class="age%s"><small>Ages</small> %s</p><u aria-hidden="true">Register</u>
<div><h3><a href="%s" target="_blank" rel="noopener">%s</a></h3>
<p><b>%s</b></p><p>%s</p><p>%s, %s</p><p>%s &middot; %s</p>%s</div>
</article>
''' % (html.escape(c.get('sport', '').lower(), quote=True), html.escape(c.get('city', '').lower(), quote=True),
       class_session_end(c.get('session', '')), ' long' if len(ages) > 4 else '', ages,
       html.escape(c.get('registration_url', ''), quote=True), html.escape(c['name']),
       re.sub(r' (?=[ap]m\b)', '&nbsp;', html.escape(c.get('schedule', ''))), html.escape(c.get('session', '')),
       html.escape(c.get('venue', '')), html.escape(c.get('city', '')),
       html.escape(c.get('price', '')), html.escape(c.get('provider', '')),
       '' if c.get('source') in (None, '', c.get('registration_url')) else
       '<p><a class="source" href="%s" target="_blank" rel="noopener">Source</a></p>' % html.escape(c['source'], quote=True))


def class_count(n):
    return '%d class%s' % (n, '' if n == 1 else 'es')


def classes_page(base):
    # Always written, even with nothing to list: skipping it would leave
    # yesterday's page, ended classes and all, on the live site.
    classes = current_classes(CLASSES)

    def choose(key, everything):
        names = sorted({c[key] for c in classes if c.get(key)}, key=str.lower)
        return '<select class="needs-js" data-for="%s" aria-label="%s"><option value="">%s</option>%s</select>' % (
            key, key.capitalize(), everything,
            ''.join('<option value="%s">%s</option>' % (html.escape(n.lower(), quote=True),
                                                        html.escape(n if n != n.lower() else n.capitalize()))
                    for n in names))

    title = 'Kids classes in %s · %s' % (FOCUS_LABEL, SITE_NAME)
    desc = ('Sports, dance, music and art classes for kids in %s — '
            'schedules, prices and registration links.' % FOCUS_LABEL)
    n = class_count(len(classes))
    body = label('Kids classes', after='in ' + FOCUS_LABEL)
    if classes:
        body += hill(choose('sport', 'All activities') + choose('city', 'All cities'), 'Filter classes', 'picks wait')
    body += '''<section class="wrap list wait" id="list">
<h2 class="head"><span id="clTotal">%s</span></h2>
<p class="sr" id="clCount" role="status">Showing all %s</p>
<div class="class-grid">
%s</div>
<p class="none" id="clEmpty"%s>%s</p>
<p class="fine">Spots fill, so check the listing before you plan on one.</p>
</section>
''' % (n, n, ''.join(class_card_html(c) for c in classes), ' hidden' if classes else '',
       'No classes match those filters.' if classes else
       'No current sessions right now. New ones are added as registration opens.')
    return render(base, 'classes/', title, desc, body)


def places_page(base, places):
    if not places:
        return None
    title = 'Places to take the kids in %s · %s' % (FOCUS_LABEL, SITE_NAME)
    desc = ('Every family-friendly place on %s — parks, playgrounds, museums, '
            'zoos and more across %s.' % (SITE_NAME, FOCUS_LABEL))
    body = label('Places', after='to take the kids in ' + FOCUS_LABEL)
    body += hill(''.join('<button type="button" data-set="%s" aria-pressed="%s">%s</button>'
                         % (v, 'false' if v else 'true', text) for v, text in
                         (('', 'All'), ('env=indoor', 'Indoors'), ('env=outdoor', 'Outdoors'), ('free=1', 'Free'))),
                 'Kinds of places', 'picks needs-js wait')
    body += ('<section class="wrap list full wait" id="list">\n%s<section class="group"><h2>%d places</h2>\n'
             '<div class="tiles small">\n%s</div></section>\n<p class="none" id="none" hidden>No places match.</p>\n</section>\n'
             % (FILTER_BAR, len(places),
                ''.join(place_card(p, up='../') for p in sorted(places, key=lambda p: p['name'].lower()))))
    return render(base, 'places/', title, desc, body, dialogs=filter_sheet(cost=True))


def fmt_post_date(ds):
    # '2026-09-30' -> 'Sep 30, 2026'; pass through anything unexpected.
    try:
        y, m, d = (int(x) for x in str(ds).split('-'))
        return '%s %d, %d' % (('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul',
                               'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[m - 1], d, y)
    except (ValueError, IndexError):
        return str(ds)


def post_photo(post):
    return photo_for(post['photo']) if post.get('photo') else None


def blog_index_page(base, posts):
    # A post may name a 'photo' from assets/photos or an 'icon' from the sprite.
    tiles = ''.join(
        tile(html.escape(p['title']), p['slug'] + '/', [html.escape(p.get('excerpt', ''))], post_photo(p),
             p.get('icon', 'i-spark'), '<b class="plate">%s</b>' % fmt_post_date(p.get('date', '')),
             up='../', h='h2', offsite=False)
        for p in sorted(posts, key=lambda p: p.get('date', ''), reverse=True))
    body = label('Blog') + '<section class="wrap list" id="list">\n<div class="tiles rows posts">\n%s</div>\n</section>\n' % (
        tiles or '<p>First posts are on the way.</p>')
    return render(base, 'blog/', 'Blog · %s' % SITE_NAME,
                  'Notes from %s — new places, seasonal picks and parent-tested ideas.' % SITE_NAME, body, script=False)


def blog_post_page(base, post):
    # 'seo_title' and 'seo_desc' replace the headline and excerpt in the <head> only.
    title = ('%s · %s' % (post['seo_title'], SITE_NAME) if post.get('seo_title')
             else '%s · %s blog' % (post['title'], SITE_NAME))
    photo = post_photo(post)
    # Body is authored HTML from our own data file, not user input.
    body = ('<div class="post">%s<section class="wrap" id="list"><div class="text">%s<div class="post-body">\n%s\n</div>\n'
            '<p><a class="pill" href="../">All posts</a></p></div></section></div>\n'
            % (label(html.escape(post['title']), fmt_post_date(post.get('date', ''))),
               '<img src="../../%s" alt="" width="800" height="450" />' % photo if photo else '',
               post.get('body', '')))
    return render(base, 'blog/%s/' % post['slug'], title, post.get('seo_desc') or post.get('excerpt', ''),
                  body, script=False)


def contact_page(base):
    body = label('Contact') + '''<section class="wrap" id="list"><div class="text">
<p>SacMoms is a free guide to family outings in Sacramento County. Email
<a href="mailto:hello@sacmoms.com">hello@sacmoms.com</a> &mdash; a person reads it.</p>
<p>Run somewhere listed here? If a detail is wrong, or you would like to be added, send it over.</p>
</div></section>
'''
    return render(base, 'contact/', 'Contact SacMoms',
                  'Get in touch with SacMoms — corrections to a listing, adding your venue, or partnering with us.',
                  body, script=False)


def city_page(town, places, events, dated, base):
    slug, name = slugify(town['name']), html.escape(town['name'])
    local, nearby = pick_places(town, places, CITY_TOTAL)
    listed = local + nearby
    week = next_days(CITY_DAYS)
    days = town_days(town, events, dated, next_days(CITY_DAYS + SPARE_DAYS))
    coming = group_seasonal([e for e in dated if e['region'] == town['region']
                             and e.get('seasonal') and e['date'] >= week[0]], town)

    title = 'Things to Do with Kids in %s · %s' % (town['name'], SITE_NAME)
    desc = 'Things to do with kids in %s: ' % town['name']
    if local:
        desc += '%s, ' % html.unescape(name_list(local))
    desc += 'the closest places nearby, and kids\' events by day.'

    body = label(name, before='Where to take the kids in')
    body += '<section id="week">\n' + day_strip([d for d, _ in days])
    body += '<div class="wrap wait">\n%s<div id="events">\n%s</div>\n' % (
        FILTER_BAR, day_sections(days, town, '../'))
    body += '<div class="pills"><a class="pill" href="calendar/">Full calendar</a></div>\n</div>\n</section>\n'
    body += '<!-- ad slot: below the fold, above the answer -->\n'
    if coming:
        body += seasonal_section_html(coming)
    body += ('<section class="wrap list wait" id="list">\n<div class="bar"><button class="pill round needs-js" type="button" '
             'data-sheet aria-haspopup="dialog" aria-label="Filter">%s</button></div>\n%s'
             % (icon('i-filter'), place_groups(town, local, nearby, '../', 'Places', 'tiles small')))
    body += ('<p class="none" id="none" hidden>No places match.</p>\n'
             '<div class="pills">%s<a class="pill" href="../places/">See all places</a></div>\n</section>\n'
             % variant_links(town, places, [f['slug'] for f in FILTER_PAGES], '', ' class="pill"'))
    body += read('templates/tips.html')

    ev = [e for e in events if e['region'] == town['region']]
    ev += [e for e in dated if e['region'] == town['region'] and e['date'] in week]
    out = render(base, slug + '/', title, desc, body, first_photo(listed), town_attrs(town),
                 dialogs=filter_sheet(),
                 after=events_jsonld(ev, town, set(week)) + places_jsonld([p for _, p in listed]))
    check_app_contract(out, slug)
    return slug, out


def carousel_slides(dated):
    """Homepage picks from data/carousel.json, dated from the events themselves.

    A slide names an event; its dates come from that event's remaining sessions.
    When none are left (or it sells out) the slide goes with it, so there is no
    second copy of a date to forget about."""
    slides = []
    for c in load('carousel.json'):
        dates = sorted(e['date'] for e in dated
                       if e.get('seasonal') and e.get('group') == c['group']
                       and e['title'] == c['title'] and e['date'] >= today_iso())
        if dates:
            slides.append(dict(c, ends=dates[-1], when=short_range(dates)))
        else:
            print('carousel: no slide for %r: over, unavailable, or the title does not match its event' % c['title'])
    return slides


def home_tiles(days, slides):
    """This week's events, then the picks after it, soonest first. One tile per
    title and one per venue. Library sessions are left to the city pages: every
    weekday has several. Each tile opens its details on the Sacramento page."""
    out, seen = '', set()
    for d, on in days:
        weekday = WEEKDAYS[datetime.date.fromisoformat(d).weekday()][:3]
        for e in sorted(on, key=lambda e: e.get('time') or '99:99'):
            venue, city = e.get('venue', ''), e.get('city', '')
            if is_library(e) or seen & {e['title'], venue}:
                continue
            seen |= {e['title'], venue}
            out += tile(html.escape(e['title']), 'sacramento/#event=' + e['id'],
                        [html.escape(venue if city in venue else '%s, %s' % (venue, city))],
                        e['photo'], 'i-spark',
                        '<b class="plate">%s</b>' % (weekday + ' ' + clock(e['time']) if e.get('time') else weekday),
                        attrs=data_attrs(ends=d, t=start_end(e)), offsite=False)
    for s in slides:
        if s['title'] not in seen:
            out += tile(html.escape(s.get('label', s['title'])), 'sacramento/#' + s['group'], [html.escape(s['venue'])],
                        photo_for(s['group']), 'i-spark', '<b class="plate">%s</b>' % s['when'],
                        attrs=data_attrs(ends=s['ends']), alt=s['alt'], offsite=False)
    return out


HOME_KINDS = (('Indoors', 'places/#list?env=indoor', 'enchanted-natomas'),
              ('Outdoors', 'places/#list?env=outdoor', 'george-park'),
              ('Free', 'places/#list?free=1', 'derr-okamoto-community-park'),
              ('Rainy day', 'blog/rainy-day-indoor-museums/', 'smud-museum-of-science-and-curiosity'))


def root_page(towns, places, days, slides, base):
    # Count only places within reach of a city that has a page. Using
    # len(places) advertised the whole file, including Bay Area places that
    # FOCUS_REGION means no page lists -- a number nothing on the site backs up.
    listed = {p['name'] for p in places for t in towns
              if miles(t['lat'], t['lon'], p['lat'], p['lon']) <= LIST_MILES}
    names = [t['name'] for t in towns]
    title = 'Things to Do with Kids in %s · %s' % (FOCUS_LABEL, SITE_NAME)
    desc = ('%d places to take kids, plus kids\' events by day, indoor spots and free outings for %s and %s.'
            % (len(listed), ', '.join(names[:-1]), names[-1]))

    body = label(FOCUS_LABEL, before='Where to take the kids in')
    body += hill('<p>Today near</p>' + ''.join(
        '<a href="%s/">%s</a>' % (slugify(n), html.escape(n))
        for n in sorted(names, key=lambda n: (n != 'Sacramento', len(n)))), 'Cities')
    whats_on = home_tiles(days, slides)
    if whats_on:
        body += ('<section class="wrap list wait" id="list">\n<section class="group"><h2>What&rsquo;s on</h2>\n'
                 '<div class="tiles">\n%s</div></section>\n</section>\n' % whats_on)
    body += '<section class="wrap">\n<div class="head"><h2>Places</h2><a class="pill" href="places/">All %d places</a></div>\n' % len(listed)
    body += '<div class="tiles kinds">\n%s</div>\n</section>\n' % ''.join(
        tile(name, href, photo=photo_for(photo), offsite=False) for name, href, photo in HOME_KINDS)
    body += '<section class="wrap">\n<h2 class="head">By city</h2>\n<ul class="cities">\n'
    for n in towns:
        s, name = slugify(n['name']), html.escape(n['name'])
        body += '<li><a href="%s/">%s</a><a href="%s/calendar/" aria-label="Events for kids in %s">Events</a>%s</li>\n' % (
            s, name, s, name, variant_links(n, places, ('indoor', 'free'), s + '/'))
    body += '</ul>\n</section>\n'

    # Organization logo structured data, so Google can render the logo in search.
    after = '''<script type="application/ld+json">
{"@context": "https://schema.org", "@type": "Organization",
 "name": "SacMoms", "url": "%s",
 "logo": "%sassets/logo.png"}
</script>
''' % (base, base)
    return render(base, '', title, desc, body, 'assets/logo.png', after=after)


def page_problems(rel, text):
    """Regressions that have shipped before, looked for in the finished HTML."""
    bad = []
    # Not the tiles' own ids (event=..., place=...): a repeat there does no harm.
    ids = re.findall(r'\sid="([^"=]+)"', re.sub(r'(?s)<script.*?</script>', '', text))
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        bad.append('%s: id="%s" appears %d times' % (rel, i, ids.count(i)))
    for ends in re.findall(r'data-ends="([^"]+)"', text):
        if ends < today_iso():
            bad.append('%s: lists something that ended %s' % (rel, ends))
    listed = [{'title': html.unescape(t)} for t in
              re.findall(r'<article class="tile" id="event=[^\n]*?<h3><a [^>]*>(.*?)</a>', text)]
    for block in re.findall(r'(?s)<script type="application/ld\+json">\n(\[.*?\])\n</script>', text):
        listed += [{'title': e['name'], 'blurb': e.get('description')}
                   for e in json.loads(block) if e.get('@type') == 'Event']
    for e in listed:
        why = unavailable(e)
        if why:
            bad.append('%s: lists %r as an event (%s)' % (rel, e['title'], why))
    if 'id="clTotal"' in text:
        n = text.count('<article class="class-card"')
        if text.count('>%s</span>' % class_count(n)) != 1 or 'all %s<' % class_count(n) not in text:
            bad.append('%s: printed class count does not match its %d cards' % (rel, n))
    return bad


def check_output(urls):
    """Abort if a generated page has a known regression. The nightly job is
    set -e, so an abort here means nothing is pushed."""
    bad = []
    for u in urls:
        rel = u[len(BASE_URL):] + 'index.html'
        bad += page_problems(rel, read(rel))
    sac = read('sacramento/index.html')
    for g in re.findall(r'href="sacramento/#([^"]+)"', read('index.html')):
        if 'id="%s"' % g not in sac:
            bad.append('index.html: slide links to missing sacramento/#%s' % g)
    if not re.search(r'\.post-body a\b[^{}]*\{[^}]*text-decoration:\s*underline', read('assets/style.css')):
        bad.append('assets/style.css: links in blog posts are not underlined')
    if bad:
        raise SystemExit('build aborted:\n  ' + '\n  '.join(bad))


def write_page(path, text, mark=True):
    """Write <path>/index.html, marking the directory as generated so that a
    later build may remove it."""
    d = os.path.join(ROOT, path)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(text)
    if mark:
        with open(os.path.join(d, '.generated'), 'w') as f:
            f.write('written by build.py\n')


def main():
    check_js_scope_contract()
    places = load('places.json')
    events = public(load('events.json'))
    # Dated events come from per-source refresh scripts, one file per source
    # so a broken scraper can never wipe another source's data. Each entry
    # carries its own region; city_page filters on it.
    # dated_events_curated.json holds hand-added one-offs (not scraper-owned).
    dated = []
    seen_dated = set()
    for f in ('dated_events_sac.json', 'dated_events_marin.json',
              'dated_events_curated.json', 'dated_events_zoo.json',
              'dated_events_fairytale.json', 'dated_events_effieyeaw.json',
              'dated_events_mosac.json', 'dated_events_cosumnes.json'):
        try:
            entries = public(load(f))
        except FileNotFoundError:
            continue  # first run before any refresh; weekly events still render
        for e in entries:
            # The same event can land in two source files (e.g. a hand-added
            # entry duplicating a scraper-owned one). Drop exact dupes loudly
            # so the nightly log shows it. The key deliberately includes time
            # and venue: two "Family Storytime" sessions on the same date at
            # the same library, or two showtimes of one theater show, are
            # different events, not dupes.
            def _norm(s):
                return re.sub(r'\s+', ' ', (s or '').strip().lower())
            key = (e.get('date'), _norm(e.get('time')),
                   _norm(e.get('title')), _norm(e.get('venue')))
            # A copy marked full must get through, so it can take the others with it.
            if key in seen_dated and not e.get('unavailable'):
                print('dated-dedup: dropped duplicate %r on %s at %r from %s' % (
                    e.get('title'), e.get('date'), e.get('venue'), f))
                continue
            seen_dated.add(key)
            dated.append(e)
    dated = drop_unavailable(dated)
    # A weekly program that is out of season has nothing to show.
    soon = [datetime.date.fromisoformat(d) for d in next_days(CAL_DAYS)]
    events = [e for e in drop_unavailable(events) if any(
        weekly_runs(dict(e, skip=()), d) for d in soon)]
    base = BASE_URL

    # remove previously generated city directories that no longer qualify
    valid = {slugify(t['name']) for t in TOWNS}
    for entry in os.listdir(ROOT):
        p = os.path.join(ROOT, entry)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, '.generated')) and entry not in valid:
            shutil.rmtree(p)

    variants = []
    for t in TOWNS:
        slug, page = city_page(t, places, events, dated, base)
        write_page(slug, page)
        write_page(slug + '/calendar', calendar_page(t, places, events, dated, base), mark=False)
        for fp in FILTER_PAGES:
            page = filter_page(t, places, fp, base)
            if page:
                write_page('%s/%s' % (slug, fp['slug']), page, mark=False)
                variants.append((slug, fp['slug']))

    # The homepage deep-links into the Sacramento page.
    hub = next(t for t in TOWNS if t['name'] == 'Sacramento')
    write_page('', root_page(TOWNS, places, town_days(hub, events, dated, next_days(CITY_DAYS)),
                             carousel_slides(dated), base), mark=False)

    write_page('classes', classes_page(base))
    write_page('contact', contact_page(base))
    # places.json still carries Bay Area entries from the earlier scope.
    all_places = places_page(base, [p for p in places if not FOCUS_REGION or p['region'] == FOCUS_REGION])
    if all_places:
        write_page('places', all_places)

    try:
        posts = load('blog_posts.json')
    except FileNotFoundError:
        posts = []
    write_page('blog', blog_index_page(base, posts))
    for post in posts:
        write_page('blog/' + post['slug'], blog_post_page(base, post))

    # sitemap, so the city pages are actually discoverable
    slugs = [slugify(t['name']) for t in TOWNS]
    paths = [''] + [s + '/' for s in slugs] + [s + '/calendar/' for s in slugs]
    paths += ['%s/%s/' % (s, fp['slug']) for fp in FILTER_PAGES for s in slugs if (s, fp['slug']) in variants]
    paths += ['classes/'] + (['places/'] if all_places else []) + ['blog/']
    paths += ['blog/%s/' % post['slug'] for post in posts]
    urls = [base + p for p in paths]
    with open(os.path.join(ROOT, 'sitemap.xml'), 'w', encoding='utf-8') as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + ''.join('  <url><loc>%s</loc></url>\n' % u for u in urls) + '</urlset>\n')
    with open(os.path.join(ROOT, 'robots.txt'), 'w', encoding='utf-8') as f:
        f.write('User-agent: *\nAllow: /\nSitemap: %ssitemap.xml\n' % base)

    check_output(urls)
    print('built %d city pages' % len(TOWNS))
    if SKIPPED_TOWNS:
        print('skipped (fewer than %d places within %d mi):' % (MIN_PLACES, MAX_MILES))
        for name, n in SKIPPED_TOWNS:
            print('   %-14s %d' % (name, n))


if __name__ == '__main__':
    main()
