"""python3 -m unittest discover -s tests  (from the project root)

No network: TMDB stays off.
"""
import json
from pathlib import Path
import os
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from unittest import mock

os.environ['MOVIESHEET_QUIET'] = '1'
os.environ.pop('TMDB_TOKEN', None)

from app import db, i18n, logic, netflix, notify, seed, server, tmdb  # noqa: E402

MEMBERS = ['Alex', 'Kim', 'Robin']
PEOPLE = MEMBERS + ['Jo']


def fill(con):
    for title, year, genres, rating, viewings, ratings, watch in seed.DEMO:
        mid = db.add_movie(con, title, year, {'title': title, 'year': year, 'genres': genres, 'tmdb_rating': rating})
        for name in watch:
            db.set_want(con, mid, name, True)
        for present, day, note in viewings:
            db.add_viewing(con, mid, present, day, note)
        for person, stars in ratings.items():
            db.set_rating(con, mid, person, stars)


class LogicTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = db.connect(os.path.join(self.tmp.name, 'f.db'))
        db.seed_people(self.con, PEOPLE)
        fill(self.con)
        self.movies = db.movies(self.con)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def film(self, title):
        return next(m for m in db.movies(self.con) if m['title'] == title)

    def test_recommendations_skip_seen_and_explain(self):
        rec = logic.recommend(self.movies, ['Alex', 'Robin'])
        titles = [i['title'] for i in rec['items']]
        self.assertNotIn('Ratatouille', titles, 'seen with Robin')
        self.assertNotIn('Interstellar', titles, 'Alex has seen it')
        self.assertNotIn('Wonka', titles, 'Robin has seen it, without Alex')
        self.assertEqual('Der gestiefelte Kater: Der letzte Wunsch', titles[0], 'both want it, high rating, liked genres')
        self.assertTrue(all(i['reasons'] for i in rec['items']))
        dune = next(i for i in rec['items'] if i['title'] == 'Dune')
        self.assertIn({'type': 'wants', 'names': ['Robin']}, dune['reasons'], 'one of the two wants it')

    def test_recommendations_for_a_group_without_alex(self):
        rec = logic.recommend(self.movies, ['Kim', 'Robin'])
        titles = [i['title'] for i in rec['items']]
        self.assertEqual(['Kim', 'Robin'], rec['who'])
        self.assertNotIn('Wonka', titles)
        self.assertIn('Oben', titles)
        self.assertEqual(8.62, rec['average'], 'evenings with both there: Wonka and the three with everyone')

    def test_nobody_gets_titles_that_belong_only_to_others(self):
        oldboy = db.add_movie(self.con, 'Oldboy', 2003, {'title': 'Oldboy', 'tmdb_rating': 8.2})
        db.add_viewing(self.con, oldboy, ['Alex'], None)
        nur_er = db.add_movie(self.con, 'Nur Alex will', 2020, {'title': 'Nur Alex will', 'tmdb_rating': 9.0})
        db.set_want(self.con, nur_er, 'Alex', True)
        frei = db.add_movie(self.con, 'Ohne Bezug', 2020, {'title': 'Ohne Bezug', 'tmdb_rating': 7.0})
        titles = lambda who: [i['title'] for i in logic.recommend(db.movies(self.con), who)['items']]
        robin = titles(['Robin'])
        self.assertNotIn('Oldboy', robin, 'only Alex saw it')
        self.assertNotIn('Nur Alex will', robin)
        self.assertNotIn('Die Truman Show', robin, 'on Alex\'s list only')
        self.assertIn('Dune', robin, 'their own wish')
        self.assertIn('Ohne Bezug', robin, 'nobody claimed it yet')
        self.assertIn('Nur Alex will', titles(['Alex', 'Robin']), 'Alex is part of the group')
        self.assertTrue(frei)

    def test_recommendations_prefer_own_streaming(self):
        truman = self.film('Die Truman Show')
        netflix = {'id': 8, 'name': 'Netflix', 'logo': None}
        without = logic.recommend(self.movies, MEMBERS)
        with_p = logic.recommend(self.movies, MEMBERS, {truman['id']: {'watch': [netflix], 'shop': None}})
        score = lambda r: next(i['score'] for i in r['items'] if i['title'] == 'Die Truman Show')
        self.assertAlmostEqual(score(without) + 0.5, score(with_p))
        self.assertEqual([netflix], next(i for i in with_p['items'] if i['title'] == 'Die Truman Show')['providers'])

    def test_rewatch_to_show_it_to_someone(self):
        interstellar = self.film('Interstellar')  # seen by Alex and Kim
        titles = lambda who: [i['title'] for i in logic.recommend(db.movies(self.con), who)['items']]
        self.assertNotIn('Interstellar', titles(['Alex', 'Robin']), 'Alex has seen it and does not want it again')
        db.set_want(self.con, interstellar['id'], 'Alex', True)
        rec = logic.recommend(db.movies(self.con), ['Alex', 'Robin'])
        item = next(i for i in rec['items'] if i['title'] == 'Interstellar')
        self.assertEqual(['Alex'], item['rewatch'])
        self.assertIn({'type': 'again', 'names': ['Alex']}, item['reasons'])
        self.assertNotIn('Interstellar', titles(['Robin']), 'still his father\'s tip, not one for Robin alone')
        self.assertNotIn('Interstellar', titles(['Alex', 'Kim', 'Robin']), 'Kim has seen it and was not asked')
        summary = logic.summary(db.movie(self.con, interstellar['id']))
        self.assertEqual((['Alex'], ['Alex', 'Kim']), (summary['rewatch'], summary['seen_by']))
        db.add_viewing(self.con, interstellar['id'], ['Alex', 'Robin'], '2026-12-04')
        self.assertEqual([], db.movie(self.con, interstellar['id'])['wanted_by'], 'the rewatch clears the wish')

    def test_viewing_clears_the_wishes_of_those_who_were_there(self):
        oben = self.film('Oben')
        db.add_viewing(self.con, oben['id'], ['Alex', 'Robin'], '2026-11-29')
        self.assertEqual(['Kim'], db.movie(self.con, oben['id'])['wanted_by'], 'Kim still wants it')

    def test_any_combination_can_watch(self):
        truman = self.film('Die Truman Show')
        for present in (['Robin'], ['Kim', 'Robin'], ['Alex']):
            db.add_viewing(self.con, truman['id'], present, '2026-11-30')
        self.assertEqual([['Robin'], ['Kim', 'Robin'], ['Alex']][::-1], [v['present'] for v in self.film('Die Truman Show')['viewings']])
        with self.assertRaises(ValueError):
            db.add_viewing(self.con, truman['id'], [], '2026-11-30')
        with self.assertRaises(ValueError):
            db.add_viewing(self.con, truman['id'], ['Oma'], '2026-11-30')

    def add_series(self, title, seasons, tmdb_id=None):
        return db.add_movie(self.con, title, 2022, {'title': title, 'tmdb_id': tmdb_id, 'genres': ['Drama'],
                                                    'seasons': seasons, 'series_status': 'Returning Series'}, 'serie')

    def test_series_seasons_wishes_and_new_seasons(self):
        sid = self.add_series('Severance', 2)
        db.set_want(self.con, sid, 'Alex', True)
        db.set_want(self.con, sid, 'Kim', True)
        db.add_viewing(self.con, sid, ['Alex', 'Kim'], '2026-01-10', season=1)
        m = db.movie(self.con, sid)
        self.assertEqual(['Alex', 'Kim'], m['wanted_by'], 'season 2 is still to come')
        self.assertEqual([], logic.rewatchers(m), 'going on is not watching again')
        self.assertEqual((2, 2), logic.new_seasons(m, ['Alex', 'Kim']), 'season 2 is out and not seen yet')
        db.add_viewing(self.con, sid, ['Alex', 'Kim'], '2026-03-10', season=2)
        self.assertEqual([], db.movie(self.con, sid)['wanted_by'], 'caught up')
        db.update_series(self.con, sid, {'seasons': 3, 'series_status': 'Returning Series'})
        m = db.movie(self.con, sid)
        self.assertEqual((3, 3), logic.new_seasons(m, ['Alex', 'Kim']))
        self.assertEqual((3, 3), logic.new_seasons(m, ['Alex']))
        self.assertIsNone(logic.new_seasons(m, ['Robin']), 'Robin never started it')
        rec = logic.recommend(db.movies(self.con), ['Alex', 'Kim'])
        sev = next(i for i in rec['items'] if i['title'] == 'Severance')
        self.assertIn({'type': 'new_seasons', 'first': 3, 'last': 3}, sev['reasons'])
        self.assertTrue(sev['on_watchlist'], 'a new season counts like a wish')

    def test_season_rules(self):
        sid = self.add_series('Dark', 3)
        film = self.movies[0]['id']
        for movie_id, season in ((sid, None), (sid, 0), (sid, 4), (sid, True), (film, 1)):
            with self.assertRaises(ValueError, msg=(movie_id, season)):
                db.add_viewing(self.con, movie_id, MEMBERS, '2026-11-30', season=season)
        db.add_viewing(self.con, self.add_series('Ohne TMDB', None), MEMBERS, None, season=2)

    def test_same_tmdb_id_as_film_and_series(self):
        a = db.add_movie(self.con, 'X', None, {'title': 'X', 'tmdb_id': 4242})
        b = db.add_movie(self.con, 'Y', None, {'title': 'Y', 'tmdb_id': 4242}, 'serie')
        self.assertNotEqual(a, b)
        self.assertEqual(a, db.add_movie(self.con, 'X', None, {'title': 'X', 'tmdb_id': 4242}), 'same kind: no duplicate')

    def test_viewing_without_a_day(self):
        truman = self.film('Die Truman Show')
        db.add_viewing(self.con, truman['id'], ['Alex'], None)
        db.add_viewing(self.con, truman['id'], ['Alex'], '2026-02-01')
        m = self.film('Die Truman Show')
        self.assertEqual(['2026-02-01', None], [v['watched_on'] for v in m['viewings']], 'undated last')
        self.assertEqual('2026-02-01', logic.summary(m)['last_watched'])
        rec = logic.recommend(db.movies(self.con), ['Alex'])
        self.assertNotIn('Die Truman Show', [i['title'] for i in rec['items']], 'counts as seen')

    def test_rating_can_be_taken_back(self):
        oben = self.film('Oben')
        db.set_rating(self.con, oben['id'], 'Robin', 7)
        db.set_rating(self.con, oben['id'], 'Robin', None)
        self.assertEqual([], self.film('Oben')['ratings'])
        for bad in (0, 11, 7.5, True, '8'):
            with self.assertRaises(ValueError, msg=bad):
                db.set_rating(self.con, oben['id'], 'Robin', bad)

    def test_a_new_database_starts_without_people(self):
        con = db.connect(os.path.join(self.tmp.name, 'new.db'))
        self.assertEqual([], db.people(con), 'the page asks for them on the first start')
        db.add_person(con, 'Jo')
        self.assertEqual(['Jo'], [p['name'] for p in db.people(con)])
        con.close()

    def test_people_are_added_hidden_renamed_and_deleted(self):
        jo = db.person_by_name(self.con, 'Jo')['id']
        for bad in ('', ' ', 'robin', 'A, B', 'x' * 31):
            with self.assertRaises(ValueError, msg=bad):
                db.add_person(self.con, bad)
        oma = db.add_person(self.con, ' Oma ')
        self.assertEqual('Oma', db.people(self.con)[-1]['name'])
        db.update_person(self.con, oma, hidden=True)
        self.assertNotIn('Oma', [p['name'] for p in db.people(self.con, with_hidden=False)])
        db.update_person(self.con, oma, name='Uroma')
        self.assertTrue(db.people(self.con)[-1]['hidden'], 'renaming keeps hidden')
        # Robin: one evening alone, one with others, a wish and a rating.
        truman = self.film('Die Truman Show')['id']
        db.add_viewing(self.con, truman, ['Robin'], None)
        db.add_viewing(self.con, truman, ['Robin', 'Kim'], '2026-11-30')
        db.set_want(self.con, self.film('Oben')['id'], 'Jo', True)
        robin = db.person_by_name(self.con, 'Robin')['id']
        before = db.person_usage(self.con, robin)
        self.assertEqual({'wants': 3, 'ratings': 6, 'viewings': 9}, before)
        db.delete_person(self.con, robin)
        self.assertEqual([['Kim']], [v['present'] for v in self.film('Die Truman Show')['viewings']], 'the evening alone is gone')
        self.assertFalse(any(r['person'] == 'Robin' for m in db.movies(self.con) for r in m['ratings']))
        self.assertEqual([], self.con.execute('PRAGMA foreign_key_check').fetchall())
        with self.assertRaises(LookupError):
            db.delete_person(self.con, robin)
        for n in ('Alex', 'Kim'):
            db.update_person(self.con, db.person_by_name(self.con, n)['id'], hidden=True)
        with self.assertRaises(ValueError, msg='the last visible one stays'):
            db.update_person(self.con, jo, hidden=True)
        with self.assertRaises(ValueError):
            db.delete_person(self.con, jo)

    def test_duplicates_by_title(self):
        hdr = self.film('Der Herr der Ringe: Die Gefährten')
        self.assertTrue(logic.same_title(hdr, 'der herr der ringe - die gefahrten'))
        self.assertTrue(logic.same_title(hdr, 'Der Herr der Ringe: Die Gefährten', 2001, 'film'))
        self.assertFalse(logic.same_title(hdr, 'Der Herr der Ringe: Die Gefährten', 1978))
        self.assertFalse(logic.same_title(hdr, 'Der Herr der Ringe: Die Gefährten', None, 'serie'))
        hits = logic.library_matches(db.movies(self.con), 'Der Her')
        self.assertEqual(['Der Herr der Ringe: Die Gefährten'], [h['title'] for h in hits])
        self.assertEqual((['Alex', 'Robin'], '2026-08-08'), (hits[0]['seen_by'], hits[0]['last_watched']))
        self.assertEqual([], logic.library_matches(db.movies(self.con), 'De'), 'too short')
        self.assertEqual(['Dune'], [h['title'] for h in logic.library_matches(db.movies(self.con), 'dune')])

    def test_day_is_a_calendar_day(self):
        with self.assertRaises(Exception):
            db.add_viewing(self.con, self.movies[0]['id'], MEMBERS, '2026-11-29T20:00:00Z')


