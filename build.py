#!/usr/bin/env python3
"""
Generate the site: one page per city, plus a root city picker.

    python3 build.py

Reads data/*.json and templates/*, writes index.html and <city-slug>/index.html.
Everything it writes is committed, so GitHub Pages still serves plain static
files with no build running anywhere.

Why a build step at all: a city page needs its places sorted by distance from
that city. Doing it here rather than in the browser means each page ships
genuinely different, crawlable content and still works with JavaScript off.
"""

import json, math, os, re, shutil, html, datetime, hashlib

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
# deploy and dated events silently stop rendering.
APP_JS_V = _asset_v('assets/app.js')
CAL_JS_V = _asset_v('assets/calendar.js')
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

# How many days the calendar page writes out as HTML.
CAL_DAYS = 14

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
    return ('%.1f' % d) if d < 10 else str(int(round(d)))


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


REGIONS = {'sf': 'San Francisco', 'marin': 'Marin & North Bay', 'east': 'East Bay',
           'peninsula': 'Peninsula', 'south': 'South Bay', 'sac': 'Sacramento area'}

SEASONAL_CONFIG = {
    'halloween': {
        'icon': 'i-pumpkin',
        'title': 'Halloween',
        'sub': 'Pumpkin patches, haunted trails &amp; more near %s',
    },
    'fall': {
        'icon': 'i-park',
        'title': 'Fall',
        'sub': 'Fall fun near %s',
    },
    'winter': {
        'icon': 'i-craft',
        'title': 'Winter',
        'sub': 'Winter events near %s',
    },
    'spring': {
        'icon': 'i-park',
        'title': 'Spring',
        'sub': 'Spring events near %s',
    },
    'summer': {
        'icon': 'i-wave',
        'title': 'Summer',
        'sub': 'Summer events near %s',
    },
}

# Holidays keep the label they were given; plain seasons are read off the date,
# because a hand-typed 'fall' stayed on the page into January.
HOLIDAYS = {'halloween'}


def season_for(e):
    if e.get('seasonal') in HOLIDAYS:
        return e['seasonal']
    return ('winter', 'spring', 'summer', 'fall')[int(e['date'][5:7]) % 12 // 3]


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
    """Does weekly event e happen on date d? Mirrored by runsOn() in the JS.

    'months' limits a program to part of the year; 'skip' lists dates the venue
    says it is closed."""
    return (d.weekday() == (e['day'] - 1) % 7
            and d.month in e.get('months', range(1, 13))
            and str(d) not in e.get('skip', ()))

GROUPS = [('sf', 'San Francisco'), ('marin', 'Marin & North Bay'), ('east', 'East Bay'),
          ('peninsula', 'Peninsula'), ('south', 'South Bay'), ('sac', 'Sacramento area')]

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

PHOTO_DIR = os.path.join(ROOT, 'assets', 'photos')


def photo_for(slug):
    p = os.path.join(PHOTO_DIR, '%s.webp' % slug)
    return 'assets/photos/%s.webp' % slug if os.path.exists(p) else None


# Extra photos for a seasonal group's detail popup, keyed by group. Only the
# main photo (photo_for) shows on the card itself; these appear as thumbnails
# in the popup, tap one to swap the big photo. Paths are site-root relative.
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
    """Photo path for a calendar event, resolved from its venue.

    Returns the site-root-relative path (assets/photos/....webp) or None.
    Library branches use their own building photo (<venue-slug>.webp),
    falling back to the Central Library photo; drop a <venue-slug>.webp
    into assets/photos to cover any other venue."""
    slug = VENUE_PHOTO_ALIASES.get(slugify(venue or ''), slugify(venue or ''))
    ph = photo_for(slug)
    if ph:
        return ph
    if 'library' in (venue or '').lower():
        return photo_for('sacramento-public-library')
    return None


SPRITE = read('templates/sprite.svg')
TIPS = read('templates/tips.html')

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
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Baloo+2:wght@500;600&family=Nunito:wght@400;600&display=swap" media="print" onload="this.media='all'" />
<noscript><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Baloo+2:wght@500;600&family=Nunito:wght@400;600&display=swap" /></noscript>
<link rel="stylesheet" href="{up}assets/style.css?v=__STYLE_V__" />
<script>document.documentElement.className += ' js';</script>
</head>
<body>

<a class="skip" href="#list">Skip to places</a>

''' + SPRITE + '''

<header class="site-header">
  <div class="wrap header-inner">
    <a class="brand" href="{up}">
      <img class="brand-logo" src="{up}assets/logo-lockup.png" width="640" height="230"
           alt="''' + SITE_NAME + '''" />
      <small class="brand-tag">Where to take the kids</small>
    </a>
    <nav class="nav">{nav}</nav>
  </div>
</header>
'''

# Bake the CSS content hash into the template once: every page served after a
# style.css change points at a new URL, so no browser keeps the old stylesheet.
HEAD = HEAD.replace('__STYLE_V__', STYLE_V)


def nav_drop(up):
    """Header dropdown: Places / Classes / Blog. `up` is the relative path
    prefix back to the site root for the page being rendered."""
    return (
        '<div class="nav-drop">'
        '<button class="nav-drop-btn" type="button" aria-haspopup="true" '
        'aria-expanded="false">Explore <span class="caret" aria-hidden="true">'
        '&#9662;</span></button>'
        '<div class="nav-menu" role="menu">'
        '<a href="%splaces/" role="menuitem">Places</a>'
        '<a href="%sclasses/" role="menuitem">Classes</a>'
        '<a href="%sblog/" role="menuitem">Blog</a>'
        '</div></div>' % (up, up, up))


NAV_DROP_JS = '''
<script>
(function () {
  var drops = document.querySelectorAll('.nav-drop');
  function closeAll() {
    drops.forEach(function (d) {
      d.classList.remove('open');
      d.querySelector('.nav-drop-btn').setAttribute('aria-expanded', 'false');
    });
  }
  drops.forEach(function (drop) {
    var btn = drop.querySelector('.nav-drop-btn');
    btn.addEventListener('click', function (e) {
      e.stopPropagation();
      var wasOpen = drop.classList.contains('open');
      closeAll();
      if (!wasOpen) {
        drop.classList.add('open');
        btn.setAttribute('aria-expanded', 'true');
      }
    });
  });
  document.addEventListener('click', closeAll);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeAll();
  });
})();
</script>
'''

FOOT = '''
<footer class="site-footer">
  <div class="wrap footer-inner">
    <p class="footer-contact"><a href="mailto:hello@sacmoms.com">Contact us</a>
      &mdash; event tips and corrections welcome.</p>
    <p class="footer-copy">&copy; 2026 ''' + SITE_NAME + '''</p>
  </div>
