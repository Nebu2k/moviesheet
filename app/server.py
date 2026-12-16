"""MovieSheet: HTTP server with a JSON API and the static page.

  python3 -m app.server            # http://127.0.0.1:8080
  MOVIESHEET_DB=data/filme.db MOVIESHEET_PORT=8080 python3 -m app.server

Standard library only. Optional: TMDB_TOKEN (posters, search, streaming).
"""
import contextlib
import json
import mimetypes
import os
import re
import threading
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import db, i18n, logic, netflix, notify, tmdb

STATIC = Path(__file__).parent / 'static'
REGION = tmdb.REGION
# Where to look up prices: TMDB has none.
PRICE_SEARCH = {'DE': 'https://www.justwatch.com/de/Suche?q=', 'AT': 'https://www.justwatch.com/at/Suche?q=',
                'CH': 'https://www.justwatch.com/ch/Suche?q=', 'US': 'https://www.justwatch.com/us/search?q=',
                'GB': 'https://www.justwatch.com/uk/search?q='}
PROVIDER_TTL = timedelta(days=7)
WANTED_TTL = timedelta(days=1)  # titles on a watchlist, for notices
NOTICE_DAYS = 2  # a notice the webhook did not take by then is dropped
NOTICE_KEEP_DAYS = 30  # how long /api/notices has a notice for the app
# Raised when the JSON API gains something the iPhone app relies on, so the
# app can tell a server that is too old from one that fails.
# 1: /api/notices.
API_VERSION = 1
SERIES_TTL = timedelta(days=1)
AGE_TTL = timedelta(days=30)
KINDS = ('film', 'serie')
MAX_BODY = 64 * 1024
IMPORT_BODY = 8 * 1024 * 1024

LOCK = threading.Lock()
CON = None
CATALOG = {'at': None, 'items': []}
DISCOVER = {}  # (kind, page, max_rating) -> (fetched, hits, total_pages)
AGES = {}  # (kind, tmdb_id) -> (fetched, age rating), for catching up
TRAILERS = {}  # (kind, tmdb_id) -> (fetched, YouTube link or None)
CATCHUP_ACTIONS = ('rate', 'seen', 'want', 'skip', 'no_interest')


class ApiError(Exception):
    """An error for the page: an English template from i18n, translated when sent."""
    def __init__(self, status, template, **params):
        super().__init__(template.format(**params))
        self.status, self.template, self.params = status, template, params

    @classmethod
    def of(cls, status, e):
        plain = str(e).replace('{', '{{').replace('}', '}}')
        return cls(status, getattr(e, 'template', plain), **getattr(e, 'params', {}))


def need(cond, template, status=HTTPStatus.BAD_REQUEST, **params):
    if not cond:
        raise ApiError(status, template, **params)


def valid_day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


# ---------- handlers ----------

def people_names(with_hidden=False):
    return [p['name'] for p in db.people(CON, with_hidden)]


def who_param(q):
    """?who=Kim,Robin: the selected people, validated. Empty means nobody chosen."""
    who = [n.strip() for n in (q.get('who') or '').split(',') if n.strip()]
    known = people_names(with_hidden=True)
    for n in who:
        need(n in known, 'Unknown person: {name}', name=n)
    return [n for n in known if n in who]


def kind_param(q):
    kind = q.get('kind') or 'all'
    need(kind in KINDS + ('all',), 'kind: film, serie or all')
    return kind


SETTINGS = {'my_providers': [], 'my_stores': [], 'free_all': False, 'buy': False}


def settings():
    return {k: db.setting(CON, k, v) for k, v in SETTINGS.items()}


def ladder(kind):
    """The age ratings of REGION for kind, lowest first; kept in the
    settings, so a restart or a TMDB outage does not lose them."""
    key = f'ratings:{REGION}:{kind}'
    have = db.setting(CON, key)
    if have is None and tmdb.enabled():
        try:
            have = tmdb.ratings(kind)
        except OSError:
            return []
        db.set_setting(CON, key, have)
    return have or []


def get_state(_q, _b):
    people = [{**p, 'usage': db.person_usage(CON, p['id'])} for p in db.people(CON)]
    return {'api_version': API_VERSION, 'people': people, 'tmdb': tmdb.enabled(), 'region': REGION, 'ratings': ladder('film'),
            'price_search': PRICE_SEARCH.get(REGION), 'years': db.viewing_years(CON), **settings()}


def get_review(q, _b):
    year = q.get('year', '')
    return {**logic.review(db.movies(CON), int(year) if year.isdigit() else None), 'years': db.viewing_years(CON)}