OLD_LAYOUT = """
CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE circle (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, name TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0);
CREATE TABLE circle_member (circle_id INTEGER NOT NULL REFERENCES circle(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE, PRIMARY KEY (circle_id, person_id));
CREATE TABLE movie (id INTEGER PRIMARY KEY, tmdb_id INTEGER UNIQUE, title TEXT NOT NULL, original_title TEXT, year INTEGER,
  runtime INTEGER, genres TEXT NOT NULL DEFAULT '[]', overview TEXT, poster_path TEXT, tmdb_rating REAL, added_at TEXT NOT NULL);
CREATE TABLE viewing (id INTEGER PRIMARY KEY, movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  circle_id INTEGER NOT NULL REFERENCES circle(id), watched_on TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL);
CREATE INDEX viewing_circle ON viewing(circle_id, watched_on);
CREATE TABLE watchlist (movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  circle_id INTEGER NOT NULL REFERENCES circle(id) ON DELETE CASCADE, added_at TEXT NOT NULL, PRIMARY KEY (movie_id, circle_id));
INSERT INTO person VALUES (1, 'Alex'), (2, 'Kim'), (3, 'Robin');
INSERT INTO circle VALUES (1, 'gemeinsam', 'Gemeinsam', 0), (2, 'mit-robin', 'Mit Robin', 1), (3, 'mit-kim', 'Mit Kim', 2);
INSERT INTO circle_member VALUES (1, 1), (1, 2), (1, 3), (2, 1), (2, 3), (3, 1), (3, 2);
INSERT INTO movie(id, title, added_at) VALUES (1, 'Mit Robin gesehen', 'x'), (2, 'Auf zwei Listen', 'x');
INSERT INTO viewing VALUES (7, 1, 2, '2026-02-07', 'Notiz', 'x'), (8, 1, 1, '2026-03-01', NULL, 'x');
INSERT INTO watchlist VALUES (2, 2, 'x'), (2, 3, 'x');
"""


class MigrationTest(unittest.TestCase):
    """A database from before 01.12.2026: fixed circles, a list per circle."""

    def test_answers_from_the_first_catchup_release_stay_neutral(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'skip.db')
            con = db.connect(path)
            db.seed_people(con, PEOPLE)
            con.executescript("""
DROP TABLE skip;
CREATE TABLE skip (person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('film', 'serie')), tmdb_id INTEGER NOT NULL, added_at TEXT NOT NULL,
  PRIMARY KEY (person_id, kind, tmdb_id));
INSERT INTO skip VALUES (1, 'film', 5, '2026-12-04T14:00:00+00:00');
""")
            con.close()
            con = db.connect(path)
            self.assertEqual([('film', 5, 'unseen', None)], [(r['kind'], r['tmdb_id'], r['reason'], r['title']) for r in db.answers(con, 1)])
            con.close()

    def test_circles_become_the_people_who_were_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'old.db')
            old = sqlite3.connect(path)
            old.executescript(OLD_LAYOUT)
            old.close()
            for _ in range(2):  # the second start must change nothing
                con = db.connect(path)
                tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                self.assertFalse({'circle', 'circle_member', 'watchlist', 'viewing_new'} & tables, tables)
                self.assertNotIn('circle_id', [r['name'] for r in con.execute('PRAGMA table_info(viewing)')])
                self.assertEqual('film', db.movie(con, 1)['kind'], 'old titles are films')
                self.assertEqual(MEMBERS, [p['name'] for p in db.people(con)], 'the people of an old database stay')
                self.assertFalse(any(p['hidden'] for p in db.people(con)))
                self.assertIsNone(db.movie(con, 1)['fsk'], 'FSK not fetched yet')
                self.assertTrue({'reason', 'title', 'year', 'poster_path'} <= {r['name'] for r in con.execute('PRAGMA table_info(skip)')})
                db.add_viewing(con, 1, ['Robin'], None)  # the day is optional after the migration
                con.execute('DELETE FROM viewing WHERE watched_on IS NULL')
                con.commit()
                m = db.movie(con, 1)
                self.assertEqual([(8, MEMBERS, None), (7, ['Alex', 'Robin'], 'Notiz')],
                                 [(v['id'], v['present'], v['note']) for v in m['viewings']])
                self.assertEqual(MEMBERS, db.movie(con, 2)['wanted_by'], 'two lists join into the union of their members')
                self.assertTrue(con.execute('PRAGMA foreign_keys').fetchone()[0])
                self.assertEqual([], con.execute('PRAGMA foreign_key_check').fetchall())
                db.delete_movie(con, 1)
                self.assertEqual(0, con.execute('SELECT COUNT(*) FROM viewing_person').fetchone()[0], 'cascade still works')
                con.close()
                old = sqlite3.connect(path)  # put film 1 back for the second round
                old.executescript("INSERT INTO movie(id, title, added_at) VALUES (1, 'Mit Robin gesehen', 'x');"
                                  "INSERT INTO viewing(id, movie_id, watched_on, note, created_at) VALUES (7, 1, '2026-02-07', 'Notiz', 'x'), (8, 1, '2026-03-01', NULL, 'x');"
                                  "INSERT INTO viewing_person VALUES (7, 1), (7, 3), (8, 1), (8, 2), (8, 3);")
                old.close()