</footer>
''' + NAV_DROP_JS + '''
<!-- Cloudflare Web Analytics --><script type='module' src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "96be0c24d1da427b89065462a3b5fc07"}'></script><!-- End Cloudflare Web Analytics -->
</body>
</html>
'''


SPEC_ROWS = (('price', 'Price'), ('toddler', 'Toddlers'),
             ('restrooms', 'Restrooms'), ('shade', 'Shade'),
             ('parking', 'Parking'), ('visit', 'Typical visit'))


def spec_html(p):
    """Structured facts lifted out of the prose, so cards compare at a glance.

    Only rows with a sourced value render -- a missing fact is omitted, never
    invented. Values come from data/places.json 'spec', extracted from each
    place's own description or its official site.
    """
    spec = p.get('spec') or {}
    rows = ''.join(
        '<div class="spec-row"><dt>%s</dt><dd>%s</dd></div>' % (label, html.escape(spec[k]))
        for k, label in SPEC_ROWS if spec.get(k))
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


def place_groups(town, local, nearby, up):
    """The 'In Elk Grove' and 'Near Elk Grove' card grids."""
    out = ''
    for heading, group in (('In', local), ('Near', nearby)):
        if group:
            out += ('\n      <div class="place-group">\n        <h2>%s %s</h2>\n'
                    '        <div class="cards">%s</div>\n      </div>'
                    % (heading, html.escape(town['name']),
                       ''.join(place_card(p, d, up=up, eager=up == '../../' and not out and i == 0)
                               for i, (d, p) in enumerate(group))))
    return out


def name_list(group, n=2):
    """'A, B and 9 more' from a list of (miles, place). Names are HTML already."""
    names = [p['name'] for _, p in group]
    if len(names) > n + 1:
        names = names[:n] + ['%d more' % (len(names) - n)]
    return ' and '.join(filter(None, [', '.join(names[:-1]), names[-1]]))


def variant_links(town, places, slugs, up):
    """Links to this city's indoor/outdoor/free pages, skipping any not built."""
    return ['<a href="%s%s/">%s near %s</a>' % (up, fp['slug'], fp['link'], html.escape(town['name']))
            for fp in FILTER_PAGES
            if fp['slug'] in slugs and any(pick_places(town, places, VARIANT_TOTAL, fp['filter']))]


def place_card(p, dist=None, up='../', eager=False):
    meta = ''
    if dist is not None:
        meta += '<li class="m-dist">%s mi</li>' % show_miles(dist)
    if not FOCUS_REGION:
        meta += '<li class="m-region">%s</li>' % REGIONS.get(p['region'], p['region'])
    meta += '<li class="m-age">%s</li><li class="m-env">%s</li>' % (p['ages'], p['envlabel'])
    photo = photo_for(slugify(p['name']))
    if photo:
        media = ('<div class="card-media"><img class="card-img" src="%s%s" alt="" '
                 'width="400" height="225"%s></div>'
                 % (up, photo, '' if eager else ' loading="lazy"'))
    else:
        # Same fixed-aspect slot as a photo, so cards without one keep the
        # same rhythm instead of collapsing the layout.
        media = ('<div class="card-media card-media-empty" aria-hidden="true">'
                 '<svg width="44" height="44"><use href="#%s"/></svg></div>' % p['icon'])
    fresh = ''
    if (p.get('status') or '').lower() == 'open' and p.get('last_checked'):
        fresh = ('<p class="fresh"><span class="fresh-dot" aria-hidden="true"></span>'
                 'Open &middot; Last checked %s</p>' % fmt_checked(p['last_checked']))
    elif (p.get('status') or '').lower() == 'closed' and p.get('reopens', '') > today_iso():
        fresh = ('<p class="fresh fresh-closed"><span class="fresh-dot" aria-hidden="true"></span>'
                 'Closed for the season &middot; %s &middot; Last checked %s</p>'
                 % (html.escape(p.get('reopens_label') or 'reopens ' + fmt_checked(p['reopens'])),
                    fmt_checked(p['last_checked'])))
    # A dated notice (a closure, holiday hours) removes itself once it is over.
    notice = p.get('notice') or {}
    if notice.get('until', '') >= today_iso():
        fresh += '<p class="fresh-notice">%s</p>' % html.escape(notice['text'])
    # Directions goes to Google Maps; hours and tickets live on the venue's
    # own site, so that link is separate instead of pretending Maps has them.
    acts = ['<a class="map" href="https://www.google.com/maps/search/?api=1&query=%s" '
            'target="_blank" rel="noopener">Directions</a>' % p['mapq']]
    if p.get('url'):
        acts.append('<a class="offsite" href="%s" target="_blank" rel="noopener">'
                    'Official site</a>' % html.escape(p['url']))
    tickets = (p.get('spec') or {}).get('tickets_url')
    if tickets:
        acts.append('<a class="tickets" href="%s" target="_blank" rel="noopener">'
                    'Tickets</a>' % html.escape(tickets))
    actions = '<div class="card-acts">%s</div>' % ''.join(acts)
    return '''
        <article class="card{imgcls}" data-cat="{cat}" data-age="{age}" data-region="{region}" data-env="{env}"{dattr} data-lat="{lat}" data-lon="{lon}">
          {media}
          <div class="card-top">
            <span class="ico" aria-hidden="true"><svg width="20" height="20"><use href="#{icon}"/></svg></span>
            <div><h3>{name}</h3><p class="en">{where}</p></div>
          </div>
          <p class="desc">{desc}</p>
          <ul class="meta">{meta}</ul>
          {spechtml}
          {fresh}
          <p class="note"><b>Before you go</b> {note}</p>
          {actions}
        </article>
'''.format(dattr=('' if dist is None else ' data-dist="%.1f"' % dist),
           meta=meta, media=media, spechtml=spec_html(p), actions=actions,
           imgcls=' has-img' if photo else '', fresh=fresh, **p)


FILTERS = '''
      <div class="filters" role="group" aria-label="Filter places">
        <p class="filters-title">Filter places</p>
        <div class="filter-row">
          <span class="filter-label">Age</span>
          <div class="chips" data-group="age">
            <button class="chip is-on" data-v="all">Any age</button>
            <button class="chip" data-v="0-2">Under 3</button>
            <button class="chip" data-v="3-5">3&ndash;5</button>
            <button class="chip" data-v="6-9">6&ndash;9</button>
            <button class="chip" data-v="10+">10 and up</button>
          </div>
        </div>
        <div class="filter-row">
          <span class="filter-label">Weather</span>
          <div class="chips" data-group="env">
            <button class="chip is-on" data-v="all">Either</button>
            <button class="chip" data-v="indoor">Mostly indoors</button>
            <button class="chip" data-v="outdoor">Mostly outdoors</button>
          </div>
        </div>
        <div class="filter-foot">
          <p class="filter-count" id="count" aria-live="polite"></p>
          <button class="reset" id="reset" hidden>Clear all</button>
        </div>
      </div>
'''

# Events get their own filter set in the week section: the place filters above
# deliberately do not touch events, and these do not touch places. Each group
# is labelled so the scope is obvious.
EV_FILTERS = '''
      <div class="ev-filters" role="group" aria-label="Filter events">
        <div class="filter-row">
          <span class="filter-label">Age</span>
          <div class="chips" data-egroup="age">
            <button class="chip is-on" data-v="all">Any age</button>
            <button class="chip" data-v="0-2">Under 3</button>
            <button class="chip" data-v="3-5">3&ndash;5</button>
            <button class="chip" data-v="6-9">6&ndash;9</button>
            <button class="chip" data-v="10+">10 and up</button>
          </div>
        </div>
        <div class="filter-row">
          <span class="filter-label">Setting</span>
          <div class="chips" data-egroup="env">
            <button class="chip is-on" data-v="all">Either</button>
            <button class="chip" data-v="indoor">Indoors</button>
            <button class="chip" data-v="outdoor">Outdoors</button>
          </div>
        </div>
        <div class="filter-row">
          <span class="filter-label">Distance</span>
          <div class="chips" data-egroup="dist">
            <button class="chip is-on" data-v="all">Any distance</button>
            <button class="chip" data-v="5">Within 5 mi</button>
            <button class="chip" data-v="10">Within 10 mi</button>
            <button class="chip" data-v="20">Within 20 mi</button>
          </div>
        </div>
        <p class="filter-count" id="evCount" aria-live="polite"></p>
      </div>
'''

# Display age strings on events -> the same tag vocabulary the place filters
# use, so "Under 3" means the same thing in both sections. Unknown maps to
# every tag: an event is never hidden for an age we have no data about.
EVENT_AGE_TAGS = {
    'Ages 0–5': '0-2 3-5',
    'Babies 0–18 mo': '0-2',
    'All ages': '0-2 3-5 6-9 10+',
    'Under 6': '0-2 3-5',
    'Under 8': '0-2 3-5 6-9',
    '24 months & under': '0-2',
    'Ages 5+': '3-5 6-9 10+',
}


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


def group_seasonal(events, town):
    from collections import OrderedDict
    groups = OrderedDict()
    for e in events:
        key = e.get('group', e['title'])
        groups.setdefault(key, []).append(e)
    result = []
    for gkey, entries in groups.items():
        entries.sort(key=lambda e: e['date'])
        first = entries[0]
        dates = [e['date'] for e in entries]
        g = {
            'group_key': gkey,
            'title': first['title'],
            'venue': first.get('venue', ''),
            'city': first.get('city', ''),
            'ages': first.get('ages', 'All ages'),
            'blurb': first.get('blurb', ''),
            'details': first.get('details', ''),
            'source': first.get('source', ''),
            'time': first.get('time', ''),
            'until': first.get('until', ''),
            'seasonal': season_for(first),
            'dates': dates,
            'date_label': format_date_range(dates),
        }
        lat = first.get('lat')
        lon = first.get('lon')
        vc = VENUES.get('%s|%s' % (g['venue'], g['city']))
        if vc:
            lat, lon = vc
        if lat is not None and lon is not None:
            g['dist'] = round(miles(town['lat'], town['lon'], lat, lon), 1)
            g['lat'], g['lon'] = lat, lon
        result.append(g)
    result.sort(key=lambda g: (g.get('dist') is None, g.get('dist', 0)))
    result = [g for g in result if g.get('dist') is not None and g['dist'] <= LIST_MILES]
    return result


def seasonal_section_html(groups, town_name):
    by_season = {}
    for g in groups:
        by_season.setdefault(g['seasonal'], []).append(g)
    # One anchor around every season: two seasons at once used to emit the id twice.
    out = '\n  <div id="seasonal">'
    for season, items in by_season.items():
        cfg = SEASONAL_CONFIG.get(season, {
            'icon': 'i-park', 'title': season.title(),
            'sub': 'Special events near %s',
        })
        out += '''
  <section class="seasonal seasonal-%s">
    <div class="wrap">
      <div class="section-head seasonal-head">
        <h2><svg class="seasonal-icon" width="28" height="28"><use href="#%s"/></svg> %s</h2>
        <p class="section-sub">%s</p>
      </div>
      <div class="seasonal-grid">
