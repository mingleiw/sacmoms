"""Guards for listings that went stale on the live site. Stdlib only:

    python3 -m unittest discover tests
"""
import contextlib
import datetime
import io
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'scripts')]

import build
import refresh_attraction_events as attractions
import refresh_classes
import refresh_scm_events as scm


def on(iso):
    """Run the build's date logic as if today were iso."""
    return mock.patch.object(build, 'today_iso', lambda: iso)


def quiet(fn, *a):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a)


def ev(title, date='2027-01-09', **k):
    return dict({'title': title, 'date': date, 'venue': 'Nature Center', 'source': 'https://x/' + title}, **k)


class Availability(unittest.TestCase):
    def test_closures_and_full_events_are_dropped(self):
        for title in ('Closed for Winter Hours', 'Owl Walk - SOLD OUT', 'Storytime (Cancelled)',
                      'Camp: Waitlist Only', 'No Storytime', 'Holiday Closure'):
            self.assertEqual(quiet(build.drop_unavailable, [ev(title)]), [], title)

    def test_ordinary_events_are_kept(self):
        for title in ('Closed Captioned Movie', 'Full Moon Walk', 'Enclosed Garden Tour', 'Toddler Storytime'):
            self.assertEqual(len(quiet(build.drop_unavailable, [ev(title)])), 1, title)

    def test_full_event_takes_its_hand_added_copy_with_it(self):
        copy = ev('Owling Adventure', source='https://elsewhere/')
        full = ev('Owling Adventure!', unavailable='sold out')
        other_day = ev('Owling Adventure', date='2027-02-09')
        self.assertEqual(quiet(build.drop_unavailable, [copy, full, other_day]), [other_day])

    def test_effie_yeaw_registration_status(self):
        def rec(kind, status, sold):
            return '"registration":{"type":%d,"status":%d,"x":{"soldOut":%s}}' % (kind, status, sold)
        f = attractions.eync_unavailable
        self.assertEqual(f(rec(2, 5, 'false')), '')
        self.assertEqual(f(rec(1, 3, 'true')), '')   # RSVP events always say soldOut
        self.assertEqual(f(rec(2, 5, 'true')), 'sold out')
        for status in (1, 2, 4):
            self.assertTrue(f(rec(2, status, 'false')))
        self.assertIsNone(f('{}'))

    def test_fairytale_closure_notices_are_skipped(self):
        self.assertTrue(attractions.FT_SKIP.search('Closed for Winter Hours'))
        self.assertFalse(attractions.FT_SKIP.search('Story Time'))


class Weekly(unittest.TestCase):
    def test_program_months(self):
        weekly = r'every tuesday'
        self.assertEqual(scm.program_months(
            'Hi. This August, September, October, and November, every Tuesday kids are free! See you in May.',
            weekly), [8, 9, 10, 11])
        self.assertIsNone(scm.program_months('Kids may play free every Tuesday.', weekly))
        self.assertEqual(scm.program_months('This program has ended.', weekly), [])

    def test_season_and_skipped_dates(self):
        e = {'day': 5, 'months': [1], 'skip': ['2027-01-01']}
        runs = lambda d: build.weekly_runs(e, datetime.date.fromisoformat(d))
        self.assertFalse(runs('2027-01-01'))
        self.assertTrue(runs('2027-01-08'))
        self.assertFalse(runs('2027-01-09'))
        self.assertFalse(runs('2027-02-05'))

    def test_jsonld_leaves_out_skipped_dates(self):
        e = ev('Play', day=5, skip=['2027-01-01'])
        del e['date']
        week = {'2027-01-0%d' % i for i in range(1, 8)}
        self.assertEqual(build.events_jsonld([e], {'name': 'X'}, week), '')


class Classes(unittest.TestCase):
    ROWS = [{'name': 'a', 'session': 'Jan 5 – Jan 26, 2027'},
            {'name': 'b', 'session': 'Feb 1 – Mar 29, 2027'},
            {'name': 'c', 'session': 'Ongoing enrollment'}]

    def test_ended_classes_leave_page_and_count(self):
        with on('2027-01-27'), mock.patch.object(build, 'CLASSES', self.ROWS):
            page = build.classes_page('https://x/')
        self.assertEqual(page.count('<article class="class-card"'), 2)
        self.assertIn('id="clTotal">2 classes<', page)
        self.assertIn('Showing all 2 classes<', page)

    def test_last_day_still_counts(self):
        with on('2027-01-26'):
            self.assertEqual(len(build.current_classes(self.ROWS)), 3)

    def test_page_survives_having_no_classes(self):
        with on('2030-01-01'), mock.patch.object(build, 'CLASSES', self.ROWS[:2]):
            page = build.classes_page('https://x/')
            self.assertEqual(build.page_problems('classes', page), [])
        self.assertIn('No current sessions', page)

    def test_unreadable_session_aborts(self):
        with self.assertRaises(SystemExit):
            build.current_classes([{'name': 'x', 'session': 'Winter 2027'}])

    def test_nightly_refresh_drops_ended_without_fetching(self):
        with mock.patch.object(refresh_classes, 'fetch', side_effect=AssertionError):
            keep, _ = refresh_classes.refresh_class(self.ROWS[0], datetime.date(2027, 1, 27))
        self.assertFalse(keep)