def get_movies(q, _b):
    """status=watched: films all selected people watched together;
    status=watchlist: films all of them want to see. Nobody selected: all.
    status=all (the search): every title, each saying whether it is seen
    and listed for them."""
    who = who_param(q)
    kind = kind_param(q)
    items = [logic.summary(m, who) for m in db.movies(CON) if kind in ('all', m['kind'])]
    who = set(who)
    status = q.get('status', 'all')
    watched = lambda m: any(who <= set(g) for g in m['groups_watched'])
    # A series they have started with new seasons out is back on their list.
    wanted = lambda m: (bool(m['wanted_by']) and who <= set(m['wanted_by'])) or bool(m['new_seasons'])
    for m in items:
        m['seen'], m['listed'] = watched(m), wanted(m)
    if status == 'watched':
        items = [m for m in items if m['seen']]
        items.sort(key=lambda m: (m['last_watched'] or ''), reverse=True)
    elif status == 'watchlist':
        items = [m for m in items if m['listed']]
    text = logic.fold(q.get('q', ''))
    if text:
        items = [m for m in items if text in logic.fold(m['title'] + ' ' + ' '.join(m['genres']))]
    return {'items': items}


def get_movie(movie_id):
    m = db.movie(CON, movie_id)
    need(m, 'Title not found', HTTPStatus.NOT_FOUND)
    return m


def delete_movie(movie_id):
    need(db.delete_movie(CON, movie_id), 'Title not found', HTTPStatus.NOT_FOUND)
    return {'deleted': movie_id}


def find_existing(title, year, kind, tmdb_id):
    """The title if it is already there: the same TMDB id, or typed by hand
    the same way."""
    for m in db.movies(CON):
        if tmdb_id and m['kind'] == kind and m['tmdb_id'] == tmdb_id:
            return m
        if not tmdb_id and title and logic.same_title(m, title, year, kind):
            return m
    return None


def post_movie(_q, b):
    """Adds a title, or, when it is already there, only the wishes; then
    the answer says existing: true."""
    title = (b.get('title') or '').strip()
    tmdb_id = b.get('tmdb_id')
    kind = b.get('kind') or 'film'
    need(kind in KINDS, 'kind: film or serie')
    need(title or tmdb_id, 'Title missing')
    need(tmdb_id is None or (isinstance(tmdb_id, int) and not isinstance(tmdb_id, bool)), 'tmdb_id: a number')
    year = b.get('year')
    need(year in (None, '') or (str(year).isdigit() and 1880 <= int(year) <= 2100), 'Invalid year')
    wanted_by = b.get('wanted_by') or []
    need(isinstance(wanted_by, list) and all(isinstance(n, str) and db.person_by_name(CON, n) for n in wanted_by),
         'wanted_by: a list of known names')
    old = find_existing(title, year, kind, tmdb_id)
    if old:
        for name in wanted_by:
            db.set_want(CON, old['id'], name, True)
        return {**get_movie(old['id']), 'existing': True}
    details = tmdb.details(tmdb_id, kind) if (tmdb_id and tmdb.enabled()) else None
    movie_id = db.add_movie(CON, title, int(year) if year else None, details, kind)
    for name in wanted_by:
        db.set_want(CON, movie_id, name, True)
    m = get_movie(movie_id)
    try:
        providers_for(m)  # so the recommendations know it right away
    except OSError:
        pass  # warm_providers tries again within the hour
    return m


def post_viewing(movie_id, b):
    get_movie(movie_id)
    # No day is fine: films added from memory have none.
    day = b.get('watched_on') or None
    if day is not None:
        need(valid_day(day), 'Date as YYYY-MM-DD')
        need(day <= (date.today() + timedelta(days=1)).isoformat(), 'The date is in the future')
    try:
        db.add_viewing(CON, movie_id, b.get('present'), day, season=b.get('season'))
    except ValueError as e:
        raise ApiError.of(HTTPStatus.BAD_REQUEST, e) from e
    return get_movie(movie_id)


def post_rating(movie_id, b):
    get_movie(movie_id)
    try:
        db.set_rating(CON, movie_id, b.get('person', ''), b.get('stars'))
    except (ValueError, TypeError) as e:
        raise ApiError.of(HTTPStatus.BAD_REQUEST, e) from e
    return get_movie(movie_id)


def post_no_interest(movie_id, b):
    get_movie(movie_id)
    need(isinstance(b.get('on'), bool), 'on: true or false')
    try:
        db.set_no_interest(CON, movie_id, b.get('person'), b['on'])
    except ValueError as e:
        raise ApiError.of(HTTPStatus.BAD_REQUEST, e) from e
    return get_movie(movie_id)


def post_want(movie_id, b):
    get_movie(movie_id)
    try:
        db.set_want(CON, movie_id, b.get('person', ''), bool(b.get('on', True)))
    except ValueError as e:
        raise ApiError.of(HTTPStatus.BAD_REQUEST, e) from e
    return get_movie(movie_id)


def fresh_enough(movie, cached, fetched):
    # Offers cached before free and ads were kept count as stale.
    ttl = WANTED_TTL if movie.get('wanted_by') else PROVIDER_TTL
    return (cached is not None and 'ads' in cached
            and datetime.fromisoformat(fetched) > datetime.now(timezone.utc) - ttl)


def store_offers(movie, fresh, p=None):
    """Cache fresh offers. A title on a watchlist that is newly on the
    household's services becomes a notice, with or without a webhook: the
    iPhone app reads them too."""
    old, _ = db.cached_providers(CON, movie['id'], REGION)
    db.cache_providers(CON, movie['id'], REGION, fresh)
    if movie.get('wanted_by'):
        for name in logic.newly_available(old, fresh, p or prefs()):
            db.add_notice(CON, movie['id'], 'available', name, movie['wanted_by'])