''' % (html.escape(season), cfg['icon'], html.escape(cfg['title']),
       cfg['sub'] % html.escape(town_name))
        for g in items:
            when = g['date_label']
            if g['time']:
                t = g['time'].split(':')
                h, m = int(t[0]), t[1]
                ap = 'pm' if h >= 12 else 'am'
                h = h % 12 or 12
                start = '%d %s' % (h, ap) if m == '00' else '%d:%s %s' % (h, m, ap)
                if g.get('until'):
                    u = g['until'].split(':')
                    uh, um = int(u[0]), u[1]
                    uap = 'pm' if uh >= 12 else 'am'
                    uh = uh % 12 or 12
                    end = '%d %s' % (uh, uap) if um == '00' else '%d:%s %s' % (uh, um, uap)
                    when += ' &middot; %s &ndash; %s' % (start, end)
                else:
                    when += ' &middot; %s' % start
            dist_chip = ''
            geo_attr = ''
            if 'dist' in g:
                dist_chip = '<span class="ev-tag ev-dist">%s mi</span>' % show_miles(g['dist'])
                # app.js re-ranks these against a user zip/geolocation, exactly as it
                # does place cards; without the coords the chip would stay frozen at
                # the build-time distance from the town.
                geo_attr = ' data-dist="%s" data-lat="%s" data-lon="%s"' % (
                    g['dist'], g['lat'], g['lon'])
            group_key = g.get('group_key', slugify(g['title']))
            sc_photo = photo_for(group_key)
            if sc_photo:
                sc_img = ('<div class="sc-media"><img class="sc-img" src="../%s" alt="" '
                          'width="400" height="225" loading="lazy"></div>' % sc_photo)
            else:
                sc_img = ('<div class="sc-media sc-media-empty" aria-hidden="true">'
                          '<svg width="44" height="44"><use href="#%s"/></svg></div>' % cfg['icon'])
            # The banner links straight here (sacramento/#<group_key>), and the
            # popup reads the card's own markup, so the id, gallery and fuller
            # details all ride on the article itself.
            gallery = SEASONAL_GALLERY.get(group_key, [])
            gallery_attr = (' data-gallery="%s"' % ','.join('../' + p for p in gallery)) if gallery else ''
            details_html = ('<p class="sc-details" hidden>%s</p>' % html.escape(g['details'])) if g.get('details') else ''
            out += '''        <article class="seasonal-card%s"%s id="%s" data-ends="%s"%s>
          %s
          <h3>%s</h3>
          <p class="sc-when">%s</p>
          <p class="sc-where">%s, %s</p>
          <p class="sc-blurb">%s</p>%s
          <div class="sc-foot">
            %s
            <span class="ev-tag">%s</span>
            <a class="map" href="https://www.google.com/maps/search/?api=1&amp;query=%s" target="_blank" rel="noopener">Directions</a>
            %s
          </div>
        </article>
''' % (' has-img' if sc_photo else '', geo_attr, html.escape(group_key), g['dates'][-1], gallery_attr,
       sc_img,
       html.escape(g['title']), when,
       html.escape(g['venue']), html.escape(g['city']),
       html.escape(g['blurb']), details_html,
       dist_chip, html.escape(g['ages']),
       html.escape(g['venue'] + ' ' + g['city']),
       '<a class="ev-src" href="%s" target="_blank" rel="noopener">Official site</a>' % html.escape(g['source']) if g.get('source') else '')
        out += '''      </div>
    </div>
  </section>