def P(i, n):
    return {'id': i, 'name': n, 'logo': None}


class OffersTest(unittest.TestCase):
    NETFLIX, NETFLIX_ADS, ZDF, JOYN = P(8, 'Netflix'), P(1796, 'Netflix Standard with Ads'), P(537, 'ZDF'), P(304, 'Joyn')
    APPLE, AMAZON, PARA, PARA_AMZ = P(2, 'Apple TV Store'), P(10, 'Amazon Video'), P(531, 'Paramount Plus'), P(582, 'Paramount+ Amazon Channel')

    def payload(self, **kw):
        return {k: kw.get(k, []) for k in ('flatrate', 'free', 'ads', 'rent', 'buy')}

    def prefs(self, mine=(), stores=(), free_all=False, buy=False):
        return {'mine': set(mine), 'stores': set(stores), 'free_all': free_all, 'buy': buy}

    def test_families_and_categories(self):
        payloads = [self.payload(flatrate=[self.NETFLIX, self.NETFLIX_ADS], rent=[self.APPLE], buy=[self.APPLE, self.AMAZON]),
                    self.payload(flatrate=[self.PARA_AMZ], free=[self.ZDF], ads=[self.JOYN], rent=[self.APPLE])]
        catalog = [self.PARA, P(9999, 'Nischenkino'), P(9998, 'Irgendwas Store'), P(283, 'Crunchyroll'),
                   P(2660, 'Wow Fiction Amazon Channel'), P(286, 'ZDF Herzkino Amazon Channel'), P(2281, 'Wild West Amzon Channel')]
        payloads.append(self.payload(flatrate=[P(2660, 'Wow Fiction Amazon Channel')]))
        payloads.append(self.payload(ads=[P(35, 'Rakuten TV')], rent=[P(35, 'Rakuten TV')]))
        payloads.append(self.payload(rent=[P(35, 'Rakuten TV')]))
        out = {g['name']: g for g in logic.group_providers(catalog, payloads)}
        self.assertEqual([8, 1796], out['Netflix']['ids'], 'one entry for every Netflix variant')
        self.assertEqual(([531, 582], 'abo', 1), (out['Paramount Plus']['ids'], out['Paramount Plus']['category'], out['Paramount Plus']['titles']))
        self.assertEqual(('free', 'free', 'store', 'store'), tuple(out[n]['category'] for n in ('ZDF', 'Joyn', 'Apple TV Store', 'Amazon Video')))
        self.assertEqual(('other', 'store'), (out['Nischenkino']['category'], out['Irgendwas Store']['category']))
        self.assertEqual('abo', out['Crunchyroll']['category'], 'a known subscription without titles')
        rakuten = out['Rakuten TV']
        self.assertEqual(('store', ['free'], 2, 1), (rakuten['category'], rakuten['also'], rakuten['counts']['store'], rakuten['counts']['free']))
        self.assertEqual([], out['Netflix']['also'])
        self.assertEqual(['channel'] * 3, [out[n]['category'] for n in
                                           ('Wow Fiction Amazon Channel', 'ZDF Herzkino Amazon Channel', 'Wild West Amzon Channel')])
        self.assertEqual('Apple TV Store', logic.group_providers(catalog, payloads)[0]['name'], 'the most titles first')

    def test_matching_own_services_then_shops(self):
        p = self.payload(flatrate=[self.PARA_AMZ], ads=[self.JOYN], rent=[self.AMAZON, self.APPLE], buy=[self.APPLE])
        self.assertEqual([self.PARA_AMZ['id']], [x['id'] for x in logic.match_offers(p, self.prefs(mine={'paramount+'}))['watch']],
                         'Paramount+ ticked covers its Amazon channel')
        self.assertEqual([{**self.JOYN, 'free': True}], logic.match_offers(p, self.prefs(free_all=True))['watch'])
        self.assertEqual({'watch': [], 'shop': None}, logic.match_offers(p, self.prefs()), 'shops only when wanted')
        shop = logic.match_offers(p, self.prefs(buy=True))['shop']
        self.assertEqual(([10, 2], [2]), ([x['id'] for x in shop['rent']], [x['id'] for x in shop['buy']]), 'no shop ticked: all')
        shop = logic.match_offers(p, self.prefs(buy=True, stores={'appletvstore'}))['shop']
        self.assertEqual([2], [x['id'] for x in shop['rent']])
        self.assertIsNone(logic.match_offers(p, self.prefs(mine={'paramount+'}, buy=True))['shop'], 'streams anyway')
        groups = logic.offer_groups(p, self.prefs(mine={'paramount+'}, stores={'amazonvideo'}))
        self.assertEqual([True], [x['mine'] for x in groups['abo']])
        self.assertEqual([True, False], [x['mine'] for x in groups['rent']])
        self.assertEqual([False], [x['mine'] for x in groups['free']])


class FskTest(unittest.TestCase):
    def test_theatrical_release_first_and_empty_when_unknown(self):
        from app import tmdb
        film = {'release_dates': {'results': [
            {'iso_3166_1': 'US', 'release_dates': [{'type': 3, 'certification': 'R'}]},
            {'iso_3166_1': 'DE', 'release_dates': [{'type': 1, 'certification': ''}, {'type': 4, 'certification': '18'},
                                                   {'type': 3, 'certification': '16'}]}]}}
        self.assertEqual('16', tmdb._age_rating(film, 'film'))
        self.assertEqual('', tmdb._age_rating({'release_dates': {'results': []}}, 'film'))
        self.assertEqual('12', tmdb._age_rating({'content_ratings': {'results': [{'iso_3166_1': 'DE', 'rating': '12'}]}}, 'serie'))
        self.assertEqual('', tmdb._age_rating({}, 'serie'))

    def test_rating_ladder_lowest_first_without_not_rated(self):
        certs = {'certifications': {'US': [{'certification': 'R', 'order': 4}, {'certification': 'NR', 'order': 0},
                                           {'certification': 'G', 'order': 1}]}}
        with mock.patch.object(tmdb, '_get', return_value=certs), mock.patch.object(tmdb, 'REGION', 'US'):
            self.assertEqual(['G', 'R'], tmdb.ratings('film'))

    def test_limits_follow_the_ladder(self):
        ladder = ['0', '6', '12', '16', '18']
        self.assertEqual([True, True, False, False], [logic.within(r, '12', ladder) for r in ('6', '12', '16', '')])
        self.assertTrue(logic.within('', None, ladder), 'no limit lets everything through')
        self.assertFalse(logic.within('12', 'PG-13', ladder), 'a limit not on the ladder lets nothing through')
        people = [{'name': 'Kim', 'max_rating': '12'}, {'name': 'Robin', 'max_rating': '6'},
                  {'name': 'Jo', 'max_rating': '6'}, {'name': 'Alex', 'max_rating': None}]
        self.assertEqual(('6', ['Robin', 'Jo']), logic.age_limit(people, ['Kim', 'Robin', 'Jo'], ladder))
        self.assertEqual(('12', ['Kim']), logic.age_limit(people, ['Kim', 'Alex'], ladder))
        self.assertEqual((None, []), logic.age_limit(people, ['Alex'], ladder))

    def test_trailer_in_the_language_first(self):
        vids = {'results': [{'site': 'YouTube', 'type': 'Teaser', 'key': 'de-teaser', 'iso_639_1': 'de'},
                            {'site': 'YouTube', 'type': 'Trailer', 'key': 'en-trailer', 'iso_639_1': 'en', 'official': True},
                            {'site': 'Vimeo', 'type': 'Trailer', 'key': 'vimeo', 'iso_639_1': 'de'},
                            {'site': 'YouTube', 'type': 'Trailer', 'key': 'de-trailer', 'iso_639_1': 'de'}]}
        with mock.patch.object(tmdb, '_get', return_value=vids), mock.patch.object(tmdb, 'LANGUAGE', 'de-DE'):
            self.assertEqual('https://www.youtube.com/watch?v=de-trailer', tmdb.trailer(1))
        with mock.patch.object(tmdb, '_get', return_value={'results': []}):
            self.assertIsNone(tmdb.trailer(1))

    def test_paired_series_genres_count_as_film_genres(self):
        lists = {'film': {28: 'Action', 12: 'Abenteuer', 18: 'Drama'}, 'serie': {10759: 'Action & Adventure', 18: 'Drama'}}
        with mock.patch.object(tmdb, 'genre_list', lists.get), mock.patch.dict(tmdb.GENRE_NAMES, clear=True):
            self.assertEqual(['Action', 'Abenteuer', 'Drama'], tmdb.genres([10759, 18, 28, 99], 'serie'))


def offers(*flatrate):
    return {'flatrate': [{'id': i, 'name': n, 'logo': None} for i, n in flatrate],
            'free': [], 'ads': [], 'rent': [], 'buy': [], 'link': None}


