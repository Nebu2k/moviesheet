"""TMDB client (urllib, no dependencies). Optional: without TMDB_TOKEN the
app works with hand-entered titles and shows no posters or streaming info.

Licence: the TMDB API is free for non-commercial use with attribution (the
page footer carries it). Streaming availability comes from TMDB's
watch/providers endpoint, whose data is JustWatch's and must be credited
to JustWatch; JustWatch's own API is for contract partners only.
"""
import json
import os
import urllib.parse
import urllib.request

API = 'https://api.themoviedb.org/3'
IMAGE_BASE = 'https://image.tmdb.org/t/p/'
# Titles, overviews and genres come in LANGUAGE; streaming offers and age
# ratings are those of REGION. Both are fixed per installation.
LANGUAGE = os.environ.get('MOVIESHEET_LANGUAGE', 'de-DE')
REGION = os.environ.get('MOVIESHEET_REGION', 'DE').upper()


def token():
    # A v4 "API Read Access Token" (Bearer), from the TMDB account settings.
    return os.environ.get('TMDB_TOKEN', '').strip()


def enabled():
    return bool(token())


def _get(path, **params):
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    req = urllib.request.Request(f'{API}{path}?{query}', headers={
        'Authorization': f'Bearer {token()}', 'Accept': 'application/json', 'User-Agent': 'moviesheet/0.1'})
    with urllib.request.urlopen(req, timeout=15) as res:
        return json.load(res)


PATH = {'film': 'movie', 'serie': 'tv'}
OFFER_KINDS = ('flatrate', 'free', 'ads', 'rent', 'buy')
# Series genres that pair two film genres (Action & Adventure, Sci-Fi &
# Fantasy, War & Politics) count as those, so genre preferences work across
# films and series.
TV_SPLIT = {10759: (28, 12), 10765: (878, 14), 10768: (10752,)}
GENRE_NAMES = {}  # kind -> {id: name}, fetched once


def genres(ids, kind):
    """Genre ids -> names in LANGUAGE."""
    out = []
    for gid in ids:
        pairs = [('film', f) for f in TV_SPLIT[gid]] if kind == 'serie' and gid in TV_SPLIT else [(kind, gid)]
        for k, i in pairs:
            if k not in GENRE_NAMES:
                GENRE_NAMES[k] = genre_list(k)
            name = GENRE_NAMES[k].get(i)
            if name and name not in out:
                out.append(name)
    return out


def _year(day):
    return int(day[:4]) if day else None


def _hit(r, kind):
    film = kind == 'film'
    return {'kind': kind, 'tmdb_id': r['id'], 'title': r.get('title' if film else 'name'),
            'original_title': r.get('original_title' if film else 'original_name'),
            'year': _year(r.get('release_date' if film else 'first_air_date')),
            'poster_path': r.get('poster_path'), 'overview': r.get('overview'),
            'tmdb_rating': r.get('vote_average'), 'popularity': r.get('popularity') or 0}


def search(query, year=None):
    """Films and series in one list, the more popular first."""
    films = _get('/search/movie', query=query, year=year, language=LANGUAGE, include_adult='false')
    series = _get('/search/tv', query=query, first_air_date_year=year, language=LANGUAGE, include_adult='false')
    hits = [_hit(r, 'film') for r in films.get('results', [])[:8]] + [_hit(r, 'serie') for r in series.get('results', [])[:8]]
    hits.sort(key=lambda h: -h['popularity'])
    return hits[:12]


def find(name, kind):
    """The best match for a title as another service names it: one with
    exactly that title among the first few, else the first."""
    path = '/search/movie' if kind == 'film' else '/search/tv'
    hits = [_hit(r, kind) for r in _get(path, query=name, language=LANGUAGE, include_adult='false').get('results', [])[:5]]
    want = name.casefold()
    return next((h for h in hits if want in ((h['title'] or '').casefold(), (h['original_title'] or '').casefold())),
                hits[0] if hits else None)


# Theatrical release first, then digital, physical, TV, limited, premiere.
RELEASE_ORDER = [3, 4, 5, 6, 2, 1]


def _age_rating(r, kind, region=None):
    """The age rating in the region (in Germany the FSK: "0", "6", "12",
    "16", "18"), '' if TMDB has none."""
    region = region or REGION
    if kind == 'film':
        dates = [d for x in (r.get('release_dates') or {}).get('results', []) if x['iso_3166_1'] == region
                 for d in x['release_dates'] if d.get('certification')]
        dates.sort(key=lambda d: RELEASE_ORDER.index(d['type']) if d.get('type') in RELEASE_ORDER else 99)
        return dates[0]['certification'] if dates else ''
    ratings = [x['rating'] for x in (r.get('content_ratings') or {}).get('results', [])
               if x['iso_3166_1'] == region and x.get('rating')]
    return ratings[0] if ratings else ''


def age_rating(tmdb_id, kind='film'):
    """Only the age rating of a title, as in details()."""
    sub = 'release_dates' if kind == 'film' else 'content_ratings'
    return _age_rating({sub: _get(f'/{PATH[kind]}/{int(tmdb_id)}/{sub}')}, kind)