'''
    return out + '  </div>\n'


def check_app_contract(page_html, slug):
    """Fail the build if app.js reaches for an element the page does not emit.

    app.js is only loaded on city pages, so every getElementById() in it must
    resolve here. This exists because the two drifted once: a stale build.py was
    committed over a newer one, which dropped the <dialog> markup while leaving
    assets/ untouched. The Details button still rendered, app.js still looked up
    #evDialog, the null guard returned early, and clicking a card silently did
    nothing on the live site. Nothing failed -- it just quietly stopped working.
    """
    needed = set(re.findall(r"getElementById\('([A-Za-z0-9_-]+)'\)", read('assets/app.js')))
    missing = sorted(i for i in needed if ('id="%s"' % i) not in page_html)
    if missing:
        raise SystemExit(
            'build aborted: %s/ is missing element id(s) %s that assets/app.js '
            'looks up. The page template and the script have drifted apart.'
            % (slug, ', '.join(missing)))


def check_js_scope_contract():
    """Fail the build if an app.js IIFE references another IIFE's privates.

    assets/app.js is two IIFEs that may only share state through
    window._sacmoms. This exists because the event-filter persistence patch
    once put `estate` in the week IIFE while filterQuery() in the places IIFE
    read it: a ReferenceError that syncHash()'s try/catch swallowed (so filter
    hashes were silently never written) and that killed openDetail() uncaught
    (so no Details dialog opened and no #event= hash appeared). The script
    looked fine and unit tests passed -- the bug only existed across the IIFE
    boundary, which nothing checked. This check closes that hole.
    """
    src = read('assets/app.js')
    # strip strings, regex literals, then comments
    src = re.sub(r"'(?:[^'\\\n]|\\.)*'", "''", src)
    src = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', src)
    src = re.sub(r'`(?:[^`\\]|\\.)*`', '``', src)
    src = re.sub(r'([=(:,!&|?]\s*|return\s+)/((?![/*])(?:[^/\\\n\[]|\\.|\[[^\]\n]*\])+/[gimsuy]*)',
                 r"\1''", src)
    src = re.sub(r'/\*[\s\S]*?\*/', ' ', src)
    src = re.sub(r'//[^\n]*', ' ', src)
    iifes, idx = [], 0
    while True:
        s = src.find('(function () {', idx)
        if s == -1:
            break
        e = src.find('})();', s)
        if e == -1:
            break
        iifes.append(src[s:e])
        idx = e + 5
    keywords = set('break case catch class const continue debugger default delete do else '
                   'export extends finally for function if import in instanceof new return super '
                   'switch this throw try typeof var void while with yield let static'.split())
    literals = {'true', 'false', 'null', 'undefined', 'NaN', 'Infinity'}
    allowed_globals = {'window', 'document', 'navigator', 'location', 'history',
                       'localStorage', 'sessionStorage', 'JSON', 'Math', 'Date',
                       'encodeURIComponent', 'decodeURIComponent', 'encodeURI',
                       'decodeURI', 'parseInt', 'parseFloat', 'isNaN', 'isFinite',
                       'Array', 'Object', 'String', 'Number', 'Boolean', 'RegExp',
                       'Error', 'TypeError', 'RangeError', 'SyntaxError',
                       'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval',
                       'requestAnimationFrame', 'console', 'arguments',
                       'TOWN', 'EVENTS'}  # page-provided, guarded by typeof checks
    bad = []
    for n, body in enumerate(iifes):
        declared = set()
        for m in re.finditer(r'\bvar\s+([^;]+);', body):
            for part in m.group(1).split(','):
                d = re.match(r'\s*([A-Za-z_$][\w$]*)', part)
                if d:
                    declared.add(d.group(1))
        declared.update(re.findall(r'\bfunction\s+([A-Za-z_$][\w$]*)', body))
        for m in re.finditer(r'\bfunction(?:\s+[A-Za-z_$][\w$]*)?\s*\(([^)]*)\)', body):
            for p in m.group(1).split(','):
                p = p.strip()
                if re.fullmatch(r'[A-Za-z_$][\w$]*', p):
                    declared.add(p)
        declared.update(re.findall(r'\bcatch\s*\(\s*([A-Za-z_$][\w$]*)\s*\)', body))
        code = re.sub(r'\.[A-Za-z_$][\w$]*', '', body)          # obj.prop
        code = re.sub(r'([{,]\s*)[A-Za-z_$][\w$]*(?=\s*:)', r'\1', code)  # object keys
        # reRenderEvents is the one sanctioned exception: a window-level bridge
        # the week IIFE sets ("place filters changed, re-render events"), and
        # every use here sits inside `if (typeof reRenderEvents === 'function')`,
        # so the call can never execute while the name is undeclared.
        declared.add('reRenderEvents')
        seen = set()
        for m in re.finditer(r'\b[A-Za-z_$][\w$]*\b', code):
            ident = m.group(0)
            if (ident in seen or ident in keywords or ident in literals
                    or ident in declared or ident in allowed_globals):
                continue
            seen.add(ident)
            bad.append('IIFE-%d references undeclared %r' % (n + 1, ident))
    if bad:
        raise SystemExit(
            'build aborted: assets/app.js crosses its IIFE boundary:\n  ' +
            '\n  '.join(bad) +
            '\nShare state only through window._sacmoms.')


def clock(t):
    h, m = t.split(':')
    return '%d%s %s' % (int(h) % 12 or 12, '' if m == '00' else ':' + m, 'pm' if int(h) >= 12 else 'am')


def events_by_day(ev, dates):
    """[(iso date, events)] for the days that have any, untimed events last."""
    days = []
    for d in dates:
        day = datetime.date.fromisoformat(d)
        on = [e for e in ev if (e['date'] == d if 'date' in e else weekly_runs(e, day))]
        if on:
            days.append((d, sorted(on, key=lambda e: e.get('time') or '99:99')))
    return days


def next_days(n):
    today = datetime.date.fromisoformat(today_iso())
    return [str(today + datetime.timedelta(days=i)) for i in range(n)]


def calendar_list_html(town, days):
    """The day-by-day list. Each day starts with the town's own events, by time,
    then the rest from closest to farthest."""
    out = ''
    for d, on in days:
        day = datetime.date.fromisoformat(d)
        items = ''
        for e in sorted(on, key=lambda e: 0 if e.get('city') == town['name'] else e.get('dist', 99) + 1):
            when = clock(e['time']) if e.get('time') else e.get('timeLabel') or 'Time not confirmed'
            if e.get('time') and e.get('until'):
                when += ' – ' + clock(e['until'])
            ages = e.get('ages', '')
            if re.match(r'\d+-\d', ages):
                ages = 'Ages ' + ages
            facts = ' · '.join(filter(None, [', '.join(filter(None, [e.get('venue'), e.get('city')])), ages, e.get('price'),
                                              '%s mi' % show_miles(e['dist']) if 'dist' in e else '']))
            items += ('          <li><p class="day-when">%s</p><div><h4>%s</h4><p>%s</p>%s</div></li>\n'
                      % (html.escape(when), html.escape(e['title']), html.escape(facts),
                         '<a href="%s" target="_blank" rel="noopener">Official listing</a>'
                         % html.escape(e['source'], quote=True) if e.get('source') else ''))
        out += ('      <section class="day-group" data-date="%s">\n        <h3>%s, %s</h3>\n'
                '        <ul>\n%s        </ul>\n      </section>\n'
                % (d, ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday',
                       'Sunday')[day.weekday()], _month_day(day), items))
    return out or '      <p class="empty">Nothing listed for these two weeks yet.</p>\n'


def calendar_page(town, places, events, dated, base):
    slug = slugify(town['name'])
    name = town['name']

    ev = [e for e in events if e['region'] == town['region']]
    ev += [e for e in dated if e['region'] == town['region'] and e['date'] >= today_iso()]

    ranked_ev = []
    for e in ev:
        e = dict(e)
        vc = VENUES.get('%s|%s' % (e.get('venue', ''), e.get('city', '')))
        if vc:
            e['dist'] = round(miles(town['lat'], town['lon'], vc[0], vc[1]), 1)
            e['lat'] = vc[0]
            e['lon'] = vc[1]
        e['age_tags'] = EVENT_AGE_TAGS.get(e.get('ages'), '0-2 3-5 6-9 10+')
        e['env'] = event_env(e)
        ph = event_photo(e.get('venue'))
        e['photo'] = '../../' + ph if ph else None
        ranked_ev.append(e)
    ev = ranked_ev

    dates = next_days(CAL_DAYS)
    days = events_by_day(ev, dates)
    span = format_date_range([dates[0], dates[-1]])
    total = sum(len(on) for _, on in days)
    local = sum(e.get('city') == name for _, on in days for e in on)

    title = "Kids' Events in %s This Week · %s" % (name, SITE_NAME)
    desc = ("Kids' events in and around %s, %s, listed by day with the time, place, ages "
            'and a link to each official listing.' % (name, html.unescape(span)))
    intro = '%d kids&rsquo; events around Sacramento County, %s.' % (total, span)
    if local:
        intro += (' %d %s in %s: each day starts with those, then the closest.'
                  % (local, 'is' if local == 1 else 'are', html.escape(name)))
    else:
        intro += ' None are in %s right now, so each day starts with the closest.' % html.escape(name)

    out = HEAD.format(title=html.escape(title, quote=True), desc=html.escape(desc, quote=True),
                      canonical='%s%s/calendar/' % (base, slug), up='../../',
                      og_image='',
                      nav=nav_drop('../../'))

    out += '''
<main id="top">
  <section class="cal-section">
    <div class="wrap">
      <a class="cal-back" href="../">&larr; Back to %s</a>
      <div class="section-head">
        <h1>Kids&rsquo; events in %s: this week and next</h1>
        <p class="section-sub">%s Tap a date to see what&rsquo;s on, or scroll down for the full list.</p>
      </div>
      <div id="calMonths"></div>
      <div id="calDetail"></div>
    </div>
  </section>
  <section class="day-list" id="list">
    <div class="wrap">
      <h2>Day by day, %s</h2>
%s      <p class="more-links">%s</p>
    </div>
  </section>
</main>
''' % (html.escape(name), html.escape(name), intro, span, calendar_list_html(town, days),
       ' &middot; '.join(variant_links(town, places, ('indoor', 'free'), '../'))
       + ' &middot; <a href="../">All places and events near %s</a>' % html.escape(name))

    out += events_jsonld(ev, town, set(dates))
    out += '<script>\nvar TOWN = %s;\nvar CAL_EVENTS = %s;\n</script>\n' % (
        json.dumps({'name': name, 'lat': town['lat'], 'lon': town['lon']}),
        json.dumps(ev, ensure_ascii=False))
    out += '<script src="../../assets/calendar.js?v=' + CAL_JS_V + '"></script>\n'
    out += FOOT
    return out


def is_free(p):
    return (p.get('spec') or {}).get('price', '').startswith('Free')


FILTER_PAGES = [
    {
        'slug': 'indoor',
        'filter': lambda p: p.get('env') == 'indoor',
        'link': 'Indoor activities',
        'h1': 'Indoor activities for kids near %s',
        'title': 'Indoor activities for kids near %s · %s',
        'desc': 'Indoor play spaces, museums and activities for kids near %s — '
                'perfect for rainy days or hot afternoons.',
        'icon': 'play',
    },
    {
        'slug': 'outdoor',
        'filter': lambda p: p.get('env') == 'outdoor',
        'link': 'Outdoor activities',
        'h1': 'Outdoor activities for kids near %s',
        'title': 'Outdoor activities for kids near %s · %s',
        'desc': 'Parks, playgrounds and outdoor spots for kids near %s — '
                'the ones in town first, then the closest nearby.',
        'icon': 'park',
    },
    {
        'slug': 'free',
        'filter': is_free,
        'link': 'Free things to do',
        'h1': 'Free things to do with kids near %s',
        'title': 'Free things to do with kids near %s · %s',
        'desc': 'Free parks, playgrounds and splash pads for kids near %s — '
                'no tickets, no entry fee, just show up.',
        'icon': 'park',
    },
]


def filter_page(town, places, fp, base):
    slug = slugify(town['name'])
    name = town['name']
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

    title = fp['title'] % (name, SITE_NAME)
    desc = fp['desc'] % name
    if unchanged:
        lede = ('No entry fee, no tickets &mdash; just show up. %d free spots for kids near %s.'
                % (len(listed), html.escape(name)))
        cards = '      <div class="cards" id="cards">\n%s\n      </div>' % ''.join(
            place_card(p, d, up='../../') for d, p in listed)
    else:
        lede = ''
        if local:
            lede = 'In %s: %s. ' % (html.escape(name), name_list(local, 3))
        if nearby:
            lede += ('Nearby: %s, the closest %s miles from the center of %s.'
                     % (name_list(nearby), show_miles(nearby[0][0]), html.escape(name)))
        cards = '      <div id="cards">%s\n      </div>' % place_groups(town, local, nearby, '../../')
    canon = '%s%s/%s/' % (base, slug, fp['slug'])
    og_img = ''
    for _, p in listed:
        ph = photo_for(slugify(p['name']))
        if ph:
            og_img = '<meta property="og:image" content="%s%s" />' % (base, ph)
            break

    out = HEAD.format(title=html.escape(title, quote=True), desc=html.escape(desc, quote=True),
                      canonical=canon, up='../../',
                      og_image=og_img,
                      nav=nav_drop('../../'))

    out += '''