def providers_for(movie):
    """Streaming offers for one title, cached for a week (a day when it is
    on a watchlist). None without TMDB."""
    if not (tmdb.enabled() and movie.get('tmdb_id')):
        return None
    cached, fetched = db.cached_providers(CON, movie['id'], REGION)
    if fresh_enough(movie, cached, fetched):
        return cached
    fresh = tmdb.providers(movie['tmdb_id'], movie['kind'])
    store_offers(movie, fresh)
    return fresh


def provider_names():
    """TMDB id -> name of every service seen in the offers or the catalog."""
    names = {p['id']: p['name'] for p in CATALOG['items']}
    for payload in db.all_cached_providers(CON, REGION):
        for kind in tmdb.OFFER_KINDS:
            names.update({p['id']: p['name'] for p in payload.get(kind) or []})
    return names


def prefs():
    s = settings()
    names = provider_names()
    fams = lambda ids: {logic.provider_family(names[i]) for i in ids if i in names}
    return {'mine': fams(s['my_providers']), 'stores': fams(s['my_stores']), 'free_all': s['free_all'], 'buy': s['buy']}


def get_recommendations(q, _b):
    who = who_param(q) or people_names()
    kind = kind_param(q)
    movies = [m for m in db.movies(CON) if kind in ('all', m['kind'])]
    p = prefs()
    available = {}
    if (p['mine'] or p['free_all'] or p['buy']) and tmdb.enabled():
        for m in movies:
            if m['tmdb_id'] and not logic.watched_together(m, who):
                # The cache, even a stale one: warm_providers keeps it fresh in
                # the background. Only a title never fetched is fetched here.
                cached, _ = db.cached_providers(CON, m['id'], REGION)
                if cached is None:
                    try:
                        cached = providers_for(m)
                    except OSError:
                        continue  # warm_providers tries again within the hour
                available[m['id']] = logic.match_offers(cached, p)
    rating, names = logic.age_limit(db.people(CON), who, ladder('film'))
    lifted = q.get('all_ages') == '1'
    allowed = None
    if rating and not lifted:
        ladders = {k: ladder(k) for k in KINDS}
        allowed = lambda m: logic.within(m['fsk'], rating, ladders[m['kind']])
    out = logic.recommend(movies, who, available, allowed=allowed)
    out['age_limit'] = {'rating': rating, 'names': names, 'lifted': lifted} if rating else None
    return out


def trailer_for(movie):
    """The trailer link, kept a month; an earlier one while TMDB is away."""
    key, now = (movie['kind'], movie['tmdb_id']), datetime.now(timezone.utc)
    hit = TRAILERS.get(key)
    if not hit or hit[0] < now - AGE_TTL:
        try:
            hit = TRAILERS[key] = (now, tmdb.trailer(movie['tmdb_id'], movie['kind']))
        except OSError:
            return hit[1] if hit else None
    return hit[1]


def get_offers(movie_id):
    """Streaming offers of a title, and its trailer."""
    movie = get_movie(movie_id)
    payload = providers_for(movie)
    return {'region': REGION, 'offers': logic.offer_groups(payload, prefs()) if payload else None,
            'link': (payload or {}).get('link'), 'trailer': trailer_for(movie) if payload else None}


def refresh_series():
    """Seasons and status of every series from TMDB, at most once a day each,
    so a new season shows up without anyone opening the series."""
    if not tmdb.enabled():
        return
    with LOCK:
        due = db.series_to_check(CON, (datetime.now(timezone.utc) - SERIES_TTL).replace(microsecond=0).isoformat())
    for s in due:
        try:
            fresh = tmdb.details(s['tmdb_id'], 'serie')
        except OSError as e:
            print(f'TMDB series refresh {s["id"]}: {e.__class__.__name__}', flush=True)
            continue
        with LOCK:
            m = db.movie(CON, s['id'])
            db.update_series(CON, s['id'], fresh)
            fans = logic.started_by(m) if m else []
            if fans and m['seasons'] and (fresh.get('seasons') or 0) > m['seasons']:
                db.add_notice(CON, m['id'], 'new_season', fresh['seasons'], fans)


def warm_providers():
    """Streaming offers of every title, renewed when older than a week (a
    day on a watchlist), so the recommendations read them from the cache."""
    if not tmdb.enabled():
        return
    with LOCK:
        due = []
        for m in db.movies(CON):
            cached, fetched = db.cached_providers(CON, m['id'], REGION)
            if m['tmdb_id'] and not fresh_enough(m, cached, fetched):
                due.append(m)
        p = prefs()
    for m in due:
        try:
            fresh = tmdb.providers(m['tmdb_id'], m['kind'])
        except OSError as e:
            print(f'TMDB providers {m["id"]}: {e.__class__.__name__}', flush=True)
            continue
        with LOCK:
            if db.movie(CON, m['id']):
                store_offers(m, fresh, p)


