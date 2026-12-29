"""SQLite storage for MovieSheet. Standard library only."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from .i18n import Missing, Problem

SCHEMA = """
-- hidden: left out of filters and pickers, everything of theirs stays.
-- max_rating: the highest age rating of the region for them when catching
-- up and in suggestions; NULL: all.
CREATE TABLE IF NOT EXISTS person (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  hidden INTEGER NOT NULL DEFAULT 0,
  max_rating TEXT
);
-- A title: a film or a series ("serie"). The TMDB id is only unique per
-- kind, film 123 and series 123 are different titles. seasons is the number
-- of seasons aired so far (series only), refreshed from TMDB daily.
CREATE TABLE IF NOT EXISTS movie (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL DEFAULT 'film' CHECK (kind IN ('film', 'serie')),
  tmdb_id INTEGER,
  title TEXT NOT NULL,
  original_title TEXT,
  year INTEGER,
  runtime INTEGER,
  genres TEXT NOT NULL DEFAULT '[]',
  overview TEXT,
  poster_path TEXT,
  tmdb_rating REAL,
  seasons INTEGER,
  series_status TEXT,
  tmdb_checked_at TEXT,
  added_at TEXT NOT NULL,
  -- Age rating of the region from TMDB: NULL not fetched yet, '' none.
  fsk TEXT,
  UNIQUE (kind, tmdb_id)
);
-- Who wants to see a film; each person's list is their rows here.
CREATE TABLE IF NOT EXISTS want (
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  added_at TEXT NOT NULL,
  PRIMARY KEY (movie_id, person_id)
);
-- season: which season was finished that day (series only).
-- watched_on is a calendar day (YYYY-MM-DD), never an instant: a film seen
-- on the evening of the 3rd must not turn into the 4th in another timezone.
-- NULL when nobody remembers, for films added from memory.
CREATE TABLE IF NOT EXISTS viewing (
  id INTEGER PRIMARY KEY,
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  watched_on TEXT CHECK (watched_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  note TEXT,
  created_at TEXT NOT NULL,
  season INTEGER CHECK (season >= 1)
);
-- Who was there that evening: any combination of people.
CREATE TABLE IF NOT EXISTS viewing_person (
  viewing_id INTEGER NOT NULL REFERENCES viewing(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  PRIMARY KEY (viewing_id, person_id)
);
-- One rating per person and film, 1..10 (shown as five stars in halves).
CREATE TABLE IF NOT EXISTS rating (
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  stars INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 10),
  comment TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (movie_id, person_id)
);
CREATE TABLE IF NOT EXISTS provider_cache (
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  region TEXT NOT NULL,
  payload TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (movie_id, region)
);
-- Titles a person said they do not know, so catching up does not offer
-- them again. By TMDB id: most of them are not in the library.
CREATE TABLE IF NOT EXISTS skip (
  person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('film', 'serie')),
  tmdb_id INTEGER NOT NULL,
  added_at TEXT NOT NULL,
  reason TEXT NOT NULL DEFAULT 'unseen' CHECK (reason IN ('unseen', 'no_interest')),
  title TEXT,
  year INTEGER,
  poster_path TEXT,
  PRIMARY KEY (person_id, kind, tmdb_id)
);
-- News for the webhook (MOVIESHEET_NOTIFY_URL) and the iPhone app
-- (/api/notices): a title on a watchlist newly on the household's services
-- (detail: the service), or a new season of a series someone started
-- (detail: the season). Each one once, kept NOTICE_KEEP_DAYS; sent_at stays
-- NULL until the webhook took it.
CREATE TABLE IF NOT EXISTS notice (
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  event TEXT NOT NULL CHECK (event IN ('available', 'new_season')),
  detail TEXT NOT NULL,
  people TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  sent_at TEXT,
  PRIMARY KEY (movie_id, event, detail)
);
CREATE TABLE IF NOT EXISTS setting (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
-- Only with a login (app/auth.py). Whoever signed in: issuer and subject
-- are the only claims that identify someone (OpenID Connect Core, 5.7).
-- person_id: who they are on the shelf, by their own choice; it presets
-- filters and grants nothing. asked: they made that choice.
CREATE TABLE IF NOT EXISTS account (
  id INTEGER PRIMARY KEY,
  issuer TEXT NOT NULL,
  subject TEXT NOT NULL,
  name TEXT NOT NULL,
  person_id INTEGER REFERENCES person(id) ON DELETE SET NULL,
  asked INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  UNIQUE (issuer, subject)
);
-- A signed-in browser or iPhone, by the hash of its token. account_id is
-- NULL for one that came in with the link from the command line. An id is
-- never used again, so an old device list cannot sign out a newer device.
CREATE TABLE IF NOT EXISTS session (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token_hash TEXT NOT NULL UNIQUE,
  account_id INTEGER REFERENCES account(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('web', 'app')),
  device TEXT NOT NULL,
  created_at TEXT NOT NULL,
  used_at TEXT NOT NULL
);
-- Codes for one use within minutes, by their hash: 'link' from the command
-- line, 'app' for the iPhone app, which has to know the challenge's verifier.
CREATE TABLE IF NOT EXISTS login_code (
  code_hash TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('link', 'app')),
  account_id INTEGER REFERENCES account(id) ON DELETE CASCADE,
  challenge TEXT,
  device TEXT,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS viewing_movie ON viewing(movie_id);
CREATE INDEX IF NOT EXISTS viewing_person_person ON viewing_person(person_id);
"""

def now_iso(**ahead):
    """The time as it is stored; now_iso(days=-3) is three days ago."""
    return (datetime.now(timezone.utc) + timedelta(**ahead)).replace(microsecond=0).isoformat()


def connect(path):
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    # Off while migrating: rebuilding the viewing table must not cascade
    # into viewing_person.
    con.execute('PRAGMA foreign_keys = OFF')
    con.execute('PRAGMA journal_mode = WAL')
    con.executescript(SCHEMA)
    have = [r['name'] for r in con.execute('PRAGMA table_info(person)')]
    for col, decl in (('hidden', 'INTEGER NOT NULL DEFAULT 0'), ('max_rating', 'TEXT')):
        if col not in have:
            with con:
                con.execute(f'ALTER TABLE person ADD COLUMN {col} {decl}')
    migrate_circle_watchlist(con)
    migrate_circles(con)
    migrate_series(con)
    if 'fsk' not in [r['name'] for r in con.execute('PRAGMA table_info(movie)')]:
        with con:
            con.execute('ALTER TABLE movie ADD COLUMN fsk TEXT')
    have = [r['name'] for r in con.execute('PRAGMA table_info(skip)')]
    for col, decl in (('reason', "TEXT NOT NULL DEFAULT 'unseen' CHECK (reason IN ('unseen', 'no_interest'))"),
                      ('title', 'TEXT'), ('year', 'INTEGER'), ('poster_path', 'TEXT')):
        if col not in have:
            with con:
                con.execute(f'ALTER TABLE skip ADD COLUMN {col} {decl}')
    con.execute('PRAGMA foreign_keys = ON')
    return con


def seed_people(con, people):
    with con:
        for name in people:
            con.execute('INSERT OR IGNORE INTO person(name) VALUES (?)', (name,))


def _has_table(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()


def migrate_circle_watchlist(con):
    """Until 01.12.2026 the list was kept per circle (table watchlist). Each
    entry becomes a wish of every member of that circle."""
    if not _has_table(con, 'watchlist'):
        return
    with con:
        con.execute('INSERT OR IGNORE INTO want(movie_id, person_id, added_at) '
                    'SELECT w.movie_id, m.person_id, w.added_at FROM watchlist w '
                    'JOIN circle_member m ON m.circle_id = w.circle_id')
        con.execute('DROP TABLE watchlist')


def migrate_circles(con):
    """Until 01.12.2026 an evening belonged to a fixed circle. Its members
    become the people who were there, then the circle tables go."""
    cols = [r['name'] for r in con.execute('PRAGMA table_info(viewing)')]
    if 'circle_id' not in cols:
        return
    # One transaction (executescript commits before it starts, the script
    # holds its own BEGIN/COMMIT), so a crash leaves the old layout intact.
    con.executescript('''
BEGIN;
INSERT OR IGNORE INTO viewing_person(viewing_id, person_id)
  SELECT v.id, m.person_id FROM viewing v JOIN circle_member m ON m.circle_id = v.circle_id;
CREATE TABLE viewing_new (
  id INTEGER PRIMARY KEY,
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  watched_on TEXT NOT NULL CHECK (watched_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  note TEXT,
  created_at TEXT NOT NULL
);
INSERT INTO viewing_new SELECT id, movie_id, watched_on, note, created_at FROM viewing;
DROP TABLE viewing;
ALTER TABLE viewing_new RENAME TO viewing;
CREATE INDEX viewing_movie ON viewing(movie_id);
DROP TABLE circle_member;
DROP TABLE circle;
COMMIT;
''')


def migrate_series(con):
    """Until 01.12.2026 there were only films and every viewing had a day:
    viewing gets season and an optional day, movie gets kind and the season
    fields. Both are rebuilt (a NOT NULL and a UNIQUE change), each in one
    transaction."""
    if 'season' not in [r['name'] for r in con.execute('PRAGMA table_info(viewing)')]:
        con.executescript('''
BEGIN;
CREATE TABLE viewing_new (
  id INTEGER PRIMARY KEY,
  movie_id INTEGER NOT NULL REFERENCES movie(id) ON DELETE CASCADE,
  watched_on TEXT CHECK (watched_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  note TEXT,
  created_at TEXT NOT NULL,
  season INTEGER CHECK (season >= 1)
);
INSERT INTO viewing_new(id, movie_id, watched_on, note, created_at) SELECT id, movie_id, watched_on, note, created_at FROM viewing;
DROP TABLE viewing;
ALTER TABLE viewing_new RENAME TO viewing;
CREATE INDEX viewing_movie ON viewing(movie_id);
COMMIT;
''')
    if 'kind' in [r['name'] for r in con.execute('PRAGMA table_info(movie)')]:
        return
    con.executescript('''
BEGIN;
CREATE TABLE movie_new (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL DEFAULT 'film' CHECK (kind IN ('film', 'serie')),
  tmdb_id INTEGER,
  title TEXT NOT NULL,
  original_title TEXT,
  year INTEGER,
  runtime INTEGER,
  genres TEXT NOT NULL DEFAULT '[]',
  overview TEXT,
  poster_path TEXT,
  tmdb_rating REAL,
  seasons INTEGER,
  series_status TEXT,
  tmdb_checked_at TEXT,
  added_at TEXT NOT NULL,
  UNIQUE (kind, tmdb_id)
);
INSERT INTO movie_new(id, tmdb_id, title, original_title, year, runtime, genres, overview, poster_path, tmdb_rating, added_at)
  SELECT id, tmdb_id, title, original_title, year, runtime, genres, overview, poster_path, tmdb_rating, added_at FROM movie;
DROP TABLE movie;
ALTER TABLE movie_new RENAME TO movie;
COMMIT;
''')


# ---------- reads ----------

def people(con, with_hidden=True):
    """Everyone in the order they were added; hidden is a bool."""
    rows = con.execute('SELECT id, name, hidden, max_rating FROM person ORDER BY id')
    out = [{**dict(r), 'hidden': bool(r['hidden'])} for r in rows]
    return out if with_hidden else [p for p in out if not p['hidden']]


def person_usage(con, person_id):
    """What deleting a person takes with them."""
    q = lambda sql: con.execute(sql, (person_id,)).fetchone()[0]
    return {'wants': q('SELECT COUNT(*) FROM want WHERE person_id = ?'),
            'ratings': q('SELECT COUNT(*) FROM rating WHERE person_id = ?'),
            'viewings': q('SELECT COUNT(*) FROM viewing_person WHERE person_id = ?')}


def person_by_name(con, name):
    row = con.execute('SELECT id, name, max_rating FROM person WHERE lower(name) = lower(?)', (name.strip(),)).fetchone()
    return dict(row) if row else None


def _movie_row(r):
    d = dict(r)
    d['genres'] = json.loads(d.get('genres') or '[]')
    return d


def person_ids(con, names):
    """Ids for a list of names; ValueError if one is unknown or none given."""
    if not isinstance(names, list) or not names:
        raise Problem('Choose at least one person')
    out = []
    for n in names:
        p = person_by_name(con, n) if isinstance(n, str) else None
        if not p:
            raise Problem('Unknown person: {name}', name=n)
        out.append(p['id'])
    return sorted(set(out))


def movie(con, movie_id):
    r = con.execute('SELECT * FROM movie WHERE id = ?', (movie_id,)).fetchone()
    if not r:
        return None
    m = _movie_row(r)
    m['viewings'] = [dict(v) for v in con.execute(
        'SELECT id, watched_on, note, season FROM viewing WHERE movie_id = ? ORDER BY watched_on DESC, id DESC', (movie_id,))]
    for v in m['viewings']:
        v['present'] = [x['name'] for x in con.execute(
            'SELECT p.name FROM viewing_person vp JOIN person p ON p.id = vp.person_id '
            'WHERE vp.viewing_id = ? ORDER BY p.id', (v['id'],))]
    m['ratings'] = [dict(x) for x in con.execute(
        'SELECT p.name AS person, r.stars, r.comment, r.updated_at FROM rating r '
        'JOIN person p ON p.id = r.person_id WHERE r.movie_id = ? ORDER BY p.id', (movie_id,))]
    m['wanted_by'] = [x['name'] for x in con.execute(
        'SELECT p.name FROM want w JOIN person p ON p.id = w.person_id WHERE w.movie_id = ? ORDER BY p.id',
        (movie_id,))]
    m['no_interest'] = [x['name'] for x in con.execute(
        "SELECT p.name FROM skip s JOIN person p ON p.id = s.person_id "
        "WHERE s.kind = ? AND s.tmdb_id = ? AND s.reason = 'no_interest' ORDER BY p.id",
        (m['kind'], m['tmdb_id']))] if m['tmdb_id'] else []
    return m


def movies(con):
    """Every film with its viewings, ratings and who wants to see it, for the
    list view and as the base of recommendations and questions."""
    ids = [r['id'] for r in con.execute('SELECT id FROM movie ORDER BY title COLLATE NOCASE, id')]
    return [movie(con, i) for i in ids]


def viewing_years(con):
    """Years with dated viewings, newest first."""
    return [{'year': int(r['y']), 'evenings': r['n']} for r in con.execute(
        'SELECT substr(watched_on, 1, 4) AS y, count(*) AS n FROM viewing WHERE watched_on IS NOT NULL '
        'GROUP BY y ORDER BY y DESC')]


def setting(con, key, default=None):
    r = con.execute('SELECT value FROM setting WHERE key = ?', (key,)).fetchone()
    return json.loads(r['value']) if r else default


def set_setting(con, key, value):
    with con:
        con.execute('INSERT INTO setting(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                    (key, json.dumps(value)))


# ---------- writes ----------

def add_movie(con, title, year=None, tmdb=None, kind='film'):
    """tmdb: optional details dict from tmdb.details(); fills the metadata."""
    t = tmdb or {}
    with con:
        if t.get('tmdb_id'):
            row = con.execute('SELECT id FROM movie WHERE kind = ? AND tmdb_id = ?', (kind, t['tmdb_id'])).fetchone()
            if row:
                return row['id']
        cur = con.execute(
            'INSERT INTO movie(kind, tmdb_id, title, original_title, year, runtime, genres, overview, poster_path, '
            'tmdb_rating, seasons, series_status, tmdb_checked_at, added_at, fsk) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (kind, t.get('tmdb_id'), (t.get('title') or title).strip(), t.get('original_title'), t.get('year') or year,
             t.get('runtime'), json.dumps(t.get('genres') or [], ensure_ascii=False), t.get('overview'),
             t.get('poster_path'), t.get('tmdb_rating'), t.get('seasons'), t.get('series_status'),
             now_iso() if t.get('tmdb_id') else None, now_iso(), t.get('fsk')))
        return cur.lastrowid


def update_series(con, movie_id, details):
    """Fresh TMDB data for a series: seasons aired, status, poster, rating, age rating."""
    with con:
        con.execute('UPDATE movie SET seasons = ?, series_status = ?, poster_path = COALESCE(?, poster_path), '
                    'tmdb_rating = COALESCE(?, tmdb_rating), fsk = COALESCE(?, fsk), tmdb_checked_at = ? WHERE id = ?',
                    (details.get('seasons'), details.get('series_status'), details.get('poster_path'),
                     details.get('tmdb_rating'), details.get('fsk'), now_iso(), movie_id))


def set_fsk(con, movie_id, fsk):
    with con:
        con.execute('UPDATE movie SET fsk = ? WHERE id = ?', (fsk, movie_id))


def titles_without_fsk(con):
    """Titles from TMDB whose age rating was never fetched (added before it was)."""
    return [dict(r) for r in con.execute(
        'SELECT id, kind, tmdb_id FROM movie WHERE tmdb_id IS NOT NULL AND fsk IS NULL')]


def series_to_check(con, older_than):
    return [dict(r) for r in con.execute(
        "SELECT id, tmdb_id FROM movie WHERE kind = 'serie' AND tmdb_id IS NOT NULL "
        "AND (tmdb_checked_at IS NULL OR tmdb_checked_at < ?)", (older_than,))]


def add_viewing(con, movie_id, present, watched_on, note=None, season=None):
    """present: names of everyone who was there. season: the season finished
    (series only, required there)."""
    pids = person_ids(con, present)
    m = con.execute('SELECT kind, seasons FROM movie WHERE id = ?', (movie_id,)).fetchone()
    if m is None:
        raise Problem('Title not found')
    if m['kind'] == 'film':
        if season is not None:
            raise Problem('A film has no seasons')
    elif not (isinstance(season, int) and not isinstance(season, bool) and 1 <= season <= (m['seasons'] or 99)):
        raise Problem('Season between 1 and {last}', last=m['seasons'] or 99)
    with con:
        cur = con.execute('INSERT INTO viewing(movie_id, watched_on, note, created_at, season) VALUES (?, ?, ?, ?, ?)',
                          (movie_id, watched_on, note or None, now_iso(), season))
        con.executemany('INSERT INTO viewing_person VALUES (?, ?)', [(cur.lastrowid, p) for p in pids])
        # Whoever was there has seen it now; the others still want it. A
        # series stays wanted until they are through the seasons aired.
        if season is None or season >= (m['seasons'] or 0):
            con.executemany('DELETE FROM want WHERE movie_id = ? AND person_id = ?', [(movie_id, p) for p in pids])
        _end_no_interest(con, movie_id, pids)
        return cur.lastrowid


def delete_viewing(con, viewing_id):
    with con:
        return con.execute('DELETE FROM viewing WHERE id = ?', (viewing_id,)).rowcount


def delete_movie(con, movie_id):
    # Viewings, ratings, wishes and cached offers go with it through
    # ON DELETE CASCADE, which needs PRAGMA foreign_keys (set in connect()).
    with con:
        return con.execute('DELETE FROM movie WHERE id = ?', (movie_id,)).rowcount


def set_rating(con, movie_id, person_name, stars):
    """stars 1..10, or None to take the rating back. An old comment stays."""
    p = person_by_name(con, person_name)
    if not p:
        raise Problem('Unknown person: {name}', name=person_name)
    with con:
        if stars is None:
            con.execute('DELETE FROM rating WHERE movie_id = ? AND person_id = ?', (movie_id, p['id']))
            return
        if isinstance(stars, bool) or not isinstance(stars, int) or not 1 <= stars <= 10:
            raise Problem('Rating between 1 and 10')
        con.execute('INSERT INTO rating(movie_id, person_id, stars, updated_at) VALUES (?, ?, ?, ?) '
                    'ON CONFLICT(movie_id, person_id) DO UPDATE SET stars = excluded.stars, '
                    'updated_at = excluded.updated_at',
                    (movie_id, p['id'], stars, now_iso()))
        _end_no_interest(con, movie_id, [p['id']])


def set_want(con, movie_id, person_name, on):
    p = person_by_name(con, person_name)
    if not p:
        raise Problem('Unknown person: {name}', name=person_name)
    with con:
        if on:
            con.execute('INSERT OR IGNORE INTO want(movie_id, person_id, added_at) VALUES (?, ?, ?)',
                        (movie_id, p['id'], now_iso()))
            _end_no_interest(con, movie_id, [p['id']])
        else:
            con.execute('DELETE FROM want WHERE movie_id = ? AND person_id = ?', (movie_id, p['id']))


def all_cached_providers(con, region):
    return [json.loads(r['payload']) for r in con.execute('SELECT payload FROM provider_cache WHERE region = ?', (region,))]


def cached_providers(con, movie_id, region):
    r = con.execute('SELECT payload, fetched_at FROM provider_cache WHERE movie_id = ? AND region = ?',
                    (movie_id, region)).fetchone()
    return (json.loads(r['payload']), r['fetched_at']) if r else (None, None)


def cache_providers(con, movie_id, region, payload):
    with con:
        con.execute('INSERT INTO provider_cache VALUES (?, ?, ?, ?) ON CONFLICT(movie_id, region) DO UPDATE SET '
                    'payload = excluded.payload, fetched_at = excluded.fetched_at',
                    (movie_id, region, json.dumps(payload, ensure_ascii=False), now_iso()))


# ---------- notices ----------

def add_notice(con, movie_id, event, detail, people):
    with con:
        con.execute('INSERT OR IGNORE INTO notice(movie_id, event, detail, people, created_at) VALUES (?, ?, ?, ?, ?)',
                    (movie_id, event, str(detail), json.dumps(list(people)), now_iso()))


def notices(con, since, unsent_only=False):
    """Notices from since on, oldest first, with their title; only those the
    webhook has not taken with unsent_only."""
    rows = con.execute(
        'SELECT n.movie_id, n.event, n.detail, n.people, n.created_at, m.title, m.kind, m.poster_path '
        'FROM notice n JOIN movie m ON m.id = n.movie_id WHERE n.created_at >= ? '
        + ('AND n.sent_at IS NULL ' if unsent_only else '') +
        'ORDER BY n.created_at, n.movie_id', (since,))
    return [{**dict(r), 'people': json.loads(r['people'])} for r in rows]


def pending_notices(con, since):
    """Unsent notices from since on, for the webhook."""
    return notices(con, since, unsent_only=True)


def prune_notices(con, before):
    with con:
        con.execute('DELETE FROM notice WHERE created_at < ?', (before,))


def mark_sent(con, rows):
    with con:
        con.executemany('UPDATE notice SET sent_at = ? WHERE movie_id = ? AND event = ? AND detail = ?',
                        [(now_iso(), r['movie_id'], r['event'], r['detail']) for r in rows])


# ---------- people ----------

def _person_name(con, name, person_id=None):
    name = (name or '').strip() if isinstance(name, str) else ''
    if not name:
        raise Problem('Name missing')
    if len(name) > 30 or ',' in name:
        raise Problem('Name: at most 30 characters, no comma')
    other = person_by_name(con, name)
    if other and other['id'] != person_id:
        raise Problem('{name} already exists', name=other['name'])
    return name


def add_person(con, name):
    name = _person_name(con, name)
    with con:
        return con.execute('INSERT INTO person(name) VALUES (?)', (name,)).lastrowid


def _visible_others(con, person_id):
    return con.execute('SELECT COUNT(*) FROM person WHERE hidden = 0 AND id != ?', (person_id,)).fetchone()[0]


KEEP = object()  # update_person: leave max_rating as it is


def update_person(con, person_id, name=None, hidden=None, max_rating=KEEP):
    if not con.execute('SELECT 1 FROM person WHERE id = ?', (person_id,)).fetchone():
        raise Missing('Person not found')
    if hidden and not _visible_others(con, person_id):
        raise Problem('At least one person stays visible')
    with con:
        if name is not None:
            con.execute('UPDATE person SET name = ? WHERE id = ?', (_person_name(con, name, person_id), person_id))
        if hidden is not None:
            con.execute('UPDATE person SET hidden = ? WHERE id = ?', (int(bool(hidden)), person_id))
        if max_rating is not KEEP:
            con.execute('UPDATE person SET max_rating = ? WHERE id = ?', (max_rating, person_id))


def delete_person(con, person_id):
    """Takes their wishes and ratings, and them out of every evening; an
    evening nobody is left at goes too."""
    if not con.execute('SELECT 1 FROM person WHERE id = ?', (person_id,)).fetchone():
        raise Missing('Person not found')
    if not _visible_others(con, person_id):
        raise Problem('At least one person stays visible')
    with con:
        con.execute('DELETE FROM person WHERE id = ?', (person_id,))
        con.execute('DELETE FROM viewing WHERE id NOT IN (SELECT viewing_id FROM viewing_person)')


# ---------- catching up ----------

UNSEEN_DAYS = 90  # "not seen" comes back to catch-up after this


def _unseen_cutoff():
    return (datetime.now(timezone.utc) - timedelta(days=UNSEEN_DAYS)).isoformat(timespec='seconds')


def skipped(con, person_id):
    """Titles catch-up leaves out for now: no interest, and not seen
    within the last UNSEEN_DAYS."""
    return {(r['kind'], r['tmdb_id']) for r in con.execute(
        "SELECT kind, tmdb_id FROM skip WHERE person_id = ? AND NOT (reason = 'unseen' AND added_at < ?)",
        (person_id, _unseen_cutoff()))}


def skip_row(con, person_id, kind, tmdb_id):
    r = con.execute('SELECT reason, title, year, poster_path FROM skip WHERE person_id = ? AND kind = ? AND tmdb_id = ?',
                    (person_id, kind, tmdb_id)).fetchone()
    return dict(r) if r else None


def answers(con, person_id):
    """The person's answers that live nowhere else, newest first."""
    return [dict(r) for r in con.execute(
        'SELECT kind, tmdb_id, reason, added_at, title, year, poster_path FROM skip WHERE person_id = ? '
        'ORDER BY added_at DESC, rowid DESC', (person_id,))]


def set_skip(con, person_id, kind, tmdb_id, on, reason='unseen', info=None):
    """An answer in catch-up that is neither seen nor wanted: unseen
    (neutral, returns after UNSEEN_DAYS) or no_interest (stays out, counts
    against the title in recommendations). info: title, year, poster_path
    for the list of answers."""
    i = info or {}
    with con:
        if on:
            con.execute('INSERT INTO skip(person_id, kind, tmdb_id, added_at, reason, title, year, poster_path) '
                        'VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(person_id, kind, tmdb_id) DO UPDATE SET '
                        'reason = excluded.reason, added_at = excluded.added_at, title = COALESCE(excluded.title, title), '
                        'year = COALESCE(excluded.year, year), poster_path = COALESCE(excluded.poster_path, poster_path)',
                        (person_id, kind, tmdb_id, now_iso(), reason, i.get('title'), i.get('year'), i.get('poster_path')))
        else:
            con.execute('DELETE FROM skip WHERE person_id = ? AND kind = ? AND tmdb_id = ?', (person_id, kind, tmdb_id))


def fill_skip_info(con, kind, tmdb_id, info):
    """Titles for answers stored without one."""
    with con:
        con.execute('UPDATE skip SET title = ?, year = ?, poster_path = ? WHERE kind = ? AND tmdb_id = ? AND title IS NULL',
                    (info.get('title'), info.get('year'), info.get('poster_path'), kind, tmdb_id))


def _end_no_interest(con, movie_id, pids):
    """Wanting, watching or rating a title ends "no interest"."""
    con.executemany("DELETE FROM skip WHERE person_id = ? AND reason = 'no_interest' "
                    "AND (kind, tmdb_id) = (SELECT kind, tmdb_id FROM movie WHERE id = ?)",
                    [(p, movie_id) for p in pids])


def set_no_interest(con, movie_id, person_name, on):
    """From the film page; takes the person off the list. Stored under the
    TMDB id like the answers in catch-up."""
    p = person_by_name(con, person_name) if isinstance(person_name, str) else None
    if not p:
        raise Problem('Unknown person: {name}', name=person_name)
    m = con.execute('SELECT kind, tmdb_id, title, year, poster_path FROM movie WHERE id = ?', (movie_id,)).fetchone()
    if not m or not m['tmdb_id']:
        raise Problem('No interest needs a title from TMDB')
    if on:
        set_want(con, movie_id, p['name'], False)
        set_skip(con, p['id'], m['kind'], m['tmdb_id'], True, 'no_interest', dict(m))
    else:
        with con:
            con.execute("DELETE FROM skip WHERE person_id = ? AND kind = ? AND tmdb_id = ? AND reason = 'no_interest'",
                        (p['id'], m['kind'], m['tmdb_id']))


def delete_viewings_of(con, movie_id, viewing_ids):
    """Only viewings of that title, for undoing a catch-up answer."""
    with con:
        con.executemany('DELETE FROM viewing WHERE id = ? AND movie_id = ?', [(v, movie_id) for v in viewing_ids])


# ---------- login ----------

SESSION_DAYS = 90  # signed in for this long after the last use


def sign_in(con, issuer, subject, name):
    """The account of this identity, created at its first login."""
    with con:
        con.execute('INSERT INTO account(issuer, subject, name, created_at) VALUES (?, ?, ?, ?) '
                    'ON CONFLICT(issuer, subject) DO UPDATE SET name = excluded.name', (issuer, subject, name, now_iso()))
    return con.execute('SELECT id FROM account WHERE issuer = ? AND subject = ?', (issuer, subject)).fetchone()['id']


def set_account_person(con, account_id, person_id):
    with con:
        con.execute('UPDATE account SET person_id = ?, asked = 1 WHERE id = ?', (person_id, account_id))


def add_session(con, token_hash, account_id, kind, device):
    with con:
        con.execute('INSERT INTO session(token_hash, account_id, kind, device, created_at, used_at) VALUES (?, ?, ?, ?, ?, ?)',
                    (token_hash, account_id, kind, device, now_iso(), now_iso()))


def sessions(con, issuer):
    """Every session still valid, the last used first. Those of another
    provider than the current one do not count."""
    return [dict(r) for r in con.execute(
        'SELECT s.id, s.token_hash, s.account_id, s.kind, s.device, s.created_at, s.used_at, a.name AS account, a.asked, '
        'p.name AS person FROM session s LEFT JOIN account a ON a.id = s.account_id LEFT JOIN person p ON p.id = a.person_id '
        'WHERE s.used_at > ? AND (s.account_id IS NULL OR a.issuer = ?) ORDER BY s.used_at DESC, s.id DESC',
        (now_iso(days=-SESSION_DAYS), issuer))]


def use_session(con, token_hash, issuer):
    """The valid session of a token, or None. Notes the use, once an hour."""
    s = next((s for s in sessions(con, issuer) if s['token_hash'] == token_hash), None)
    if s and s['used_at'] < now_iso(hours=-1):
        with con:
            con.execute('UPDATE session SET used_at = ? WHERE id = ?', (now_iso(), s['id']))
    return s


def delete_session(con, session_id):
    with con:
        return con.execute('DELETE FROM session WHERE id = ?', (session_id,)).rowcount


def add_code(con, code_hash, kind, minutes, account_id=None, challenge=None, device=None):
    with con:
        con.execute('INSERT INTO login_code VALUES (?, ?, ?, ?, ?, ?)',
                    (code_hash, kind, account_id, challenge, device, now_iso(minutes=minutes)))


def take_code(con, code_hash, kind):
    """The code's row, once and only while it is valid, else None."""
    row = con.execute('SELECT * FROM login_code WHERE code_hash = ? AND kind = ?', (code_hash, kind)).fetchone()
    with con:
        con.execute('DELETE FROM login_code WHERE code_hash = ? AND kind = ?', (code_hash, kind))
    return dict(row) if row and row['expires_at'] > now_iso() else None


def prune_logins(con):
    with con:
        con.execute('DELETE FROM session WHERE used_at <= ?', (now_iso(days=-SESSION_DAYS),))
        con.execute('DELETE FROM login_code WHERE expires_at <= ?', (now_iso(),))