<main id="top">

  <section class="hero">
    <div class="wrap hero-inner">
      <h1 class="hero-title"><span class="hl">%s</span></h1>
      <p class="lede">%s</p>
    </div>
  </section>

  <section class="list-section" id="list">
    <div class="wrap">
%s
    </div>
  </section>
</main>
''' % (html.escape(fp['h1'] % name), lede, cards)

    out += places_jsonld([p for _, p in listed])
    out += FOOT
    return out


SPORT_ICONS = {
    'soccer': 'i-park', 'gymnastics': 'i-craft', 'basketball': 'i-play',
    'swimming': 'i-wave', 'football': 'i-park', 'martial arts': 'i-craft',
    'baseball': 'i-park', 'volleyball': 'i-play', 'tennis': 'i-park',
    'dance': 'i-craft', 'skating': 'i-wave',
}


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
    icon = SPORT_ICONS.get(c.get('sport', '').lower(), 'i-play')
    price_cls = ' cl-free' if c.get('price', '').lower() == 'free' else ''
    sport_attr = html.escape(c.get('sport', '').lower(), quote=True)
    city_attr = html.escape(c.get('city', '').lower(), quote=True)
    ages_attr = html.escape(c.get('ages', ''), quote=True)
    return '''        <article class="class-card" data-sport="%s" data-city="%s" data-ages="%s" data-ends="%s">
          <div class="cl-head">
            <svg class="cl-icon" width="22" height="22"><use href="#%s"/></svg>
            <div>
              <h3>%s</h3>
              <p class="cl-provider">%s</p>
            </div>
          </div>
          <div class="cl-details">
            <p class="cl-meta"><span class="cl-ages">Ages %s</span><span class="cl-price%s">%s</span></p>
            <p class="cl-schedule">%s</p>
            <p class="cl-session">%s</p>
            <p class="cl-venue">%s, %s</p>
          </div>
          <div class="cl-actions">
            <a class="cl-register" href="%s" target="_blank" rel="noopener">Register</a>
            <a class="cl-source" href="%s" target="_blank" rel="noopener">Source</a>
          </div>
        </article>
''' % (sport_attr, city_attr, ages_attr, class_session_end(c.get('session', '')), icon,
       html.escape(c['name']),
       html.escape(c.get('provider', '')),
       html.escape(c.get('ages', 'All')),
       price_cls,
       html.escape(c.get('price', '')),
       html.escape(c.get('schedule', '')),
       html.escape(c.get('session', '')),
       html.escape(c.get('venue', '')),
       html.escape(c.get('city', '')),
       html.escape(c.get('registration_url', '')),
       html.escape(c.get('source', '')))


def class_count(n):
    return '%d class%s' % (n, '' if n == 1 else 'es')


def classes_page(base):
    # Always written, even with nothing to list: skipping it would leave
    # yesterday's page, ended classes and all, on the live site.
    classes = current_classes(CLASSES)

    sports = sorted({c.get('sport', '').lower() for c in classes if c.get('sport')})
    cities = sorted({c.get('city', '') for c in classes if c.get('city')})

    title = 'Kids classes in %s · %s' % (FOCUS_LABEL, SITE_NAME)
    desc = ('Sports, dance, music and art classes for kids in %s — '
            'schedules, prices and registration links.' % FOCUS_LABEL)

    out = HEAD.format(title=html.escape(title, quote=True),
                      desc=html.escape(desc, quote=True),
                      canonical='%sclasses/' % base, up='../',
                      og_image='',
                      nav=nav_drop('../'))

    # Filter chips
    sport_chips = ''.join(
        '<button class="filter-chip" data-filter="sport" data-val="%s">%s</button>'
        % (html.escape(s, quote=True), html.escape(s.title()))
        for s in sports)
    city_chips = ''.join(
        '<button class="filter-chip" data-filter="city" data-val="%s">%s</button>'
        % (html.escape(c.lower(), quote=True), html.escape(c))
        for c in cities)

    out += '''
<main id="top">
  <section class="hero">
    <div class="wrap hero-inner">
      <h1 class="hero-title"><span class="hl">Kids classes</span> in %s</h1>
      <p class="lede"><span id="clTotal">%s</span> &mdash; current and upcoming sessions, with registration links. Spots fill, so check the listing.</p>
    </div>
  </section>

  <section class="classes-page" id="list">
    <div class="wrap">
      <div class="cl-filters" id="clFilters">
        <div class="cl-filter-group">
          <span class="cl-filter-label">Sport</span>
          <div class="cl-filter-row">%s</div>
        </div>
        <div class="cl-filter-group">
          <span class="cl-filter-label">City</span>
          <div class="cl-filter-row">%s</div>
        </div>
      </div>
      <p class="cl-count" id="clCount">Showing all %s</p>
      <div class="classes-grid" id="clGrid">
%s
      </div>
      <p class="empty" id="clEmpty"%s>%s</p>
    </div>
  </section>
</main>
''' % (html.escape(FOCUS_LABEL),
       class_count(len(classes)),
       sport_chips,
       city_chips,
       class_count(len(classes)),
       ''.join(class_card_html(c) for c in classes),
       ' hidden' if classes else '',
       'No classes match those filters.' if classes else
       'No current sessions right now. New ones are added as registration opens.')

    out += '''<script>
(function () {
  var chips = document.querySelectorAll('.filter-chip');
  var countEl = document.getElementById('clCount');
  var emptyEl = document.getElementById('clEmpty');
  var active = {};
  function label(n) { return n + (n === 1 ? ' class' : ' classes'); }
  // The build already leaves out finished sessions. This covers the hours
  // before the next one, judged against the viewer's own date.
  var d = new Date();
  var today = d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2);
  document.querySelectorAll('.class-card').forEach(function (card) {
    if (card.dataset.ends && card.dataset.ends < today) card.remove();
  });
  var cards = document.querySelectorAll('.class-card');
  document.getElementById('clTotal').textContent = label(cards.length);
  countEl.textContent = 'Showing all ' + label(cards.length);
  emptyEl.hidden = cards.length > 0;
  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      var f = chip.dataset.filter;
      var v = chip.dataset.val;
      if (active[f] === v) { delete active[f]; chip.classList.remove('on'); }
      else {
        document.querySelectorAll('[data-filter="' + f + '"]').forEach(function (c) { c.classList.remove('on'); });
        active[f] = v; chip.classList.add('on');
      }
      var n = 0;
      cards.forEach(function (card) {
        var show = true;
        if (active.sport && card.dataset.sport !== active.sport) show = false;
        if (active.city && card.dataset.city !== active.city) show = false;
        card.hidden = !show;
        if (show) n++;
      });
      countEl.textContent = n === cards.length ? 'Showing all ' + label(n)
        : 'Showing ' + n + ' of ' + label(cards.length);
      emptyEl.hidden = n > 0;
    });
  });
})();
</script>
'''
    out += FOOT
    return out


def places_page(base, places):
    if not places:
        return None

    title = 'Places to take the kids in %s · %s' % (FOCUS_LABEL, SITE_NAME)
    desc = ('Every family-friendly place on %s — parks, playgrounds, museums, '
            'zoos and more across %s.' % (SITE_NAME, FOCUS_LABEL))

    out = HEAD.format(title=html.escape(title, quote=True),
                      desc=html.escape(desc, quote=True),
                      canonical='%splaces/' % base, up='../',
                      og_image='',
                      nav=nav_drop('../'))

    cards = ''.join(place_card(p, eager=i == 0)
                    for i, p in enumerate(sorted(places, key=lambda p: p['name'].lower())))

    out += '''
<main id="top">
  <section class="hero">
    <div class="wrap hero-inner">
      <h1 class="hero-title"><span class="hl">Places</span> to take the kids in %s</h1>
      <p class="lede">%d places &mdash; parks, playgrounds, museums, zoos and more.</p>
    </div>
  </section>
  <section class="places-all" id="list">
    <div class="wrap">
      <div class="cards">
%s
      </div>
    </div>
  </section>