def send_notices():
    """Post pending notices to the webhook; when it fails, the rest waits
    for the next round, for NOTICE_DAYS at most."""
    if not notify.URL:
        return
    since = (datetime.now(timezone.utc) - timedelta(days=NOTICE_DAYS)).replace(microsecond=0).isoformat()
    with LOCK:
        rows = db.pending_notices(CON, since)
    for payload, covered in notify.messages(rows):
        try:
            notify.post(payload)
        except OSError as e:
            print(f'Notification webhook: {e.__class__.__name__}', flush=True)
            return
        with LOCK:
            db.mark_sent(CON, covered)


def prune_notices():
    before = (datetime.now(timezone.utc) - timedelta(days=NOTICE_KEEP_DAYS)).replace(microsecond=0).isoformat()
    with LOCK:
        db.prune_notices(CON, before)


def get_notices(q, _b):
    """Notices for the iPhone app's notifications, from since on (an ISO
    time with its zone), NOTICE_KEEP_DAYS at most. "now" is the server's
    clock taken before the query: the app's next since, so a notice made
    while it asks comes again and none falls between two calls; the app
    shows each key once."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    since = now - timedelta(days=NOTICE_KEEP_DAYS)
    if q.get('since'):
        try:
            asked = datetime.fromisoformat(q['since'].strip().replace('Z', '+00:00'))
        except ValueError:
            asked = None
        need(asked is not None, 'Not a time: {value}', value=q['since'])
        if asked.tzinfo is None:
            asked = asked.replace(tzinfo=timezone.utc)
        since = max(since, asked.astimezone(timezone.utc).replace(microsecond=0))
    items = [{'key': f"{r['movie_id']}:{r['event']}:{r['detail']}:{r['created_at']}", 'movie_id': r['movie_id'],
              'event': r['event'], 'detail': r['detail'], 'people': r['people'], 'title': r['title'],
              'kind': r['kind'], 'poster_path': r['poster_path']}
             for r in db.notices(CON, since.isoformat())]
    return {'items': items, 'now': now.strftime('%Y-%m-%dT%H:%M:%SZ')}


def backfill_fsk():
    """Fetch the age rating of titles added before it was stored."""
    if not tmdb.enabled():
        return
    with LOCK:
        due = db.titles_without_fsk(CON)
    for t in due:
        try:
            fsk = tmdb.details(t['tmdb_id'], t['kind'])['fsk']
        except OSError as e:
            print(f'TMDB age rating {t["id"]}: {e.__class__.__name__}', flush=True)
            continue
        with LOCK:
            db.set_fsk(CON, t['id'], fsk)


def refresh_loop():
    while True:
        backfill_fsk()
        refresh_series()
        warm_providers()
        prune_notices()
        send_notices()
        threading.Event().wait(3600)


def get_tmdb_search(q, _b):
    """TMDB hits; one already in the library carries it as "existing"."""
    need(tmdb.enabled(), 'TMDB is not set up (TMDB_TOKEN)', HTTPStatus.SERVICE_UNAVAILABLE)
    need(q.get('q'), 'Search term missing')
    have = {(m['kind'], m['tmdb_id']): m for m in db.movies(CON) if m['tmdb_id']}
    items = tmdb.search(q['q'], q.get('year') or None)
    for it in items:
        m = have.get((it['kind'], it['tmdb_id']))
        it['existing'] = logic.brief(m) if m else None
    return {'items': items}


def get_library_match(q, _b):
    """Titles already there that the typed text names, also without TMDB."""
    return {'items': logic.library_matches(db.movies(CON), q.get('q') or '')}


def get_provider_catalog(_q, _b):
    """The services grouped for the settings: subscriptions, free, shops,
    and the rest of TMDB's list."""
    need(tmdb.enabled(), 'TMDB is not set up (TMDB_TOKEN)', HTTPStatus.SERVICE_UNAVAILABLE)
    if not CATALOG['at'] or CATALOG['at'] < datetime.now(timezone.utc) - timedelta(days=1):
        try:
            CATALOG['items'] = tmdb.provider_catalog()
            CATALOG['at'] = datetime.now(timezone.utc)
        except OSError:
            pass  # the services of the titles are enough to tick yours
    return {'region': REGION, 'items': logic.group_providers(CATALOG['items'], db.all_cached_providers(CON, REGION))}


def put_settings(_q, b):
    for key in ('my_providers', 'my_stores'):
        if key in b:
            need(isinstance(b[key], list) and all(isinstance(x, int) and not isinstance(x, bool) for x in b[key]),
                 '{key}: a list of TMDB provider ids', key=key)
            db.set_setting(CON, key, sorted(set(b[key])))
    for key in ('free_all', 'buy'):
        if key in b:
            need(isinstance(b[key], bool), '{key}: true or false', key=key)
            db.set_setting(CON, key, b[key])
    return get_state({}, {})


# ---------- catching up ----------

def discover_page(kind, page, max_rating):
    key = (kind, page, max_rating)
    hit = DISCOVER.get(key)
    if not hit or hit[0] < datetime.now(timezone.utc) - timedelta(days=1):
        hits, total = tmdb.discover(kind, page, max_rating)
        for h in hits:
            h['genres'] = tmdb.genres(h.pop('genre_ids'), kind)
        hit = DISCOVER[key] = (datetime.now(timezone.utc), hits, total)
    return hit[1], hit[2]