class KubernetesBaseTest(unittest.TestCase):
    def test_every_app_file_is_in_the_configmap(self):
        import re
        root = Path(__file__).resolve().parent.parent
        kust = (root / 'kustomization.yaml').read_text()
        sources = dict(re.findall(r'^\s+- ([\w.-]+)=(app/\S+)$', kust, re.M))
        items = set(re.findall(r'\{ key: ([\w.-]+), path:', (root / 'deploy/kubernetes/deployment.yaml').read_text()))
        files = {str(f.relative_to(root)) for f in (root / 'app').rglob('*')
                 if f.is_file() and '__pycache__' not in f.parts and f.name != 'seed.py'}
        self.assertEqual(files, set(sources.values()), 'kustomization.yaml configMapGenerator')
        self.assertEqual(set(sources), items, 'volume items in deploy/kubernetes/deployment.yaml')

    @staticmethod
    def annotation_size(files):
        """Bytes a ConfigMap of these files takes in the last-applied
        annotation: JSON as Go writes it (<, > and & as \\u003c and so on),
        binary files in base64."""
        import base64
        data = {}
        for key, path in files.items():
            raw = path.read_bytes()
            try:
                data[key] = raw.decode('utf-8')
            except UnicodeDecodeError:
                data[key] = base64.b64encode(raw).decode()
        escaped = sum(text.count(c) for text in data.values() for c in '<>&')
        return len(json.dumps(data, ensure_ascii=False).encode()) + 5 * escaped

    def test_each_configmap_stays_well_below_the_annotation_limit(self):
        # A client-side apply (kubectl apply -k, Argo CD without
        # ServerSideApply) copies each object into an annotation of at most
        # 262144 bytes. v1.2.4 had every file in one ConfigMap and outgrew it:
        # the sync failed and the pod waited for a ConfigMap that never came.
        import re
        root = Path(__file__).resolve().parent.parent
        groups, name = {}, None
        for line in (root / 'kustomization.yaml').read_text().splitlines():
            if m := re.match(r'^  - name: ([\w-]+)$', line):
                name = m[1]
            elif m := re.match(r'^\s+- ([\w.-]+)=(app/\S+)$', line):
                groups.setdefault(name, {})[m[1]] = root / m[2]
        self.assertEqual({'moviesheet-app', 'moviesheet-static'}, set(groups))
        for name, files in groups.items():
            size = self.annotation_size(files)
            self.assertLess(size, 200_000, f'{name} takes {size} bytes as an annotation: split it further')
        everything = {k: v for files in groups.values() for k, v in files.items()}
        self.assertGreater(self.annotation_size(everything), 250_000,
                           'the measure must catch the single ConfigMap of v1.2.4')


class NoticeTest(unittest.TestCase):
    def test_only_services_that_are_new_count(self):
        prefs = {'mine': {'netflix', 'disney+'}, 'stores': set(), 'free_all': False, 'buy': False}
        self.assertEqual([], logic.newly_available(None, offers((8, 'Netflix')), prefs), 'first look: nothing to compare')
        self.assertEqual(['Netflix'], logic.newly_available(offers((9, 'Amazon Prime Video')), offers((8, 'Netflix')), prefs))
        self.assertEqual([], logic.newly_available(offers((8, 'Netflix')), offers((1796, 'Netflix basic with Ads')), prefs),
                         'another plan of the same service')
        self.assertEqual([], logic.newly_available(offers(), offers((9, 'Amazon Prime Video')), prefs), 'not one of yours')

    def test_started_by_leaves_out_no_interest(self):
        m = {'viewings': [{'present': ['Kim', 'Robin'], 'season': 1}, {'present': ['Alex'], 'season': None}],
             'no_interest': ['Robin']}
        self.assertEqual(['Kim'], logic.started_by(m))

    def test_messages_in_german(self):
        row = lambda i, event, detail, people=('Kim',), title='Dune': {
            'movie_id': i, 'event': event, 'detail': detail, 'people': list(people), 'title': title,
            'kind': 'film', 'poster_path': '/p.jpg', 'created_at': ''}
        self.assertEqual('Kim, Robin und Jo', i18n.join('de', ['Kim', 'Robin', 'Jo']))
        with mock.patch.object(notify, 'PAGE', 'https://filme.example'):
            (msg, covered), (season, _) = notify.messages(
                [row(1, 'available', 'Netflix', ('Kim', 'Robin')), row(1, 'available', 'Disney Plus', ('Kim', 'Robin')),
                 row(2, 'new_season', '3', title='Andor')], 'de')
        self.assertEqual('„Dune“ läuft jetzt bei Netflix und Disney Plus, für Kim und Robin.', msg['message'])
        self.assertEqual(('https://filme.example/#title/1', 'https://image.tmdb.org/t/p/w342/p.jpg', 2),
                         (msg['url'], msg['image'], len(covered)))
        self.assertEqual('„Andor“: Staffel 3 ist da, für Kim.', season['message'])
        many = notify.messages([row(i, 'available', 'Netflix', title=f'T{i}') for i in range(1, 5)], 'de')
        self.assertEqual(1, len(many), 'four titles at once make one message')
        self.assertEqual('4 Titel von euren Merklisten laufen jetzt bei euren Diensten: T1, T2, T3 und T4', many[0][0]['message'])
        self.assertEqual(4, len(many[0][1]))


def mv(i, title, kind='film', year=2000, runtime=100, genres=(), viewings=(), ratings=()):
    return {'id': i, 'title': title, 'year': year, 'kind': kind, 'poster_path': None, 'runtime': runtime,
            'genres': list(genres), 'ratings': [{'person': n, 'stars': s} for n, s in ratings],
            'viewings': [{'watched_on': d, 'present': list(p), 'season': s} for d, p, s in viewings]}


class ReviewTest(unittest.TestCase):
    MOVIES = [
        mv(1, 'Dune', year=2021, runtime=155, genres=['Sci-Fi'], ratings=[('Kim', 10), ('Robin', 4)],
           viewings=[('2026-03-01', ['Kim', 'Robin'], None), ('2026-03-20', ['Kim', 'Robin'], None)]),
        mv(2, 'Heat', year=1995, runtime=170, genres=['Crime'], ratings=[('Alex', 9)],
           viewings=[('2025-12-24', ['Alex', 'Kim'], None)]),
        mv(3, 'Dark', kind='serie', year=2017, runtime=50, genres=['Sci-Fi'], ratings=[('Kim', 8)],
           viewings=[('2026-05-02', ['Kim'], 1), (None, ['Kim'], 2)]),
        mv(4, 'Scream', year=1996, runtime=111, genres=['Horror'], viewings=[(None, ['Alex', 'Kim', 'Robin'], None)]),
    ]

    def test_a_year_counts_only_its_evenings(self):
        r = logic.review(self.MOVIES, 2026)
        self.assertEqual((3, 1, 1, 1, 0), (r['evenings'], r['films'], r['series'], r['seasons'], r['undated']))
        self.assertEqual(5, r['hours'], 'Dune twice, the series not')
        self.assertEqual(['Dark', 'Dune'], [m['title'] for m in r['top']])
        self.assertEqual(['Kim', 'Robin'], [p['name'] for p in r['people']], 'Alex watched nothing in 2026')
        kim = r['people'][0]
        self.assertEqual((3, 2, 9.0, 'Dune'), (kim['evenings'], kim['titles'], kim['average'], kim['favorite']['title']))
        self.assertEqual([{'names': ['Kim', 'Robin'], 'evenings': 2}], r['together'])
        self.assertEqual([('Dune', 'Kim', 'Robin')], [(m['title'], m['high']['person'], m['low']['person']) for m in r['split']])
        self.assertEqual({'month': 3, 'evenings': 2}, r['month'])
        self.assertEqual([('Dune', 2)], [(m['title'], m['times']) for m in r['again']])

    def test_all_time_takes_evenings_without_a_date(self):
        r = logic.review(self.MOVIES)
        self.assertEqual((6, 2, 3, 1, 2), (r['evenings'], r['undated'], r['films'], r['series'], r['seasons']))
        self.assertEqual({'decade': 1990, 'titles': 2}, r['decade'])
        self.assertEqual({'genre': 'Sci-Fi', 'titles': 2}, r['genres'][0])
        self.assertIsNone(r['month'], 'months only within a year')
        self.assertEqual(['Kim', 'Robin'], r['together'][0]['names'])

    def test_favorites_need_more_than_one_rating_when_there_are_enough(self):
        both = [mv(i, f'Both {i}', ratings=[('Kim', 6), ('Robin', 8)], viewings=[(None, ['Kim'], None)]) for i in range(3)]
        one = mv(9, 'Only Kim', ratings=[('Kim', 10)], viewings=[(None, ['Kim'], None)])
        self.assertNotIn('Only Kim', [m['title'] for m in logic.review(both + [one])['top']])
        self.assertEqual('Only Kim', logic.review(both[:2] + [one])['top'][0]['title'], 'too few shared ones: all count')

    def test_an_empty_year(self):
        r = logic.review(self.MOVIES, 1999)
        self.assertEqual((0, [], [], None), (r['evenings'], r['people'], r['top'], r['decade']))