</main>
''' % (html.escape(FOCUS_LABEL), len(places), cards)
    out += FOOT
    return out


def fmt_post_date(ds):
    # '2026-09-30' -> 'Sep 30, 2026'; pass through anything unexpected.
    try:
        y, m, d = (int(x) for x in str(ds).split('-'))
        return '%s %d, %d' % (('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul',
                               'Aug', 'Sep', 'Oct', 'Nov', 'Dec')[m - 1], d, y)
    except (ValueError, IndexError):
        return str(ds)


def blog_index_page(base, posts):
    title = 'Blog · %s' % SITE_NAME
    desc = 'Notes from %s — new places, seasonal picks and parent-tested ideas.' % SITE_NAME

    out = HEAD.format(title=html.escape(title, quote=True),
                      desc=html.escape(desc, quote=True),
                      canonical='%sblog/' % base, up='../',
                      og_image='',
                      nav=nav_drop('../'))

    items = ''
    for p in sorted(posts, key=lambda p: p.get('date', ''), reverse=True):
        items += '''
        <article class="post-tease">
          <p class="post-date">%s</p>
          <h2><a href="%s/">%s</a></h2>
          <p>%s</p>
        </article>''' % (fmt_post_date(p.get('date', '')),
                         html.escape(p['slug'], quote=True),
                         html.escape(p['title']),
                         html.escape(p.get('excerpt', '')))
    if not items:
        items = '<p class="lede">First posts are on the way.</p>'

    out += '''
<main id="top">
  <section class="hero">
    <div class="wrap hero-inner">
      <h1 class="hero-title"><span class="hl">Blog</span></h1>
      <p class="lede">New places, seasonal picks and notes from around %s.</p>
    </div>
  </section>
  <section class="blog-list" id="list">
    <div class="wrap">
%s
    </div>
  </section>
</main>
''' % (html.escape(FOCUS_LABEL), items)
    out += FOOT
    return out


def blog_post_page(base, post):
    # 'seo_title' and 'seo_desc' replace the headline and excerpt in the <head> only.
    title = ('%s · %s' % (post['seo_title'], SITE_NAME) if post.get('seo_title')
             else '%s · %s blog' % (post['title'], SITE_NAME))

    out = HEAD.format(title=html.escape(title, quote=True),
                      desc=html.escape(post.get('seo_desc') or post.get('excerpt', ''), quote=True),
                      canonical='%sblog/%s/' % (base, post['slug']), up='../../',
                      og_image='',
                      nav=nav_drop('../../'))

    # Body is authored HTML from our own data file, not user input.
    out += '''
<main id="top">
  <section class="hero">
    <div class="wrap hero-inner">
      <p class="post-date">%s</p>
      <h1 class="hero-title">%s</h1>
    </div>
  </section>
  <section class="blog-post" id="list">
    <div class="wrap">
      <div class="post-body">
%s
      </div>
      <p class="post-back"><a href="../">&larr; All posts</a></p>
    </div>
  </section>
</main>
''' % (fmt_post_date(post.get('date', '')),
       html.escape(post['title']),
       post.get('body', ''))
    out += FOOT
    return out


def city_page(town, places, events, dated, base):
    slug = slugify(town['name'])
    name = town['name']
    local, nearby = pick_places(town, places, CITY_TOTAL)
    listed = local + nearby
    ev = [e for e in events if e['region'] == town['region']]
    today = datetime.date.today()
    week = {str(today + datetime.timedelta(days=i)) for i in range(7)}
    ev += [e for e in dated if e['region'] == town['region'] and e['date'] in week]

    seasonal_raw = [e for e in dated
                    if e['region'] == town['region']
                    and e.get('seasonal')
                    and e['date'] >= str(today)]
    seasonal_groups = group_seasonal(seasonal_raw, town)

    # How far each event is *from this town*. Copy first: these dicts are shared
    # across every city page, so writing distance in place would leave all five
    # pages showing whichever city was generated last. Baking it here is also
    # what finally makes the pages differ from each other in substance.
    ranked_ev = []
    for e in ev:
        e = dict(e)
        vc = VENUES.get('%s|%s' % (e.get('venue', ''), e.get('city', '')))
        if vc:
            e['dist'] = round(miles(town['lat'], town['lon'], vc[0], vc[1]), 1)
            e['lat'] = vc[0]
            e['lon'] = vc[1]
        e['age_tags'] = EVENT_AGE_TAGS.get(e.get('ages'), '0-2 3-5 6-9 10+')
        e['env'] = event_env(e)
        ph = event_photo(e.get('venue'))
        e['photo'] = '../' + ph if ph else None
        ranked_ev.append(e)
    ev = ranked_ev

    title = 'Things to Do with Kids in %s · %s' % (name, SITE_NAME)
    desc = 'Things to do with kids in %s: ' % name
    intro = ''
    if local:
        indoor = [x for x in local if 'indoor' in x[1]['env']]
        outdoor = [x for x in local if x not in indoor]
        free = sum(is_free(p) for _, p in local)
        desc += '%s, ' % html.unescape(name_list(local))
        intro = '%d place%s to take kids in %s.' % (len(local), '' if len(local) == 1 else 's', html.escape(name))
        if indoor:
            intro += ' Indoors: %s.' % name_list(indoor)
        if outdoor:
            intro += ' Outdoors: %s.' % name_list(outdoor)
        if free:
            intro += ' %d of the %d %s free to enter.' % (free, len(local), 'is' if free == 1 else 'are')
    desc += 'the closest places nearby, and kids\' events by day.'
    week_local = sum(e.get('city') == name for _, on in events_by_day(ev, sorted(week)) for e in on)
    if week_local:
        intro += ' %d kids&rsquo; event%s in town %s.' % (
            week_local, '' if week_local == 1 else 's', format_date_range([min(week), max(week)]))
    more = variant_links(town, places, ('indoor', 'free'), '') + [
        '<a href="calendar/">Kids&rsquo; events in %s by day</a>' % html.escape(name)]

    og_img = ''
    for _, p in listed:
        ph = photo_for(slugify(p['name']))
        if ph:
            og_img = '<meta property="og:image" content="%s%s" />' % (base, ph)
            break

    out = HEAD.format(title=html.escape(title, quote=True), desc=html.escape(desc, quote=True),
                      canonical='%s%s/' % (base, slug), up='../',
                      og_image=og_img,
                      nav=nav_drop('../'))

    # Quick links: two rows — events on row 1, content sections on row 2.
    ql_row1 = []
    ql_row2 = []
    if ev:
        ql_row1 += ['<a class="quick-link" href="#today">Today</a>',
                     '<a class="quick-link" href="#weekend">This weekend</a>']
    if seasonal_groups:
        ql_row2.append('<a class="quick-link" href="#seasonal">Special events</a>')
    ql_row2.append('<a class="quick-link" href="#list">Places</a>')
    quick = ''
    ql_html = ''
    if ql_row1:
        ql_html += '<div class="ql-row">%s</div>\n        ' % ' '.join(ql_row1)
    if ql_row2:
        ql_html += '<div class="ql-row">%s</div>' % ' '.join(ql_row2)
    if ql_html.strip():
        quick = ('\n      <nav class="quick-links jump-links%s" aria-label="Jump to a section">\n        %s\n      </nav>'
                 % (' has-side' if ev else '', ql_html.strip()))

    # On wide screens the jump links move into the This week sidebar, beside
    # the event filters; this copy is hidden on phones and the hero copy is
    # hidden on desktop, so only one is ever shown.
    side_links = ql_row1 + ql_row2
    side_jump = ''
    if side_links:
        side_jump = ('\n        <nav class="side-jump" aria-label="Jump to a section">\n          %s\n        </nav>'
                     % '\n          '.join(side_links))

    # Browse links sit in the places section header, not the hero.
    browse_links = ''
    for fp in FILTER_PAGES:
        count = sum(map(len, pick_places(town, places, VARIANT_TOTAL, fp['filter'])))
        if (slug, fp['slug']) in UNCHANGED_PAGES:
            count = sum(fp['filter'](p) and miles(town['lat'], town['lon'], p['lat'], p['lon']) <= LIST_MILES
                        for p in places)
        if count >= 2:
            browse_links += ('<a class="quick-link ql-browse" href="%s/">%s (%d)</a>' %
                             (fp['slug'], fp['slug'].capitalize(), count))
    if browse_links:
        browse_links = ('\n        <nav class="quick-links browse-nav">\n          '
                        '%s\n        </nav>' % browse_links)

    out += '''
<main id="top">

  <section class="hero hero-city">
    <div class="wrap hero-inner">
      <h1 class="hero-title"><span class="hl">Where to take the kids in %s</span></h1>
      <p class="lede city-intro">%s</p>
      <p class="more-links">%s</p>%s
    </div>
  </section>

  <!-- ad slot: below the fold, above the answer -->

  <div class="wrap"><div class="loc-bar" id="locBar"></div></div>