def age_ratings(keys):
    """Age ratings of TMDB titles, fetched side by side and kept a month;
    one TMDB did not answer for is missing."""
    now = datetime.now(timezone.utc)
    due = [k for k in dict.fromkeys(keys) if k not in AGES or AGES[k][0] < now - AGE_TTL]

    def fetch(k):
        try:
            return tmdb.age_rating(k[1], k[0])
        except OSError:
            return None
    if due:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for k, rating in zip(due, pool.map(fetch, due)):
                if rating is not None:
                    AGES[k] = (now, rating)
    return {k: AGES[k][1] for k in keys if k in AGES}


def catchup_person(name):
    p = db.person_by_name(CON, name or '') if isinstance(name, str) else None
    need(p, 'Unknown person: {name}', name=name)
    return p


def catchup_match(movies, it):
    """The library entry for a TMDB title: the same id, or one added by
    hand under its title or original title."""
    for m in movies:
        if m['kind'] == it['kind'] and m['tmdb_id'] == it['tmdb_id']:
            return m
    for m in movies:
        if not m['tmdb_id'] and any(t and logic.same_title(m, t, it.get('year'), it['kind'])
                                    for t in (it.get('title'), it.get('original_title'))):
            return m
    return None


def get_catchup(q, _b):
    """Well-known titles this person has not answered yet, from page on,
    and the page to ask for next (null: no more)."""
    need(tmdb.enabled(), 'TMDB is not set up (TMDB_TOKEN)', HTTPStatus.SERVICE_UNAVAILABLE)
    p = catchup_person(q.get('person'))
    kind = kind_param(q)
    # Only what the person's age limit allows, where the region rates the kind.
    max_rating = p['max_rating'] if p['max_rating'] in ladder('film') else None
    page = int(q['page']) if (q.get('page') or '').isdigit() else 1
    need(page >= 1, 'page from 1')
    wanted = [k for k in KINDS if kind in ('all', k)]
    kinds = [k for k in wanted if max_rating is None or max_rating in ladder(k)]
    limit = {'age_limit': max_rating, 'left_out': [k for k in wanted if k not in kinds]}
    if not kinds:
        return {'items': [], 'next': None, **limit}
    movies = db.movies(CON)
    skipped = db.skipped(CON, p['id'])
    out, totals = [], {}
    for _ in range(6):  # a few pages at most per request; the page asks again
        active = [k for k in kinds if page <= totals.get(k, 500)]
        if not active:
            break
        batch = []
        for k in active:
            hits, totals[k] = discover_page(k, page, max_rating)
            batch += hits
        page += 1
        for it in sorted(batch, key=lambda h: -h['votes']):
            m = catchup_match(movies, it)
            if (it['kind'], it['tmdb_id']) in skipped:
                continue
            if m and (p['name'] in logic.seen_by(m) or p['name'] in m['wanted_by']):
                continue
            out.append({**it, 'movie_id': m['id'] if m else None, 'fsk': m['fsk'] if m else None,
                        'others': {'ratings': {r['person']: r['stars'] for r in m['ratings']},
                                   'wanted_by': m['wanted_by'], 'seen_by': logic.seen_by(m)} if m else None})
        if len(out) >= 10:
            break
    ages = age_ratings([(it['kind'], it['tmdb_id']) for it in out if it['fsk'] is None])
    for it in out:
        if it['fsk'] is None:
            it['fsk'] = ages.get((it['kind'], it['tmdb_id']))
    if max_rating:  # TMDB's filter can go by another release than the one shown
        out = [it for it in out if not it['fsk'] or logic.within(it['fsk'], max_rating, ladder(it['kind']))]
    more = any(page <= totals.get(k, 500) for k in kinds)
    return {'items': out, 'next': page if more else None, **limit}


def catchup_info(b):
    """Title, year and poster as the page sends them, for the list of answers."""
    title, year, poster = b.get('title'), b.get('year'), b.get('poster_path')
    return {'title': title.strip()[:300] if isinstance(title, str) and title.strip() else None,
            'year': year if isinstance(year, int) and not isinstance(year, bool) and 1870 <= year <= 2100 else None,
            'poster_path': poster if isinstance(poster, str) and re.fullmatch(r'/[\w.-]{1,200}', poster) else None}