class NetflixTest(unittest.TestCase):
    GERMAN = (
        'Title,Date\n'
        '"Dark: Staffel 2: Endlichkeit","03.12.24"\n'
        '"Dark: Staffel 1: Lügen","02.11.24"\n'
        '"Dark: Staffel 1: Geheimnisse","01.11.24"\n'
        '"Glass Onion: A Knives Out Mystery","05.01.23"\n'
        '"Haus des Geldes: Teil 3: Wir sind zurück","10.10.22"\n'
        '"Stranger Things: Stranger Things 4: Kapitel Eins","01.06.22"\n'
        '"Squid Game: Hölle","02.10.21"\n'
        '"Squid Game: Rotes Licht, grünes Licht","01.10.21"\n'
        '"Adolescence: Limitierte Serie: Folge 1","01.01.21"\n'
        '"Der Schuh des Manitu","24.12.20"\n')

    def test_titles_seasons_and_days(self):
        got = [(e['kind'], e['name'], e['last'], e['seasons']) for e in netflix.parse(self.GERMAN)]
        self.assertEqual([
            ('serie', 'Dark', '2024-12-03', {1: '2024-11-02', 2: '2024-12-03'}),
            ('film', 'Glass Onion: A Knives Out Mystery', '2023-01-05', {}),
            ('serie', 'Haus des Geldes', '2022-10-10', {3: '2022-10-10'}),
            ('serie', 'Stranger Things', '2022-06-01', {4: '2022-06-01'}),
            ('serie', 'Squid Game', '2021-10-02', {1: '2021-10-02'}),
            ('serie', 'Adolescence', '2021-01-01', {1: '2021-01-01'}),
            ('film', 'Der Schuh des Manitu', '2020-12-24', {}),
        ], got)

    def test_date_orders(self):
        self.assertEqual('2024-12-03', netflix._day_parser(['12/3/24', '1/15/24'])('12/3/24'), 'US: month first')
        self.assertEqual('2024-12-25', netflix._day_parser(['25/12/2024', '3/12/2024'])('25/12/2024'), 'a day over 12: day first')
        self.assertEqual('2024-12-03', netflix._day_parser(['2024-12-03'])('2024-12-03'))
        self.assertIsNone(netflix._day_parser(['03.12.24'])('kaputt'))


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.srv = server.make_server(os.path.join(cls.tmp.name, 'api.db'), '127.0.0.1', 0)
        db.seed_people(server.CON, PEOPLE)
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.CON.close()
        cls.tmp.cleanup()

    def call(self, method, path, body=None, lang=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={'Content-Type': 'application/json', **({'Accept-Language': lang} if lang else {})})
        try:
            with urllib.request.urlopen(req) as res:
                return res.status, json.load(res)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_film_evening_end_to_end(self):
        status, m = self.call('POST', '/api/movies', {'title': 'Oben', 'year': 2009, 'wanted_by': MEMBERS})
        self.assertEqual(201, status)
        self.assertEqual(MEMBERS, m['wanted_by'])
        status, m = self.call('POST', f'/api/movies/{m["id"]}/viewings', {'present': MEMBERS, 'watched_on': '2026-11-28'})
        self.assertEqual((200, []), (status, m['wanted_by']))
        for person, stars in (('Robin', 10), ('Kim', 8), ('Alex', 6)):
            self.call('POST', f'/api/movies/{m["id"]}/ratings', {'person': person, 'stars': stars})
        status, m = self.call('POST', f'/api/movies/{m["id"]}/ratings', {'person': 'Alex', 'stars': None})
        self.assertEqual(200, status)
        _, lst = self.call('GET', '/api/movies?status=watched&who=Kim,Robin')
        self.assertEqual({'Robin': 10, 'Kim': 8}, next(i for i in lst['items'] if i['id'] == m['id'])['ratings'])
        self.assertEqual(200, self.call('DELETE', f'/api/movies/{m["id"]}')[0])

    def test_review_by_year(self):
        _, m = self.call('POST', '/api/movies', {'title': 'Rückblicktest'})
        self.call('POST', f'/api/movies/{m["id"]}/viewings', {'present': ['Kim'], 'watched_on': '2024-02-03'})
        _, r = self.call('GET', '/api/review?year=2024')
        self.assertEqual((2024, 1, 'Kim'), (r['year'], r['evenings'], r['people'][0]['name']))
        self.assertIn({'year': 2024, 'evenings': 1}, r['years'])
        self.assertIn({'year': 2024, 'evenings': 1}, self.call('GET', '/api/state')[1]['years'])
        self.assertIsNone(self.call('GET', '/api/review?year=x')[1]['year'], 'anything else: all time')
        self.call('DELETE', f'/api/movies/{m["id"]}')

    def test_netflix_history(self):
        history = ('Title,Date\n"Netflixserie: Staffel 2: B","03.12.24"\n"Netflixserie: Staffel 1: A","01.11.24"\n'
                   '"Netflixfilm","05.01.23"\n"Gibt es nicht","04.01.23"\n')
        known = {('serie', 'Netflixserie'): 9101, ('film', 'Netflixfilm'): 9102}

        def find(name, kind):
            i = known.get((kind, name))
            return {'kind': kind, 'tmdb_id': i, 'title': name, 'original_title': name, 'year': 2020, 'poster_path': None} if i else None

        def details(tmdb_id, kind):
            name = next(n for (k, n), i in known.items() if i == tmdb_id)
            return {'kind': kind, 'tmdb_id': tmdb_id, 'title': name, 'year': 2020, 'genres': [], 'seasons': 3 if kind == 'serie' else None}

        with mock.patch.object(tmdb, 'enabled', return_value=True), mock.patch.object(tmdb, 'find', side_effect=find), \
                mock.patch.object(tmdb, 'details', side_effect=details):
            status, preview = self.call('POST', '/api/import/netflix', {'person': 'Kim', 'csv': history})
            self.assertEqual(200, status)
            by = {i['name']: i for i in preview['items']}
            self.assertEqual(('new', [1, 2]), (by['Netflixserie']['status'], [s['season'] for s in by['Netflixserie']['seasons']]))
            self.assertEqual(('missing', None), (by['Gibt es nicht']['status'], by['Gibt es nicht']['match']))
            chosen = [{**i['match'], 'last': i['last'], 'seasons': i['seasons']} for i in preview['items'] if i['match']]
            self.assertEqual((200, {'titles': 2, 'viewings': 3}),
                             self.call('POST', '/api/import/netflix/apply', {'person': 'Kim', 'items': chosen}))
            self.assertEqual({'titles': 0, 'viewings': 0},
                             self.call('POST', '/api/import/netflix/apply', {'person': 'Kim', 'items': chosen})[1], 'already there')
            _, preview = self.call('POST', '/api/import/netflix', {'person': 'Kim', 'csv': history})
            self.assertEqual({'seen'}, {i['status'] for i in preview['items'] if i['match']})
        _, lst = self.call('GET', '/api/movies?status=watched&who=Kim')
        film = next(m for m in lst['items'] if m['title'] == 'Netflixfilm')
        self.assertEqual('2023-01-05', film['last_watched'])
        for m in lst['items']:
            if m['title'] in ('Netflixfilm', 'Netflixserie'):
                self.call('DELETE', f'/api/movies/{m["id"]}')

    def test_adding_a_title_twice_adds_only_the_wish(self):
        _, first = self.call('POST', '/api/movies', {'title': 'Zweimal', 'year': 2020, 'wanted_by': ['Robin']})
        status, again = self.call('POST', '/api/movies', {'title': 'zweimal', 'wanted_by': ['Kim']})
        self.assertEqual((200, True, first['id']), (status, again['existing'], again['id']))
        self.assertEqual(['Kim', 'Robin'], again['wanted_by'])
        status, other = self.call('POST', '/api/movies', {'title': 'Zweimal', 'year': 1990})
        self.assertEqual(201, status, 'another year is another film')
        _, hits = self.call('GET', '/api/library-match?q=Zweim')
        self.assertEqual({first['id'], other['id']}, {h['id'] for h in hits['items']})
        for i in (first['id'], other['id']):
            self.call('DELETE', f'/api/movies/{i}')

    def test_search_says_seen_or_listed(self):
        _, seen = self.call('POST', '/api/movies', {'title': 'Suchtest gesehen'})
        self.call('POST', f'/api/movies/{seen["id"]}/viewings', {'present': ['Robin']})
        _, listed = self.call('POST', '/api/movies', {'title': 'Suchtest Liste', 'wanted_by': ['Robin']})
        _, other = self.call('POST', '/api/movies', {'title': 'Suchtest Kim', 'wanted_by': ['Kim']})
        _, res = self.call('GET', '/api/movies?status=all&who=Robin&q=suchtest')
        flags = {i['title']: (i['seen'], i['listed']) for i in res['items']}
        self.assertEqual({'Suchtest gesehen': (True, False), 'Suchtest Liste': (False, True), 'Suchtest Kim': (False, False)}, flags)
        for m in (seen, listed, other):
            self.call('DELETE', f'/api/movies/{m["id"]}')

    def test_people_through_the_api(self):
        status, st = self.call('POST', '/api/people', {'name': 'Gast'})
        self.assertEqual(200, status)
        gast = next(p for p in st['people'] if p['name'] == 'Gast')
        self.assertEqual({'wants': 0, 'ratings': 0, 'viewings': 0}, gast['usage'])
        self.assertEqual(400, self.call('POST', '/api/people', {'name': 'gast'})[0])
        _, st = self.call('PUT', f'/api/people/{gast["id"]}', {'hidden': True})
        self.assertTrue(next(p for p in st['people'] if p['name'] == 'Gast')['hidden'])
        _, rec = self.call('GET', '/api/recommendations')
        self.assertNotIn('Gast', rec['who'], 'hidden people are not in the default group')
        self.assertEqual(400, self.call('PUT', f'/api/people/{gast["id"]}', {'hidden': 'ja'})[0])
        self.assertEqual(200, self.call('DELETE', f'/api/people/{gast["id"]}')[0])
        self.assertEqual(404, self.call('DELETE', f'/api/people/{gast["id"]}')[0])

    def test_errors_speak_the_language_of_the_page(self):
        self.assertEqual('Unbekannte Person: Oma', self.call('GET', '/api/movies?who=Oma', lang='de-DE,de;q=0.9')[1]['error'])
        self.assertEqual('Unknown person: Oma', self.call('GET', '/api/movies?who=Oma', lang='fr-FR,en;q=0.5')[1]['error'])
        self.assertEqual('Unknown person: Oma', self.call('GET', '/api/movies?who=Oma')[1]['error'])
        self.assertEqual('Robin gibt es schon', self.call('POST', '/api/people', {'name': 'robin'}, lang='de')[1]['error'])
        self.assertEqual('Not found', self.call('GET', '/api/nothing', lang='xx')[1]['error'])

    def test_bad_input_is_refused(self):
        _, m = self.call('POST', '/api/movies', {'title': 'Test'})
        cases = [
            ('POST', f'/api/movies/{m["id"]}/viewings', {'present': MEMBERS, 'watched_on': '28.11.2026'}),
            ('POST', f'/api/movies/{m["id"]}/viewings', {'present': MEMBERS, 'watched_on': '2999-01-01'}),
            ('POST', f'/api/movies/{m["id"]}/viewings', {'present': ['Nachbarn'], 'watched_on': '2026-11-28'}),
            ('POST', f'/api/movies/{m["id"]}/viewings', {'present': [], 'watched_on': '2026-11-28'}),
            ('POST', f'/api/movies/{m["id"]}/viewings', {'present': 'Robin', 'watched_on': '2026-11-28'}),
            ('POST', f'/api/movies/{m["id"]}/viewings', {'present': ['Robin'], 'season': 1}),
            ('POST', '/api/movies', {'title': 'X', 'kind': 'buch'}),
            ('POST', f'/api/movies/{m["id"]}/ratings', {'person': 'Robin', 'stars': 11}),
            ('POST', f'/api/movies/{m["id"]}/ratings', {'person': 'Oma', 'stars': 5}),
            ('POST', '/api/movies', {'title': ''}),
            ('POST', '/api/movies', {'title': 'X', 'wanted_by': ['Oma']}),
            ('POST', f'/api/movies/{m["id"]}/wants', {'person': 'Oma', 'on': True}),
            ('POST', '/api/movies', {'title': 'X', 'tmdb_id': '12'}),
            ('PUT', '/api/settings', {'my_stores': ['2']}),
            ('PUT', '/api/settings', {'free_all': 'ja'}),
        ]
        for method, path, body in cases:
            self.assertEqual(400, self.call(method, path, body)[0], f'{path} {body}')
        self.assertEqual(400, self.call('GET', '/api/movies?who=Oma')[0])
        self.assertEqual(400, self.call('GET', '/api/movies?kind=buch')[0])
        self.assertEqual(400, self.call('GET', '/api/recommendations?who=Oma')[0])
        self.assertEqual(404, self.call('GET', '/api/movies/99999')[0])
        self.assertEqual(503, self.call('GET', '/api/tmdb/search?q=x')[0], 'TMDB off says so')

    def test_deleting_a_film_takes_everything_of_it_and_nothing_else(self):
        _, gone = self.call('POST', '/api/movies', {'title': 'Löschfilm', 'wanted_by': ['Alex', 'Robin']})
        _, kept = self.call('POST', '/api/movies', {'title': 'Bleibfilm', 'wanted_by': ['Alex', 'Robin']})
        for m in (gone, kept):
            self.call('POST', f'/api/movies/{m["id"]}/viewings', {'present': MEMBERS, 'watched_on': '2026-11-28'})
            self.call('POST', f'/api/movies/{m["id"]}/ratings', {'person': 'Robin', 'stars': 7})
            self.call('POST', f'/api/movies/{m["id"]}/wants', {'person': 'Kim', 'on': True})
            db.cache_providers(server.CON, m['id'], 'DE', {'flatrate': [], 'rent': []})

        self.assertEqual((200, {'deleted': gone['id']}), self.call('DELETE', f'/api/movies/{gone["id"]}'))

        self.assertEqual(404, self.call('GET', f'/api/movies/{gone["id"]}')[0])
        self.assertEqual(404, self.call('DELETE', f'/api/movies/{gone["id"]}')[0], 'a second delete says so')
        # Counted per table, so a missing cascade on any one of them shows here.
        left = server.CON.execute('SELECT COUNT(*) FROM viewing_person vp JOIN viewing v ON v.id = vp.viewing_id '
                                  'WHERE v.movie_id = ?', (gone['id'],)).fetchone()[0]
        self.assertEqual(0, left)
        for table in ('viewing', 'rating', 'want', 'provider_cache'):
            left = server.CON.execute(f'SELECT COUNT(*) FROM {table} WHERE movie_id = ?', (gone['id'],)).fetchone()[0]
            self.assertEqual(0, left, f'{table} keeps rows of the deleted film')
            kept_rows = server.CON.execute(f'SELECT COUNT(*) FROM {table} WHERE movie_id = ?', (kept['id'],)).fetchone()[0]
            self.assertGreater(kept_rows, 0, f'{table} lost rows of the other film')
        _, m = self.call('GET', f'/api/movies/{kept["id"]}')
        self.assertEqual((1, 1), (len(m['viewings']), len(m['ratings'])))
        # The API tests share one database; leave it as found.
        self.assertEqual(200, self.call('DELETE', f'/api/movies/{kept["id"]}')[0])

    def test_own_and_shared_lists(self):
        ids = {}
        for title, wanted in (('Nur Robin', ['Robin']), ('Kim und Robin', ['Kim', 'Robin']), ('Alle drei', MEMBERS)):
            ids[title] = self.call('POST', '/api/movies', {'title': title, 'wanted_by': wanted})[1]['id']
        lst = lambda who: {i['title'] for i in self.call('GET', f'/api/movies?status=watchlist&who={who}')[1]['items']}
        self.assertEqual({'Nur Robin', 'Kim und Robin', 'Alle drei'}, lst(''), 'nobody chosen: every wish')
        self.assertEqual({'Nur Robin', 'Kim und Robin', 'Alle drei'}, lst('Robin'), 'Robin\'s own list has everything Robin wants')
        self.assertEqual({'Kim und Robin', 'Alle drei'}, lst('Kim,Robin'))
        self.assertEqual({'Alle drei'}, lst('Alex'))
        _, rec = self.call('GET', '/api/recommendations?who=Kim,Robin')
        self.assertEqual(['Kim', 'Robin'], rec['who'])
        self.assertIn('Kim und Robin', [i['title'] for i in rec['items']])
        for i in ids.values():
            self.assertEqual(200, self.call('DELETE', f'/api/movies/{i}')[0])

    def test_series_through_the_api(self):
        _, s = self.call('POST', '/api/movies', {'title': 'Miniserie', 'kind': 'serie', 'wanted_by': ['Kim']})
        _, f = self.call('POST', '/api/movies', {'title': 'Ein Film', 'wanted_by': ['Kim']})
        self.assertEqual(('serie', 'film'), (s['kind'], f['kind']))
        kinds = lambda k: {i['title'] for i in self.call('GET', f'/api/movies?status=watchlist&who=Kim&kind={k}')[1]['items']}
        self.assertEqual(({'Miniserie'}, {'Ein Film'}, {'Miniserie', 'Ein Film'}), (kinds('serie'), kinds('film'), kinds('all')))
        status, m = self.call('POST', f'/api/movies/{s["id"]}/viewings', {'present': ['Kim'], 'season': 1})
        self.assertEqual((200, [None], [1]), (status, [v['watched_on'] for v in m['viewings']], [v['season'] for v in m['viewings']]))
        _, rec = self.call('GET', '/api/recommendations?kind=film')
        self.assertTrue(all(i['kind'] == 'film' for i in rec['items']))
        for i in (s['id'], f['id']):
            self.assertEqual(200, self.call('DELETE', f'/api/movies/{i}')[0])

    def fake_tmdb(self):
        """Two films, a series and a third film; series with 3 seasons."""
        def hit(kind, i, title, votes):
            return {'kind': kind, 'tmdb_id': i, 'title': title, 'original_title': title, 'year': 2001,
                    'poster_path': None, 'overview': '', 'tmdb_rating': 7.0, 'popularity': 1, 'genre_ids': [28], 'votes': votes}
        pages = {'film': [hit('film', 9001, 'Alpha', 900), hit('film', 9002, 'Beta', 800), hit('film', 9003, 'Gamma', 700)],
                 'serie': [hit('serie', 9101, 'Serie Eins', 850)]}
        ages = {('film', 9001): '12', ('film', 9002): '6', ('film', 9003): '16', ('serie', 9101): ''}
        calls = []

        def discover(kind, page=1, max_rating=None):
            calls.append((kind, page, max_rating))
            return ([dict(x) for x in pages[kind]] if page == 1 else []), 1

        def details(tmdb_id, kind='film'):
            x = next(dict(x) for x in pages[kind] if x['tmdb_id'] == tmdb_id)
            x.pop('genre_ids'), x.pop('votes')
            return {**x, 'genres': ['Action'], 'fsk': '12', **({'seasons': 3} if kind == 'serie' else {})}

        server.DISCOVER.clear()
        server.AGES.clear()
        tmdb.GENRE_NAMES.clear()
        self.addCleanup(lambda: server.CON.execute('DELETE FROM skip') and server.CON.commit())
        self.addCleanup(lambda: server.CON.execute("DELETE FROM setting WHERE key LIKE 'ratings:%'") and server.CON.commit())
        self.addCleanup(server.DISCOVER.clear)
        self.addCleanup(server.AGES.clear)
        self.addCleanup(tmdb.GENRE_NAMES.clear)
        for name, fn in (('enabled', lambda: True), ('discover', discover), ('details', details),
                         ('genre_list', lambda kind: {28: 'Action'}), ('age_rating', lambda i, kind='film': ages[(kind, i)]),
                         ('ratings', lambda kind: ['0', '6', '12', '16', '18'])):
            patcher = mock.patch.object(tmdb, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        return calls

    def test_catchup_needs_tmdb(self):
        self.assertEqual(503, self.call('GET', '/api/catchup?person=Kim')[0])

    def test_catchup_round(self):
        self.fake_tmdb()
        titles = lambda who: [i['title'] for i in self.call('GET', f'/api/catchup?person={who}')[1]['items']]
        status, res = self.call('GET', '/api/catchup?person=Kim&kind=all')
        self.assertEqual((200, None), (status, res['next']))
        self.assertEqual(['Alpha', 'Serie Eins', 'Beta', 'Gamma'], [i['title'] for i in res['items']])
        self.assertEqual(['Action'], res['items'][0]['genres'])
        answer = lambda kind, i, action, stars=None: self.call(
            'POST', '/api/catchup', {'person': 'Kim', 'kind': kind, 'tmdb_id': i, 'action': action, 'stars': stars})

        status, alpha = answer('film', 9001, 'rate', 8)
        self.assertEqual(200, status)
        m = self.call('GET', f'/api/movies/{alpha["movie_id"]}')[1]
        self.assertEqual(([['Kim']], [None], {'Kim': 8}),
                         ([v['present'] for v in m['viewings']], [v['watched_on'] for v in m['viewings']],
                          {r['person']: r['stars'] for r in m['ratings']}))
        _, serie = answer('serie', 9101, 'seen')
        m = self.call('GET', f'/api/movies/{serie["movie_id"]}')[1]
        self.assertEqual([1, 2, 3], sorted(v['season'] for v in m['viewings']))
        _, beta = answer('film', 9002, 'want')
        self.assertEqual(['Kim'], self.call('GET', f'/api/movies/{beta["movie_id"]}')[1]['wanted_by'])
        _, gamma = answer('film', 9003, 'skip')
        self.assertEqual(400, answer('film', 9003, 'rate', 11)[0])
        self.assertEqual(400, answer('film', 9003, 'maybe')[0])

        self.assertEqual([], titles('Kim'))
        status, res = self.call('GET', '/api/catchup?person=Robin')
        self.assertEqual(['Alpha', 'Serie Eins', 'Beta', 'Gamma'], [i['title'] for i in res['items']])
        self.assertEqual({'Kim': 8}, res['items'][0]['others']['ratings'])
        self.assertIsNone(res['items'][3]['others'])

        # Undo takes the answer back and a title nobody else has leaves the shelf.
        for done in (alpha, beta, gamma):
            self.assertEqual(200, self.call('POST', '/api/catchup/undo', {'person': 'Kim', 'undo': done['undo']})[0])
        self.assertEqual(['Alpha', 'Beta', 'Gamma'], titles('Kim'))
        for gone in (alpha, beta):
            self.assertEqual(404, self.call('GET', f'/api/movies/{gone["movie_id"]}')[0])
        self.assertEqual(200, self.call('DELETE', f'/api/movies/{serie["movie_id"]}')[0])

    def test_catchup_knows_titles_added_by_hand(self):
        self.fake_tmdb()
        _, hand = self.call('POST', '/api/movies', {'title': 'alpha', 'year': 2001})
        self.call('POST', f'/api/movies/{hand["id"]}/viewings', {'present': ['Robin']})
        _, res = self.call('GET', '/api/catchup?person=Kim&kind=film')
        self.assertEqual({'Robin'}, set(res['items'][0]['others']['seen_by']))
        _, done = self.call('POST', '/api/catchup', {'person': 'Kim', 'kind': 'film', 'tmdb_id': 9001, 'action': 'rate', 'stars': 6})
        self.assertEqual((hand['id'], False), (done['movie_id'], done['undo']['created']))
        self.assertNotIn('Alpha', [i['title'] for i in self.call('GET', '/api/catchup?person=Robin&kind=film')[1]['items']])
        self.assertEqual(200, self.call('DELETE', f'/api/movies/{hand["id"]}')[0])

    def test_no_interest_counts_against_a_title(self):
        self.fake_tmdb()
        answer = lambda who, i, action: self.call('POST', '/api/catchup', {
            'person': who, 'kind': 'film', 'tmdb_id': i, 'action': action, 'title': 'Alpha', 'year': 2001})[1]
        alpha = answer('Robin', 9001, 'want')['movie_id']
        answer('Kim', 9001, 'no_interest')
        self.assertEqual(['Kim'], self.call('GET', f'/api/movies/{alpha}')[1]['no_interest'])
        rec = lambda: next(i for i in self.call('GET', '/api/recommendations?who=Kim,Robin')[1]['items'] if i['id'] == alpha)
        before = rec()
        self.assertEqual(['Kim'], before['no_interest'])
        _, m = self.call('POST', f'/api/movies/{alpha}/no-interest', {'person': 'Kim', 'on': False})
        self.assertEqual(([], 0.5), (m['no_interest'], round(rec()['score'] - before['score'], 3)))

        # From the film page it takes the person off the list; wanting ends it.
        _, m = self.call('POST', f'/api/movies/{alpha}/no-interest', {'person': 'Robin', 'on': True})
        self.assertEqual(([], ['Robin']), (m['wanted_by'], m['no_interest']))
        _, m = self.call('POST', f'/api/movies/{alpha}/wants', {'person': 'Robin', 'on': True})
        self.assertEqual((['Robin'], []), (m['wanted_by'], m['no_interest']))
        _, hand = self.call('POST', '/api/movies', {'title': 'Ohne TMDB'})
        self.assertEqual(400, self.call('POST', f'/api/movies/{hand["id"]}/no-interest', {'person': 'Robin', 'on': True})[0])
        for i in (alpha, hand['id']):
            self.assertEqual(200, self.call('DELETE', f'/api/movies/{i}')[0])

    def test_answers_can_be_seen_changed_and_forgotten(self):
        self.fake_tmdb()
        post = lambda action, i=9002: self.call('POST', '/api/catchup', {
            'person': 'Kim', 'kind': 'film', 'tmdb_id': i, 'action': action, 'title': 'Beta', 'year': 2001})[1]
        answers = lambda: {(r['tmdb_id'], r['reason']): r for r in self.call('GET', '/api/catchup/answers?person=Kim')[1]['items']}
        undo = lambda done: self.call('POST', '/api/catchup/undo', {'person': 'Kim', 'undo': done['undo']})[0]
        post('skip')
        beta = answers()[(9002, 'unseen')]
        self.assertEqual('Beta', beta['title'])
        self.assertEqual(date.today() + timedelta(days=db.UNSEEN_DAYS), date.fromisoformat(beta['returns_on']))

        changed = post('no_interest')
        self.assertEqual({(9002, 'no_interest')}, set(answers()))
        self.assertEqual(200, undo(changed))
        self.assertEqual({(9002, 'unseen')}, set(answers()), 'undo brings the earlier answer back')

        post('no_interest')
        wanted = post('want')
        self.assertEqual({}, answers(), 'a list answer replaces it')
        self.assertEqual(['Kim'], self.call('GET', f'/api/movies/{wanted["movie_id"]}')[1]['wanted_by'])
        self.assertEqual(200, undo(wanted))
        self.assertEqual(404, self.call('GET', f'/api/movies/{wanted["movie_id"]}')[0])
        self.assertEqual({(9002, 'no_interest')}, set(answers()))

        self.assertNotIn('Beta', [i['title'] for i in self.call('GET', '/api/catchup?person=Kim&kind=film')[1]['items']])
        self.call('POST', '/api/catchup/undo', {'person': 'Kim', 'undo': {'skip': True, 'kind': 'film', 'tmdb_id': 9002}})
        self.assertEqual({}, answers())
        self.assertIn('Beta', [i['title'] for i in self.call('GET', '/api/catchup?person=Kim&kind=film')[1]['items']])

    def test_not_seen_comes_back_and_old_answers_get_titles(self):
        self.fake_tmdb()
        kim = db.person_by_name(server.CON, 'Kim')['id']
        db.set_skip(server.CON, kim, 'film', 9003, True)  # from before titles were stored
        db.set_skip(server.CON, kim, 'film', 9002, True, 'no_interest')
        titles = lambda: [i['title'] for i in self.call('GET', '/api/catchup?person=Kim&kind=film')[1]['items']]
        self.assertEqual(['Alpha'], titles())
        self.assertEqual({'Gamma', 'Beta'}, {r['title'] for r in self.call('GET', '/api/catchup/answers?person=Kim')[1]['items']})
        long_ago = (datetime.now(timezone.utc) - timedelta(days=db.UNSEEN_DAYS + 1)).isoformat(timespec='seconds')
        with server.CON:
            server.CON.execute('UPDATE skip SET added_at = ?', (long_ago,))
        self.assertEqual(['Alpha', 'Gamma'], titles(), 'not seen comes back, no interest stays away')

    def ladders(self, serie=None):
        """The age ratings of the region as if fetched from TMDB; every limit
        goes again afterwards."""
        film = ['0', '6', '12', '16', '18']
        for kind, steps in (('film', film), ('serie', serie or film)):
            db.set_setting(server.CON, f'ratings:{server.REGION}:{kind}', steps)

        def reset():
            with server.CON:
                server.CON.execute("DELETE FROM setting WHERE key LIKE 'ratings:%'")
                server.CON.execute('UPDATE person SET max_rating = NULL')
        self.addCleanup(reset)

    def limit(self, name, rating):
        return self.call('PUT', f'/api/people/{db.person_by_name(server.CON, name)["id"]}', {'max_rating': rating})

    def test_age_limit_per_person_when_catching_up(self):
        calls = self.fake_tmdb()
        self.ladders()
        self.assertEqual(['0', '6', '12', '16', '18'], self.call('GET', '/api/state')[1]['ratings'])
        status, state = self.limit('Robin', '12')
        self.assertEqual((200, '12'), (status, next(p['max_rating'] for p in state['people'] if p['name'] == 'Robin')))
        for bad in ('PG-13', 12, ['12']):
            self.assertEqual(400, self.limit('Robin', bad)[0], bad)
        self.call('PUT', f'/api/people/{db.person_by_name(server.CON, "Robin")["id"]}', {'hidden': False})
        self.assertEqual('12', db.person_by_name(server.CON, 'Robin')['max_rating'], 'other changes keep it')

        status, res = self.call('GET', '/api/catchup?person=Robin&kind=all')
        self.assertEqual((200, '12', []), (status, res['age_limit'], res['left_out']))
        self.assertEqual({('film', 1, '12'), ('serie', 1, '12')}, set(calls), 'films and series filtered at TMDB')
        self.assertEqual({'Alpha': '12', 'Beta': '6', 'Serie Eins': ''}, {i['title']: i['fsk'] for i in res['items']},
                         'Gamma is rated above it after all; no rating of our own: TMDB filtered it')
        calls.clear()
        self.call('GET', '/api/catchup?person=Kim&kind=film')
        self.assertEqual([('film', 1, None)], calls, 'Kim has no limit')

        self.ladders(serie=['TV-Y', 'TV-14'])  # series rated differently, as in the US
        status, res = self.call('GET', '/api/catchup?person=Robin&kind=serie')
        self.assertEqual((200, [], None, ['serie']), (status, res['items'], res['next'], res['left_out']))
        state = self.limit('Robin', None)[1]
        self.assertIsNone(next(p['max_rating'] for p in state['people'] if p['name'] == 'Robin'))

    def test_suggestions_take_the_strictest_limit(self):
        self.ladders()
        mine = {'Trickfilm': '6', 'Krimi': '16', 'Ohne Freigabe': ''}
        ids = []
        for title, fsk in mine.items():
            _, m = self.call('POST', '/api/movies', {'title': title, 'wanted_by': ['Kim', 'Robin']})
            db.set_fsk(server.CON, m['id'], fsk)
            ids.append(m['id'])
        self.addCleanup(lambda: [self.call('DELETE', f'/api/movies/{i}') for i in ids])
        self.limit('Robin', '12')
        self.limit('Jo', '16')
        get = lambda q: self.call('GET', f'/api/recommendations?kind=film&{q}')[1]
        titles = lambda q: {i['title'] for i in get(q)['items']} & set(mine)
        rec = get('who=Kim,Robin')
        self.assertEqual({'rating': '12', 'names': ['Robin'], 'lifted': False}, rec['age_limit'])
        self.assertGreaterEqual(rec['age_hidden'], 2)
        self.assertEqual({'Trickfilm'}, titles('who=Kim,Robin'), 'no rating counts as above the limit')
        self.assertEqual(set(mine), titles('who=Kim,Robin&all_ages=1'))
        self.assertTrue(get('who=Kim,Robin&all_ages=1')['age_limit']['lifted'])
        self.assertEqual({'Trickfilm', 'Krimi'}, titles('who=Kim,Jo'))
        self.assertIsNone(get('who=Kim')['age_limit'])
        self.assertEqual(set(mine), titles('who=Kim'))

    def test_notices_reach_the_webhook_once(self):
        sent, fail = [], []

        def post(payload, url=None):
            if fail:
                raise OSError('down')
            sent.append(payload)
        mid = db.add_movie(server.CON, 'Dune', 2021, {'tmdb_id': 438631, 'title': 'Dune', 'poster_path': '/d.jpg'})
        db.set_want(server.CON, mid, 'Kim', True)
        sid = db.add_movie(server.CON, 'Andor', 2022, {'tmdb_id': 83867, 'title': 'Andor', 'seasons': 2}, kind='serie')
        db.add_viewing(server.CON, sid, ['Robin'], None, season=1)
        db.cache_providers(server.CON, mid, server.REGION, offers((9, 'Amazon Prime Video')))
        with server.CON:
            server.CON.execute("UPDATE provider_cache SET fetched_at = '2020-01-01T00:00:00+00:00'")
            server.CON.execute("UPDATE movie SET tmdb_checked_at = NULL")
        self.call('PUT', '/api/settings', {'my_providers': [8]})

        def cleanup():
            self.call('PUT', '/api/settings', {'my_providers': []})
            for i in (mid, sid):
                self.call('DELETE', f'/api/movies/{i}')
        self.addCleanup(cleanup)
        for patcher in (mock.patch.object(notify, 'URL', 'http://hook.test/'), mock.patch.object(notify, 'post', post),
                        mock.patch.dict(server.CATALOG, {'items': [{'id': 8, 'name': 'Netflix'}]}),
                        mock.patch.object(tmdb, 'enabled', lambda: True),
                        mock.patch.object(tmdb, 'providers', lambda i, kind='film': offers((8, 'Netflix'))),
                        mock.patch.object(tmdb, 'details', lambda i, kind='film': {'seasons': 3, 'series_status': 'Returning Series'})):
            patcher.start()
            self.addCleanup(patcher.stop)

        server.refresh_series()
        server.warm_providers()
        fail.append(True)
        server.send_notices()
        self.assertEqual([], sent, 'webhook down: nothing marked as sent')
        fail.clear()
        server.send_notices()
        self.assertEqual({'„Dune“ läuft jetzt bei Netflix, für Kim.', '„Andor“: Staffel 3 ist da, für Robin.'},
                         {p['message'] for p in sent})
        server.send_notices()
        self.assertEqual(2, len(sent), 'each notice once')

    def test_notices_for_the_app_without_a_webhook(self):
        self.assertEqual(server.API_VERSION, self.call('GET', '/api/state')[1]['api'])
        mid = db.add_movie(server.CON, 'Dune', 2021, {'tmdb_id': 438631, 'title': 'Dune', 'poster_path': '/d.jpg'})
        db.set_want(server.CON, mid, 'Kim', True)
        sid = db.add_movie(server.CON, 'Andor', 2022, {'tmdb_id': 83867, 'title': 'Andor', 'seasons': 2}, kind='serie')
        db.add_viewing(server.CON, sid, ['Robin'], None, season=1)
        db.cache_providers(server.CON, mid, server.REGION, offers((9, 'Amazon Prime Video')))
        with server.CON:
            server.CON.execute("UPDATE provider_cache SET fetched_at = '2020-01-01T00:00:00+00:00'")
            server.CON.execute("UPDATE movie SET tmdb_checked_at = NULL")
        self.call('PUT', '/api/settings', {'my_providers': [8]})

        def cleanup():
            self.call('PUT', '/api/settings', {'my_providers': []})
            for i in (mid, sid):
                self.call('DELETE', f'/api/movies/{i}')
        self.addCleanup(cleanup)
        for patcher in (mock.patch.object(notify, 'URL', ''),
                        mock.patch.dict(server.CATALOG, {'items': [{'id': 8, 'name': 'Netflix'}]}),
                        mock.patch.object(tmdb, 'enabled', lambda: True),
                        mock.patch.object(tmdb, 'providers', lambda i, kind='film': offers((8, 'Netflix'))),
                        mock.patch.object(tmdb, 'details', lambda i, kind='film': {'seasons': 3, 'series_status': 'Returning Series'})):
            patcher.start()
            self.addCleanup(patcher.stop)

        before = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=1)
        server.refresh_series()
        server.warm_providers()
        status, page = self.call('GET', '/api/notices?since=' + before.strftime('%Y-%m-%dT%H:%M:%SZ'))
        self.assertEqual(200, status)
        self.assertRegex(page['now'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        mine = [n for n in page['items'] if n['movie_id'] in (mid, sid)]
        self.assertEqual({('available', 'Netflix', 'Dune', 'film', ('Kim',), '/d.jpg'),
                          ('new_season', '3', 'Andor', 'serie', ('Robin',), None)},
                         {(n['event'], n['detail'], n['title'], n['kind'], tuple(n['people']), n['poster_path']) for n in mine})
        self.assertEqual(len(mine), len({n['key'] for n in mine}), 'a key per notice')
        # A notice from the very second the app asks with counts, although the
        # app writes "Z" and the stored times say "+00:00" ("+" sorts first).
        with server.CON:
            server.CON.execute('UPDATE notice SET created_at = ? WHERE movie_id = ?', (before.isoformat(), mid))
        for spelling in (before.strftime('%Y-%m-%dT%H:%M:%SZ'), urllib.parse.quote(before.isoformat())):
            got = self.call('GET', '/api/notices?since=' + spelling)[1]['items']
            self.assertIn(mid, {n['movie_id'] for n in got}, spelling)
        later = (datetime.now(timezone.utc) + timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.assertEqual([], self.call('GET', f'/api/notices?since={later}')[1]['items'])
        self.assertEqual(400, self.call('GET', '/api/notices?since=yesterday')[0])
        with server.CON:
            server.CON.execute("UPDATE notice SET created_at = '2020-01-01T00:00:00+00:00' WHERE movie_id = ?", (sid,))
        self.assertEqual({mid}, {n['movie_id'] for n in self.call('GET', '/api/notices')[1]['items']} & {mid, sid},
                         'older than NOTICE_KEEP_DAYS: not offered')
        server.prune_notices()
        self.assertEqual(0, server.CON.execute('SELECT COUNT(*) FROM notice WHERE movie_id = ?', (sid,)).fetchone()[0])

    def test_static_files_and_no_path_escape(self):
        with urllib.request.urlopen(self.base + '/') as res:
            self.assertIn(b'MovieSheet', res.read())
            self.assertIn("default-src 'self'", res.headers['Content-Security-Policy'])
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(self.base + '/../server.py')


if __name__ == '__main__':
    unittest.main()