''' % (html.escape(name), intro.strip(), ' &middot; '.join(more), quick)

    if ev:
        out += '''
  <section class="week" id="week">
    <div class="wrap">
      <div class="section-head">
        <h2>This week in the %s</h2>
        <p class="section-sub">Markets, storytimes, open gyms</p>
      </div>
      <div class="daystrip" id="daystrip" role="tablist" aria-label="Pick a day"></div>
      <div class="week-side">%s%s
      </div>
      <div class="events is-loading" id="events" role="tabpanel" aria-live="polite"></div>
      <p class="empty" id="weekEmpty" hidden></p>
      <p class="week-foot">
        Times come from what each organiser publishes &mdash; a fixed weekly slot for markets and
        open gyms, a per-date listing for library storytimes. Schedules change and sessions get
        cancelled, so confirm with the venue before you set out.
      </p>
      <a class="cal-cta" href="calendar/">View full calendar &rarr;</a>
    </div>
    <dialog class="ev-dialog" id="evDialog" aria-labelledby="evDialogTitle">
      <form method="dialog">
        <button class="ev-close" value="close" aria-label="Close details">&times;</button>
      </form>
      <div class="ev-detail" id="evDetail"></div>
    </dialog>
  </section>
''' % (html.escape(name + ' area'), side_jump, EV_FILTERS)

    if seasonal_groups:
        out += seasonal_section_html(seasonal_groups, name)

    out += '''
  <section class="list-section" id="list">
    <div class="wrap">
      <div class="section-head">
        <h2>Places to go</h2>
        <p class="section-sub">In %s first, then the closest nearby</p>%s
      </div>
%s
      <div id="cards">%s
      </div>
      <p class="empty" id="empty" hidden>Nothing matches that combination &mdash; try loosening a filter.</p>
      <p class="more-links"><a href="../places/">See every place in Sacramento County</a></p>
    </div>
  </section>
''' % (html.escape(name), browse_links, FILTERS, place_groups(town, local, nearby, '../'))

    out += TIPS
    out += '\n</main>\n'
    out += events_jsonld(ev, town, week)
    out += places_jsonld([p for _, p in listed])
    out += '<script>\nvar TOWN = %s;\nvar EVENTS = %s;\n</script>\n' % (
        json.dumps({'name': name, 'lat': town['lat'], 'lon': town['lon']}),
        json.dumps(ev, ensure_ascii=False))
    out += '<script src="../assets/app.js?v=' + APP_JS_V + '"></script>\n'
    check_app_contract(out, slug)
    out += FOOT
    return slug, out


def carousel_slides(dated):
    """Homepage slides from data/carousel.json, dated from the events themselves.

    A slide names an event; its dates come from that event's remaining sessions.
    When none are left (or it sells out) the slide goes with it, so there is no
    second copy of a date to forget about."""
    slides = []
    for c in load('carousel.json'):
        dates = sorted(e['date'] for e in dated
                       if e.get('seasonal') and e.get('group') == c['group']
                       and e['title'] == c['title'] and e['date'] >= today_iso())
        if dates:
            slides.append(dict(c, ends=dates[-1], when=format_date_range(dates)))
        else:
            print('carousel: no slide for %r: over, unavailable, or the title does not match its event' % c['title'])
    return slides


def carousel_html(slides):
    if not slides:
        return ''
    items = ''
    for i, c in enumerate(slides):
        items += '''
            <a class="carousel-slide" href="sacramento/#%s" data-ends="%s" aria-label="%s, %s">
              <img src="assets/photos/%s.webp" alt="%s" width="980" height="490" %s />
              <span class="carousel-cap"><strong>%s</strong><span>%s &middot; %s</span></span>
            </a>''' % (html.escape(c['group']), c['ends'], html.escape(c.get('label', c['title'])),
                       html.escape(c['venue']), html.escape(c['group']), html.escape(c['alt']),
                       'loading="lazy"' if i else 'fetchpriority="high"',
                       html.escape(c.get('label', c['title'])), html.escape(c['venue']), c['when'])
    return '''  <section class="home-seasonal">
    <div class="wrap">
      <div class="carousel" id="seasonCarousel" aria-roledescription="carousel" aria-label="Seasonal highlights">
        <div class="carousel-viewport">
          <div class="carousel-track">%s
          </div>
        </div>
        <div class="carousel-dots" role="tablist" aria-label="Choose slide"></div>
      </div>
    </div>
  </section>

''' % items


def root_page(towns_with_pages, places, slides, base):
    # Count only places within reach of a city that has a page. Using
    # len(places) advertised the whole file, including Bay Area places that
    # FOCUS_REGION means no page lists -- a number nothing on the site backs up.
    listed = {
        p['name'] for p in places
        for t in towns_with_pages
        if miles(t['lat'], t['lon'], p['lat'], p['lon']) <= LIST_MILES
    }
    area = FOCUS_LABEL if FOCUS_REGION else 'Northern California'
    names = [t['name'] for t in towns_with_pages]
    title = 'Things to Do with Kids in %s · %s' % (area, SITE_NAME)
    desc = ('%d places to take kids, plus kids\' events by day, indoor spots and free outings for %s and %s.'
            % (len(listed), ', '.join(names[:-1]), names[-1]))

    out = HEAD.format(title=html.escape(title, quote=True), desc=html.escape(desc, quote=True),
                      canonical=base, up='',
                      nav=nav_drop(''),
                      og_image='<meta property="og:image" content="%sassets/logo.png" />' % base)

    # Organization logo structured data, so Google can render the logo in search.
    out = out.replace('</head>', '''
<script type="application/ld+json">
{"@context": "https://schema.org", "@type": "Organization",
 "name": "SacMoms", "url": "%s",
 "logo": "%sassets/logo.png"}
</script>
</head>''' % (base, base), 1)

    city_cards = ''
    for key, _label in GROUPS:
        group = [t for t in towns_with_pages if t['region'] == key]
        for t in group:
            s = slugify(t['name'])
            nearby = [p for p in places
                      if miles(t['lat'], t['lon'], p['lat'], p['lon']) <= LIST_MILES]
            closest = min(nearby, key=lambda p: miles(t['lat'], t['lon'], p['lat'], p['lon']))
            city_cards += ('        <a class="city-card" href="%s/">'
                          '<h3>%s</h3>'
                          '<span class="city-card-sub">%s</span>'
                          '<span class="city-card-arrow" aria-hidden="true">&rarr;</span>'
                          '</a>\n' % (s,
                                      html.escape(t['name']),
                                      html.escape(closest['name'])))

    home_links = ''
    for t in towns_with_pages:
        s = slugify(t['name'])
        home_links += '        <li>%s</li>\n' % ' &middot; '.join(
            ['<a href="%s/calendar/">Kids&rsquo; events in %s</a>' % (s, html.escape(t['name']))]
            + variant_links(t, places, ('indoor', 'free'), s + '/'))

    out += '''
<main id="top">
''' + carousel_html(slides) + '''  <section class="hero hero-home">
    <div class="wrap">
      <h1 class="hero-title"><span class="hl">Where to take the kids</span> <span class="hl">in ''' + FOCUS_LABEL + '''</span></h1>
      <p class="hero-tag">%d places and events, nearest first</p>
      <p class="loc-hint" id="lastCity" hidden></p>
    </div>
  </section>

  <section class="city-section" id="list">
    <div class="wrap">
      <div class="city-cards">
%s      </div>
    </div>
  </section>

  <section class="home-about">
    <div class="wrap">
      <h2>What SacMoms covers</h2>
      <p>%d places to take kids in and around %s: parks and playgrounds, museums, indoor play spaces
        and the zoo. Each city page lists its own places first, then the closest ones nearby.
        <a href="places/">See them all</a>.</p>
      <p>Kids&rsquo; events are listed by day, mostly library storytimes and farmers markets, each with a
        link to the official listing. Wet day? Start with these
        <a href="blog/rainy-day-indoor-museums/">rainy day activities</a>.</p>
      <ul class="home-links">
%s      </ul>
    </div>
  </section>
</main>
''' % (len(listed), city_cards, len(listed), area, home_links)

    out += '''<script>