def post_catchup(_q, b):
    """One answer: rate (seen, with stars), seen (without), want, skip
    (not seen), no_interest. Also changes an earlier skip or no_interest.
    Puts the title into the library if needed; a series counts as seen up
    to its last aired season. The answer carries what undo needs."""
    p = catchup_person(b.get('person'))
    kind, tmdb_id, action = b.get('kind'), b.get('tmdb_id'), b.get('action')
    need(kind in KINDS, 'kind: film or serie')
    need(isinstance(tmdb_id, int) and not isinstance(tmdb_id, bool) and tmdb_id > 0, 'tmdb_id: a number')
    need(action in CATCHUP_ACTIONS, 'action: rate, seen, want, skip or no_interest')
    was = db.skip_row(CON, p['id'], kind, tmdb_id)
    if action in ('skip', 'no_interest'):
        db.set_skip(CON, p['id'], kind, tmdb_id, True, 'unseen' if action == 'skip' else 'no_interest', catchup_info(b))
        return {'undo': {'skip': True, 'kind': kind, 'tmdb_id': tmdb_id, 'was': was}}
    stars = b.get('stars')
    if action == 'rate':
        need(isinstance(stars, int) and not isinstance(stars, bool) and 1 <= stars <= 10, 'stars: 1 to 10')
    movies = db.movies(CON)
    m = catchup_match(movies, {'kind': kind, 'tmdb_id': tmdb_id})
    created = False
    if m is None:
        need(tmdb.enabled(), 'TMDB is not set up (TMDB_TOKEN)', HTTPStatus.SERVICE_UNAVAILABLE)
        details = tmdb.details(tmdb_id, kind)
        m = catchup_match(movies, details)
        if m is None:
            created = True
            m = get_movie(db.add_movie(CON, details['title'] or '?', None, details, kind))
    undo = {'movie_id': m['id'], 'created': created, 'kind': kind, 'tmdb_id': tmdb_id, 'was': was}
    if was:
        db.set_skip(CON, p['id'], kind, tmdb_id, False)
    if action == 'want':
        db.set_want(CON, m['id'], p['name'], True)
        undo['want'] = True
    else:
        undo['had_want'] = p['name'] in m['wanted_by']
        seasons = range(1, (m['seasons'] or 1) + 1) if kind == 'serie' else [None]
        undo['viewings'] = [db.add_viewing(CON, m['id'], [p['name']], None, season=s) for s in seasons]
        if action == 'rate':
            db.set_rating(CON, m['id'], p['name'], stars)
            undo['rated'] = True
    return {'undo': undo, 'movie_id': m['id']}


def restore_skip(p, u):
    """The earlier skip or no_interest an undone answer replaced."""
    was = u.get('was')
    if isinstance(was, dict) and was.get('reason') in ('unseen', 'no_interest'):
        db.set_skip(CON, p['id'], u['kind'], u['tmdb_id'], True, was['reason'], catchup_info(was))


def post_catchup_undo(_q, b):
    """Takes an answer back. {skip: true, kind, tmdb_id} alone forgets a
    skip or no_interest: catch-up shows the title again."""
    p = catchup_person(b.get('person'))
    u = b.get('undo')
    need(isinstance(u, dict), 'undo missing')
    if u.get('skip') or u.get('was'):
        need(u.get('kind') in KINDS and isinstance(u.get('tmdb_id'), int), 'undo: kind and tmdb_id')
    if u.get('skip'):
        db.set_skip(CON, p['id'], u['kind'], u['tmdb_id'], False)
        restore_skip(p, u)
        return {'ok': True}
    need(isinstance(u.get('movie_id'), int), 'undo: movie_id')
    m = get_movie(u['movie_id'])
    ids = u.get('viewings') or []
    need(isinstance(ids, list) and all(isinstance(i, int) for i in ids), 'undo: viewings')
    db.delete_viewings_of(CON, m['id'], ids)
    if u.get('rated'):
        db.set_rating(CON, m['id'], p['name'], None)
    if u.get('want'):
        db.set_want(CON, m['id'], p['name'], False)
    if u.get('had_want'):
        db.set_want(CON, m['id'], p['name'], True)
    m = get_movie(m['id'])
    if u.get('created') and not (m['viewings'] or m['ratings'] or m['wanted_by']):
        db.delete_movie(CON, m['id'])
    restore_skip(p, u)
    return {'ok': True}


def get_catchup_answers(q, _b):
    """Not seen and no interest of one person, newest first; titles missing
    from older answers come from TMDB once."""
    p = catchup_person(q.get('person'))
    rows = db.answers(CON, p['id'])
    if tmdb.enabled():
        for r in [r for r in rows if not r['title']][:40]:
            try:
                d = tmdb.details(r['tmdb_id'], r['kind'])
            except urllib.error.HTTPError:
                continue
            except OSError:
                break
            db.fill_skip_info(CON, r['kind'], r['tmdb_id'], d)
            r.update(title=d.get('title'), year=d.get('year'), poster_path=d.get('poster_path'))
    for r in rows:
        back = datetime.fromisoformat(r['added_at']) + timedelta(days=db.UNSEEN_DAYS)
        r['returns_on'] = back.date().isoformat() if r['reason'] == 'unseen' else None
    return {'items': rows, 'unseen_days': db.UNSEEN_DAYS}


def person_call(fn, *args):
    try:
        fn(CON, *args)
    except LookupError as e:
        raise ApiError.of(HTTPStatus.NOT_FOUND, e) from e
    except ValueError as e:
        raise ApiError.of(HTTPStatus.BAD_REQUEST, e) from e
    return get_state({}, {})


def put_person(person_id, b):
    need(b.get('hidden') is None or isinstance(b['hidden'], bool), 'hidden: true or false')
    limit = b.get('max_rating', db.KEEP)
    need(limit is db.KEEP or limit is None or (isinstance(limit, str) and limit in ladder('film')),
         'Unknown age rating: {rating}', rating=limit)
    return person_call(db.update_person, person_id, b.get('name'), b.get('hidden'), limit)