def trailer(tmdb_id, kind='film'):
    """A YouTube trailer in LANGUAGE, else in English, else a teaser; None
    without one."""
    lang = LANGUAGE.split('-')[0]
    vids = _get(f'/{PATH[kind]}/{int(tmdb_id)}/videos', language=LANGUAGE,
                include_video_language=f'{lang},en').get('results', [])
    vids = [v for v in vids if v.get('site') == 'YouTube' and v.get('type') in ('Trailer', 'Teaser') and v.get('key')]
    vids.sort(key=lambda v: (v.get('iso_639_1') != lang, v['type'] != 'Trailer', not v.get('official')))
    return f'https://www.youtube.com/watch?v={vids[0]["key"]}' if vids else None


def ratings(kind):
    """The age ratings of REGION, lowest first ("0" to "18" in Germany);
    films and series can differ (US). Not rated ("NR") is no step."""
    certs = _get(f'/certification/{PATH[kind]}/list').get('certifications', {}).get(REGION, [])
    return [c['certification'] for c in sorted(certs, key=lambda c: c['order'])
            if c.get('certification') and c['certification'] != 'NR']


def details(tmdb_id, kind='film'):
    r = _get(f'/{PATH[kind]}/{int(tmdb_id)}', language=LANGUAGE,
             append_to_response='release_dates' if kind == 'film' else 'content_ratings')
    out = {**_hit(r, kind), 'genres': genres([g['id'] for g in r.get('genres', [])], kind), 'fsk': _age_rating(r, kind)}
    if kind == 'film':
        out['runtime'] = r.get('runtime')
    else:
        # Seasons aired so far: the season of the last episode that has aired.
        # number_of_seasons would count an announced season too.
        last = r.get('last_episode_to_air') or {}
        out['seasons'] = last.get('season_number') or None
        out['series_status'] = r.get('status')
        out['runtime'] = (r.get('episode_run_time') or [None])[0]
    out.pop('popularity')
    return out


def providers(tmdb_id, kind='film', region=None):
    """Offers per kind: flatrate (subscription), free, ads (free with ads),
    rent, buy; each a list of {id, name, logo}. TMDB has no prices."""
    r = _get(f'/{PATH[kind]}/{int(tmdb_id)}/watch/providers').get('results', {}).get(region or REGION, {})
    pick = lambda k: [{'id': p['provider_id'], 'name': p['provider_name'], 'logo': p.get('logo_path')}
                      for p in sorted(r.get(k, []), key=lambda p: p.get('display_priority', 99))]
    return {**{k: pick(k) for k in OFFER_KINDS}, 'link': r.get('link')}


def provider_catalog():
    """Every streaming service TMDB knows in the region, films and series
    together, in TMDB's order for that region (the big ones first). It does
    not say what a service is (subscription, free, shop): logic.group_providers
    reads that from the offers of the titles."""
    seen = {}
    for path in ('/watch/providers/movie', '/watch/providers/tv'):
        for p in _get(path, watch_region=REGION, language=LANGUAGE).get('results', []):
            prio = (p.get('display_priorities') or {}).get(REGION, p.get('display_priority', 999))
            if p['provider_id'] not in seen or prio < seen[p['provider_id']]['prio']:
                seen[p['provider_id']] = {'id': p['provider_id'], 'name': p['provider_name'],
                                          'logo': p.get('logo_path'), 'prio': prio}
    return [{k: v for k, v in p.items() if k != 'prio'} for p in sorted(seen.values(), key=lambda p: (p['prio'], p['name']))]


def genre_list(kind):
    """TMDB genre id -> name in LANGUAGE."""
    return {g['id']: g['name'] for g in _get(f'/genre/{PATH[kind]}/list', language=LANGUAGE).get('genres', [])}


def discover(kind, page=1, max_rating=None):
    """The best-known titles first (most votes on TMDB), 20 a page.
    max_rating leaves out what is rated higher in REGION, or not rated
    there. Returns (hits, total_pages)."""
    params = {'language': LANGUAGE, 'sort_by': 'vote_count.desc', 'include_adult': 'false', 'page': page}
    if max_rating is not None:
        params.update({'certification_country': REGION, 'certification.lte': max_rating})
    r = _get(f'/discover/{PATH[kind]}', **params)
    hits = [{**_hit(x, kind), 'genre_ids': x.get('genre_ids') or [], 'votes': x.get('vote_count') or 0}
            for x in r.get('results', [])]
    return hits, min(r.get('total_pages') or 1, 500)


def recommendations(tmdb_id):
    data = _get(f'/movie/{int(tmdb_id)}/recommendations', language=LANGUAGE)
    return [{'tmdb_id': r['id'], 'title': r.get('title'),
             'year': int(r['release_date'][:4]) if r.get('release_date') else None,
             'poster_path': r.get('poster_path'), 'tmdb_rating': r.get('vote_average')}
            for r in data.get('results', [])[:10]]