// Auto-rolling seasonal carousel: advances every 4.5s, pauses on hover/touch.
(function () {
  var root = document.getElementById('seasonCarousel');
  if (!root) return;
  var track = root.querySelector('.carousel-track');
  // Slides carry their event's last date, so one that ended since the last
  // build is gone before anything is counted.
  var d = new Date();
  var today = d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2);
  [].slice.call(track.children).forEach(function (s) {
    if (s.getAttribute('data-ends') < today) track.removeChild(s);
  });
  var slides = track.children.length;
  if (!slides) { root.parentNode.parentNode.hidden = true; return; }
  var dotsBox = root.querySelector('.carousel-dots');
  var idx = 0, timer = null;
  for (var i = 0; i < slides; i++) {
    (function (n) {
      var b = document.createElement('button');
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-label', 'Slide ' + (n + 1));
      b.addEventListener('click', function () { go(n); restart(); });
      dotsBox.appendChild(b);
    })(i);
  }
  var dots = dotsBox.children;
  function go(n) {
    idx = (n + slides) % slides;
    track.style.transform = 'translateX(-' + (idx * 100) + '%)';
    for (var i = 0; i < slides; i++) dots[i].setAttribute('aria-current', i === idx ? 'true' : 'false');
  }
  function restart() {
    if (timer) clearInterval(timer);
    timer = setInterval(function () { go(idx + 1); }, 4500);
  }
  root.addEventListener('mouseenter', function () { if (timer) clearInterval(timer); timer = null; });
  root.addEventListener('mouseleave', restart);
  var touchX = null, swiped = false;
  root.addEventListener('touchstart', function (e) { touchX = e.touches[0].clientX; if (timer) clearInterval(timer); timer = null; }, {passive: true});
  root.addEventListener('touchend', function (e) {
    if (touchX !== null) {
      var dx = e.changedTouches[0].clientX - touchX;
      if (Math.abs(dx) > 40) { go(idx + (dx < 0 ? 1 : -1)); swiped = true; }
      touchX = null;
    }
    setTimeout(restart, 3000);
  }, {passive: true});
  root.addEventListener('click', function (e) { if (swiped) { swiped = false; e.preventDefault(); e.stopPropagation(); } }, true);
  go(0); restart();
})();
</script>
<script>
// Offer the city this browser used last, without getting in the way of the list.
(function () {
  var hint = document.getElementById('lastCity');
  if (!hint) return;
  try {
    var last = localStorage.getItem('owtk.city');
    if (last && document.querySelector('.city-index a[href="' + last + '/"]')) {
      hint.hidden = false;
      hint.innerHTML = 'Last time you looked at <a href="' + last + '/">' +
        document.querySelector('.city-index a[href="' + last + '/"]').textContent + '</a>.';
    }
  } catch (e) {}
})();
</script>
'''
    out += FOOT
    return out


def page_problems(rel, text):
    """Regressions that have shipped before, looked for in the finished HTML."""
    bad = []
    ids = re.findall(r'\sid="([^"]+)"', re.sub(r'(?s)<script.*?</script>', '', text))
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        bad.append('%s: id="%s" appears %d times' % (rel, i, ids.count(i)))
    for ends in re.findall(r'data-ends="([^"]+)"', text):
        if ends < today_iso():
            bad.append('%s: lists something that ended %s' % (rel, ends))
    listed = [json.loads(m) for m in re.findall(r'(?m)^var (?:CAL_)?EVENTS = (.*);$', text)]
    listed += [json.loads(m) for m in
               re.findall(r'(?s)<script type="application/ld\+json">\n(\[.*?\])\n</script>', text)]
    for e in (e for block in listed for e in block):
        if e.get('@type') in (None, 'Event'):
            why = unavailable({'title': e.get('title') or e.get('name'), 'unavailable': e.get('unavailable'),
                               'blurb': e.get('blurb') or e.get('description')})
            if why:
                bad.append('%s: lists %r as an event (%s)' % (rel, e.get('title') or e.get('name'), why))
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


def main():
    check_js_scope_contract()
    towns = load('towns.json')
    if FOCUS_REGION:
        towns = [t for t in towns if t.get('region') == FOCUS_REGION]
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

    keep, skipped = [], []
    for t in towns:
        n = sum(1 for p in places if miles(t['lat'], t['lon'], p['lat'], p['lon']) <= MAX_MILES)
        (keep if n >= MIN_PLACES else skipped).append((t, n))

    towns_with_pages = [t for t, _ in keep]

    # remove previously generated city directories that no longer qualify
    valid = {slugify(t['name']) for t in towns_with_pages}
    for entry in os.listdir(ROOT):
        p = os.path.join(ROOT, entry)
        if os.path.isdir(p) and os.path.exists(os.path.join(p, '.generated')) and entry not in valid:
            shutil.rmtree(p)

    for t in towns_with_pages:
        slug, page = city_page(t, places, events, dated, base)
        d = os.path.join(ROOT, slug)
        os.makedirs(d, exist_ok=True)
        open(os.path.join(d, 'index.html'), 'w', encoding='utf-8').write(page)
        open(os.path.join(d, '.generated'), 'w').write('written by build.py\n')
        cal_dir = os.path.join(d, 'calendar')
        os.makedirs(cal_dir, exist_ok=True)
        open(os.path.join(cal_dir, 'index.html'), 'w', encoding='utf-8').write(
            calendar_page(t, places, events, dated, base))
        for fp in FILTER_PAGES:
            page_html = filter_page(t, places, fp, base)
            if page_html:
                fp_dir = os.path.join(d, fp['slug'])
                os.makedirs(fp_dir, exist_ok=True)
                open(os.path.join(fp_dir, 'index.html'), 'w', encoding='utf-8').write(page_html)

    open(os.path.join(ROOT, 'index.html'), 'w', encoding='utf-8').write(
        root_page(towns_with_pages, places, carousel_slides(dated), base))

    # Classes page — standalone, not per-city.
    cp = classes_page(base)
    cls_dir = os.path.join(ROOT, 'classes')
    os.makedirs(cls_dir, exist_ok=True)
    open(os.path.join(cls_dir, 'index.html'), 'w', encoding='utf-8').write(cp)
    open(os.path.join(cls_dir, '.generated'), 'w').write('written by build.py\n')

    # Places page — standalone, every place in one list.
    # places.json still carries Bay Area entries from the earlier scope.
    pp = places_page(base, [p for p in places if not FOCUS_REGION or p['region'] == FOCUS_REGION])
    if pp:
        pl_dir = os.path.join(ROOT, 'places')
        os.makedirs(pl_dir, exist_ok=True)
        open(os.path.join(pl_dir, 'index.html'), 'w', encoding='utf-8').write(pp)
        open(os.path.join(pl_dir, '.generated'), 'w').write('written by build.py\n')

    # Blog — index plus one page per post.
    try:
        posts = load('blog_posts.json')
    except FileNotFoundError:
        posts = []
    bp = blog_index_page(base, posts)
    b_dir = os.path.join(ROOT, 'blog')
    os.makedirs(b_dir, exist_ok=True)
    open(os.path.join(b_dir, 'index.html'), 'w', encoding='utf-8').write(bp)
    open(os.path.join(b_dir, '.generated'), 'w').write('written by build.py\n')
    for p in posts:
        s_dir = os.path.join(b_dir, p['slug'])
        os.makedirs(s_dir, exist_ok=True)
        open(os.path.join(s_dir, 'index.html'), 'w', encoding='utf-8').write(
            blog_post_page(base, p))
        open(os.path.join(s_dir, '.generated'), 'w').write('written by build.py\n')

    # sitemap, so the city pages are actually discoverable
    urls = [base] + ['%s%s/' % (base, slugify(t['name'])) for t in towns_with_pages] + \
           ['%s%s/calendar/' % (base, slugify(t['name'])) for t in towns_with_pages]
    for fp in FILTER_PAGES:
        for t in towns_with_pages:
            s = slugify(t['name'])
            fpath = os.path.join(ROOT, s, fp['slug'], 'index.html')
            if os.path.exists(fpath):
                urls.append('%s%s/%s/' % (base, s, fp['slug']))
    urls.append('%sclasses/' % base)
    if pp:
        urls.append('%splaces/' % base)
    urls.append('%sblog/' % base)
    for p in posts:
        urls.append('%sblog/%s/' % (base, p['slug']))
    sm = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    sm += ''.join('  <url><loc>%s</loc></url>\n' % u for u in urls)
    sm += '</urlset>\n'
    open(os.path.join(ROOT, 'sitemap.xml'), 'w', encoding='utf-8').write(sm)
    open(os.path.join(ROOT, 'robots.txt'), 'w', encoding='utf-8').write(
        'User-agent: *\nAllow: /\nSitemap: %ssitemap.xml\n' % base)

    check_output(urls)
    print('built %d city pages' % len(towns_with_pages))
    if skipped:
        print('skipped (fewer than %d places within %d mi):' % (MIN_PLACES, MAX_MILES))
        for t, n in skipped:
            print('   %-14s %d' % (t['name'], n))


if __name__ == '__main__':
    main()