def seen_by(m, person):
    """Whether the person saw the title at all, and which seasons."""
    vs = [v for v in m['viewings'] if person in v['present']]
    return bool(vs), {v['season'] for v in vs if v['season']}


def post_netflix(_q, b):
    """A Netflix history of one person: each title with its TMDB match and
    whether it is new for them. Stores nothing."""
    with LOCK:
        p = catchup_person(b.get('person'))
        need(tmdb.enabled(), 'TMDB is not set up (TMDB_TOKEN)', HTTPStatus.SERVICE_UNAVAILABLE)
        need(isinstance(b.get('csv'), str), 'csv: the file as text')
        movies = db.movies(CON)
    entries = netflix.parse(b['csv'])
    need(entries, 'No titles in this file')

    def match(e):
        return tmdb.find(e['name'], e['kind']) or (tmdb.find(e['name'], 'serie') if e['kind'] == 'film' else None)
    with ThreadPoolExecutor(6) as pool:
        hits = list(pool.map(match, entries))
    items = []
    for e, hit in zip(entries, hits):
        seasons = sorted(e['seasons'])
        status = 'missing'
        if hit:
            m = catchup_match(movies, hit)
            seen, done = seen_by(m, p['name']) if m else (False, set())
            if hit['kind'] == 'film':
                status = 'seen' if seen else 'new'
            else:
                status = 'seen' if set(seasons or [1]) <= done else 'partly' if done else 'new'
        items.append({'name': e['name'], 'last': e['last'], 'count': e['count'], 'status': status,
                      'seasons': [{'season': n, 'day': e['seasons'][n]} for n in seasons],
                      'match': {k: hit[k] for k in ('kind', 'tmdb_id', 'title', 'year', 'poster_path')} if hit else None})
    return {'items': items}


def post_netflix_apply(_q, b):
    """Enters the chosen titles as seen by the person, on the days Netflix
    names. Films and seasons they already have stay as they are."""
    items = b.get('items')
    need(isinstance(items, list) and items, 'items: the titles to enter')
    for it in items:
        need(isinstance(it, dict) and it.get('kind') in KINDS and isinstance(it.get('tmdb_id'), int)
             and not isinstance(it['tmdb_id'], bool), 'kind and tmdb_id for each title')
        need(it.get('last') is None or valid_day(it['last']), 'Date as YYYY-MM-DD')
        for s in it.get('seasons') or []:
            need(isinstance(s, dict) and isinstance(s.get('season'), int) and not isinstance(s['season'], bool)
                 and s['season'] >= 1 and (s.get('day') is None or valid_day(s['day'])), 'seasons: season and day')
    with LOCK:
        p = catchup_person(b.get('person'))
        movies = db.movies(CON)
        missing = [it for it in items if catchup_match(movies, it) is None]
    need(not missing or tmdb.enabled(), 'TMDB is not set up (TMDB_TOKEN)', HTTPStatus.SERVICE_UNAVAILABLE)
    with ThreadPoolExecutor(6) as pool:
        details = dict(zip(((it['kind'], it['tmdb_id']) for it in missing),
                           pool.map(lambda it: tmdb.details(it['tmdb_id'], it['kind']), missing)))
    titles = viewings = 0
    with LOCK:
        movies = db.movies(CON)
        for it in items:
            kind = it['kind']
            m = catchup_match(movies, it)
            if m is None:
                d = details[(kind, it['tmdb_id'])]
                m = catchup_match(movies, d) or get_movie(db.add_movie(CON, d['title'] or '?', None, d, kind))
                movies.append(m)
            seen, done = seen_by(m, p['name'])
            added = []
            if kind == 'film' and not seen:
                added.append(db.add_viewing(CON, m['id'], [p['name']], it.get('last')))
            for s in (it.get('seasons') or [{'season': 1, 'day': it.get('last')}]) if kind == 'serie' else []:
                if s['season'] not in done and s['season'] <= (m['seasons'] or 99):
                    added.append(db.add_viewing(CON, m['id'], [p['name']], s.get('day'), season=s['season']))
                    done.add(s['season'])
            titles += bool(added)
            viewings += len(added)
    return {'titles': titles, 'viewings': viewings}


# Imports carry a whole file and talk to TMDB for a while: they lock the
# database only around their own reads and writes.
IMPORTS = {post_netflix, post_netflix_apply}