class Seasonal(unittest.TestCase):
    TOWN = {'name': 'Sacramento', 'lat': 38.58, 'lon': -121.49}

    def groups(self, *events):
        return build.group_seasonal([dict(e, city='Sacramento', lat=38.58, lon=-121.49) for e in events], self.TOWN)

    def test_coming_up_is_one_section_soonest_first(self):
        out = build.seasonal_section_html(self.groups(
            ev('B', '2027-03-20', seasonal='winter', group='b'),
            ev('A', '2027-02-20', seasonal='winter', group='a'),
            ev('A', '2027-02-27', seasonal='winter', group='a')))
        self.assertEqual(out.count('id="seasonal"'), 1)
        self.assertEqual(re.findall('<article class="tile" id="(.)" data-ends="(.*?)"', out),
                         [('a', '2027-02-27'), ('b', '2027-03-20')])

    def test_slides_expire_with_their_event(self):
        slide = [{'group': 'g', 'title': 'Skate', 'venue': 'V', 'alt': ''}]
        dated = [ev('Skate', d, seasonal='winter', group='g') for d in ('2027-01-23', '2027-01-31')]
        with mock.patch.object(build, 'load', lambda _: slide):
            with on('2027-01-24'):
                (s,) = build.carousel_slides(dated)
                self.assertEqual((s['ends'], s['when']), ('2027-01-31', 'Jan 31'))
            with on('2027-02-01'):
                self.assertEqual(quiet(build.carousel_slides, dated), [])
        self.assertEqual(build.home_tiles([], []), '')


class Local(unittest.TestCase):
    TOWN = {'name': 'Folsom', 'lat': 38.678, 'lon': -121.174, 'region': 'sac'}

    def test_internal_fields_never_reach_a_page(self):
        self.assertEqual(build.public([{'title': 'A', '_jev': {'verdict': 'ERROR'}}]), [{'title': 'A'}])

    def test_own_places_come_first_and_nearby_is_capped(self):
        def place(name, where, off, **k):
            return dict({'name': name, 'where': where, 'lat': 38.678 + off, 'lon': -121.174}, **k)
        places = [place('far', 'Folsom', .1), place('near', 'Old Town', .05, city='Folsom'),
                  place('west', 'West Folsom', .01)]
        places += [place('other%d' % i, 'Park, Sacramento', .02) for i in range(20)]
        local, nearby = build.pick_places(self.TOWN, places, 12)
        self.assertEqual([p['name'] for _, p in local], ['near', 'far'])
        self.assertEqual(nearby[0][1]['name'], 'west')
        self.assertEqual(len(nearby), 10)

    def test_calendar_page_lists_what_its_jsonld_describes(self):
        def e(title, date, city='Folsom', **k):
            return ev(title, date, city=city, region='sac', ages='All ages', blurb='', **k)
        dated = [e('Past', '2027-01-04'), e('Elsewhere', '2027-01-06', city='Galt', time='09:00'),
                 e('Tale & Song', '2027-01-06', time='10:30', until='11:00', price='Free'),
                 e('Too late', '2027-01-19')]
        with on('2027-01-05'):
            page = build.calendar_page(self.TOWN, build.load('places.json'), [], dated, 'https://x/')
        listed, later = page.split('<template')
        self.assertEqual(page.count('<h1'), 1)
        self.assertEqual(re.findall('<h3><a [^>]*>(.*?)</a></h3>', listed), ['Tale &amp; Song', 'Elsewhere'])
        self.assertIn('Too late', later)
        self.assertIn('10:30–11 am', listed)
        self.assertIn('<p>Nature Center</p><p>All&nbsp;ages&nbsp;&middot; Free</p>', listed)
        self.assertEqual(page.count('"@type": "Event"'), 2)

    def test_a_day_with_two_of_the_same_event_keeps_both_links(self):
        e = [ev('Story', time=t, region='sac', city='Folsom') for t in ('13:00', '09:00')]
        ((_, on_day),) = build.town_days(self.TOWN, [], e, ['2027-01-09'])
        self.assertEqual([(x['time'], x['id']) for x in on_day],
                         [('09:00', '2027-01-09-story-nature-center'), ('13:00', '2027-01-09-story-nature-center-2')])

    def test_ages_an_event_suits(self):
        for ages, bands in (('0-5', '0-2 3-5'), ('6-15 (5 & under area too)', '0-2 3-5 6-9 10+'), ('7+', '6-9 10+'),
                            ('Babies 0–18 mo', '0-2'), ('All ages', '0-2 3-5 6-9 10+'), ('Grown-ups', '0-2 3-5 6-9 10+')):
            self.assertEqual(build.event_ages(ages), bands, ages)


class Output(unittest.TestCase):
    def test_page_problems(self):
        with on('2027-01-10'):
            for page in ('<a id="x"></a><b id="x"></b>',
                         '<i data-ends="2027-01-09"></i>',
                         '<article class="tile" id="event=x"><h3><a href="#">Closed for Winter Hours</a></h3></article>',
                         '<script type="application/ld+json">\n[{"@type": "Event", "name": "Walk (Sold Out)"}]\n</script>',
                         '<b id="clTotal">3 classes</b>'):
                self.assertTrue(build.page_problems('p', page), page)
            self.assertEqual(build.page_problems('p', '<i id="x" data-ends="2027-01-10"></i>'), [])

    def test_place_notices_and_closures_expire(self):
        p = dict(build.load('places.json')[-1], status='closed', reopens='2027-02-05',
                 last_checked='2026-12-28', notice={'text': 'Bike park shut.', 'until': '2027-01-04'})
        with on('2027-01-04'):
            card = build.place_card(p)
            self.assertIn('Closed for the season &middot; reopens Feb 5, 2027', card)
            self.assertIn('Bike park shut.', card)
        with on('2027-02-05'):
            card = build.place_card(p)
            self.assertNotIn('Closed for the season', card)
            self.assertNotIn('Bike park shut.', card)


if __name__ == '__main__':
    unittest.main()