ROUTES = [
    ('GET', r'/api/state', get_state),
    ('GET', r'/api/movies', get_movies),
    ('POST', r'/api/movies', post_movie),
    ('GET', r'/api/movies/(\d+)', lambda m, q, b: get_movie(int(m[1]))),
    ('DELETE', r'/api/movies/(\d+)', lambda m, q, b: delete_movie(int(m[1]))),
    ('GET', r'/api/movies/(\d+)/providers', lambda m, q, b: get_offers(int(m[1]))),
    ('POST', r'/api/movies/(\d+)/viewings', lambda m, q, b: post_viewing(int(m[1]), b)),
    ('DELETE', r'/api/viewings/(\d+)', lambda m, q, b: {'deleted': db.delete_viewing(CON, int(m[1]))}),
    ('POST', r'/api/movies/(\d+)/ratings', lambda m, q, b: post_rating(int(m[1]), b)),
    ('POST', r'/api/movies/(\d+)/wants', lambda m, q, b: post_want(int(m[1]), b)),
    ('POST', r'/api/movies/(\d+)/no-interest', lambda m, q, b: post_no_interest(int(m[1]), b)),
    ('POST', r'/api/people', lambda q, b: person_call(db.add_person, b.get('name'))),
    ('PUT', r'/api/people/(\d+)', lambda m, q, b: put_person(int(m[1]), b)),
    ('DELETE', r'/api/people/(\d+)', lambda m, q, b: person_call(db.delete_person, int(m[1]))),
    ('GET', r'/api/library-match', get_library_match),
    ('GET', r'/api/catchup', get_catchup),
    ('POST', r'/api/catchup', post_catchup),
    ('POST', r'/api/catchup/undo', post_catchup_undo),
    ('GET', r'/api/catchup/answers', get_catchup_answers),
    ('GET', r'/api/recommendations', get_recommendations),
    ('GET', r'/api/review', get_review),
    ('POST', r'/api/import/netflix', post_netflix),
    ('POST', r'/api/import/netflix/apply', post_netflix_apply),
    ('GET', r'/api/tmdb/search', get_tmdb_search),
    ('PUT', r'/api/settings', put_settings),
    ('GET', r'/api/provider-catalog', get_provider_catalog),
    ('GET', r'/api/notices', get_notices),
]


class Handler(BaseHTTPRequestHandler):
    server_version = 'moviesheet'

    def log_message(self, fmt, *args):
        if os.environ.get('MOVIESHEET_QUIET') != '1':
            super().log_message(fmt, *args)

    def _send(self, status, body, ctype='application/json; charset=utf-8'):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' https://image.tmdb.org data:; "
                         "style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def _error(self, status, template, **params):
        lang = i18n.language(self.headers.get('Accept-Language'))
        return self._send(status, {'error': i18n.text(lang, template, params)})

    def _api(self, method):
        url = urlparse(self.path)
        q = {k: v[-1] for k, v in parse_qs(url.query).items()}
        for verb, pattern, fn in ROUTES:
            m = re.fullmatch(pattern, url.path)
            if verb != method or not m:
                continue
            body = {}
            if method in ('POST', 'PUT'):
                length = int(self.headers.get('Content-Length') or 0)
                if length > (IMPORT_BODY if fn in IMPORTS else MAX_BODY):
                    return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, 'Request too large')
                try:
                    body = json.loads(self.rfile.read(length) or b'{}')
                except json.JSONDecodeError:
                    return self._error(HTTPStatus.BAD_REQUEST, 'Invalid JSON')
                if not isinstance(body, dict):
                    return self._error(HTTPStatus.BAD_REQUEST, 'JSON object expected')
            try:
                with contextlib.nullcontext() if fn in IMPORTS else LOCK:
                    out = fn(m, q, body) if m.groups() else fn(q, body)
                created = method == 'POST' and url.path == '/api/movies' and not out.get('existing')
                return self._send(HTTPStatus.CREATED if created else HTTPStatus.OK, out)
            except ApiError as e:
                return self._error(e.status, e.template, **e.params)
            except OSError as e:  # TMDB unreachable and the like
                return self._error(HTTPStatus.BAD_GATEWAY, 'External service unreachable: {error}', error=e.__class__.__name__)
        return self._error(HTTPStatus.NOT_FOUND, 'Not found')

    def _static(self):
        path = urlparse(self.path).path
        if path == '/healthz':
            return self._send(HTTPStatus.OK, b'ok\n', 'text/plain')
        rel = 'index.html' if path in ('/', '') else path.lstrip('/')
        target = (STATIC / rel).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self._send(HTTPStatus.NOT_FOUND, b'not found\n', 'text/plain')
        ctype = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype in ('application/javascript', 'image/svg+xml'):
            ctype += '; charset=utf-8'
        return self._send(HTTPStatus.OK, target.read_bytes(), ctype)

    def do_GET(self):
        return self._api('GET') if self.path.startswith('/api/') else self._static()

    def do_HEAD(self):
        return self.do_GET()

    def do_POST(self):
        return self._api('POST')

    def do_PUT(self):
        return self._api('PUT')

    def do_DELETE(self):
        return self._api('DELETE')


def make_server(db_path, host='127.0.0.1', port=8080):
    global CON
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    CON = db.connect(db_path)
    return ThreadingHTTPServer((host, port), Handler)


def main():
    host = os.environ.get('MOVIESHEET_HOST', '127.0.0.1')
    port = int(os.environ.get('MOVIESHEET_PORT', '8080'))
    srv = make_server(os.environ.get('MOVIESHEET_DB', 'data/moviesheet.db'), host, port)
    threading.Thread(target=refresh_loop, daemon=True).start()
    print(f'MovieSheet on http://{host}:{port}  (TMDB: {"on" if tmdb.enabled() else "off"})', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
