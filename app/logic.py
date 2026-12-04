"""Pure functions on the film list: summaries, recommendations and the
grouping of streaming offers. No I/O here, so the tests need no database."""
import re
import unicodedata

def fold(text):
    """Lowercase without accents, for matching typed names and titles."""
    t = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode()
    return t.lower()


# ---------- people and groups ----------

def watched_together(movie, who):
    """Viewings at which everyone in who was there."""
    return [v for v in movie['viewings'] if set(who) <= set(v['present'])]


def wanted_by_all(movie, who):
    return bool(movie['wanted_by']) and set(who) <= set(movie['wanted_by'])


def seen_seasons(movie, who):
    """Seasons finished with everyone in who there (who empty: by anyone)."""
    views = watched_together(movie, who) if who else movie['viewings']
    return sorted({v['season'] for v in views if v.get('season')})


def new_seasons(movie, who):
    """(first, last) of the aired seasons after the last one they finished,
    or None: not a series, not started, or caught up."""
    seen = seen_seasons(movie, who)
    if movie.get('kind') != 'serie' or not seen or not movie.get('seasons') or movie['seasons'] <= seen[-1]:
        return None
    return seen[-1] + 1, movie['seasons']


def seen_by(movie):
    """Everyone who has seen it: at an evening, or rated it without one."""
    out = []
    for v in movie['viewings']:
        out += [n for n in v['present'] if n not in out]
    return out + [r['person'] for r in movie['ratings'] if r['person'] not in out]


def rewatchers(movie):
    """Who has seen it and wants to see it again (with whoever). For a
    series only who is through the aired seasons: the others want to go on."""
    seen = seen_by(movie)
    if movie.get('kind') == 'serie':
        seen = [n for n in seen if (seen_seasons(movie, [n]) or [0])[-1] >= (movie.get('seasons') or 0)
                or any(r['person'] == n for r in movie['ratings']) and not seen_seasons(movie, [n])]
    return [n for n in movie['wanted_by'] if n in seen]


def mean_rating(movie, who):
    """Mean rating of those in who who rated the film, or None."""
    vals = [r['stars'] for r in movie['ratings'] if r['person'] in who]
    return sum(vals) / len(vals) if vals else None


# ---------- summaries ----------

def summary(movie, who=()):
    """What the list shows per title; the season fields are for who."""
    last = movie['viewings'][0]['watched_on'] if movie['viewings'] else None
    vals = [r['stars'] for r in movie['ratings']]
    groups = []
    for v in movie['viewings']:
        if v['present'] not in groups:
            groups.append(v['present'])
    return {
        'id': movie['id'], 'kind': movie['kind'], 'seasons': movie['seasons'], 'series_status': movie['series_status'],
        'fsk': movie['fsk'],
        'seen_seasons': seen_seasons(movie, who), 'new_seasons': new_seasons(movie, who),
        'title': movie['title'], 'year': movie['year'], 'genres': movie['genres'],
        'poster_path': movie['poster_path'], 'tmdb_rating': movie['tmdb_rating'],
        'last_watched': last, 'viewings': len(movie['viewings']),
        'groups_watched': groups,
        'wanted_by': movie['wanted_by'], 'seen_by': seen_by(movie), 'rewatch': rewatchers(movie),
        'ratings': {r['person']: r['stars'] for r in movie['ratings']},
        'average': round(sum(vals) / len(vals), 1) if vals else None,
    }


# ---------- recommendations ----------

def genre_affinity(movies, who):
    """Per genre: how much better than their own average these people rated
    films of that genre they watched together, shrunk towards 0 for genres
    seen only once or twice."""
    rated = []
    for m in movies:
        if not watched_together(m, who):
            continue
        r = mean_rating(m, who)
        if r is not None:
            rated.append((m, r))
    if not rated:
        return {}, None
    mean = sum(r for _, r in rated) / len(rated)
    acc = {}
    for m, r in rated:
        for g in m['genres']:
            s, n = acc.get(g, (0.0, 0))
            acc[g] = (s + (r - mean), n + 1)
    return {g: s / (n + 2) for g, (s, n) in acc.items()}, mean


def within(rating, limit, ladder):
    """Whether a title rated rating passes limit on the region's ladder;
    one without a rating there does not."""
    return limit is None or (rating in ladder and limit in ladder and ladder.index(rating) <= ladder.index(limit))


def age_limit(people, who, ladder):
    """The strictest age limit among who and whose it is: (rating, names),
    (None, []) when nobody has one."""
    limits = [(p['max_rating'], p['name']) for p in people if p['name'] in who and p.get('max_rating') in ladder]
    if not limits:
        return None, []
    low = min(ladder.index(r) for r, _ in limits)
    return ladder[low], [n for r, n in limits if ladder.index(r) == low]


def recommend(movies, who, available=None, limit=12, allowed=None):
    """Rank titles for the people in who: what at least one of them wants
    (or a new season of a series they started), shared wishes first, then
    by genre affinity, TMDB rating and streaming availability. A title that
    belongs to others, wanted or seen only by people outside who, is not
    theirs to be recommended: a film only the father wants is no tip for
    the son. One of them has seen it: only if that one wants it again (to
    show it to the others, say). "No interest" from one of them costs
    half a point each. Every point of the score comes with a reason the
    page can show; reasons are data ({'type': ..., ...}), the page words them.

    available: {movie_id: {'watch': [...], 'shop': {...} or None}} from
    match_offers(): where the household can stream it, else rent or buy it.
    """
    affinity, mean = genre_affinity(movies, who)
    available = available or {}
    out, hidden = [], 0
    for m in movies:
        fresh = new_seasons(m, who)
        on_list = wanted_by_all(m, who) or bool(fresh)
        some = [n for n in m['wanted_by'] if n in who]
        # One of them has seen it (or started the series): only if that one
        # wants it again (or to go on).
        if not fresh and any(n in who and n not in m['wanted_by'] for n in seen_by(m)):
            continue
        again = [n for n in rewatchers(m) if n in who]
        claimed = m['wanted_by'] or m['viewings'] or m['ratings']
        if claimed and not (on_list or some):
            continue
        if allowed and not allowed(m):  # above the age limit
            hidden += 1
            continue
        reasons = []
        score = 0.0
        if fresh:
            score += 1.0
            reasons.append({'type': 'new_seasons', 'first': fresh[0], 'last': fresh[1]})
        elif on_list:
            score += 1.0
            reasons.append({'type': 'all_want' if len(who) > 1 else 'listed'})
        elif some:
            score += 0.5
            reasons.append({'type': 'wants', 'names': some})
        if again and not fresh:
            reasons.append({'type': 'again', 'names': again})
        base = m['tmdb_rating'] if m['tmdb_rating'] else 6.5
        score += (base - 6.5) / 2
        if m['tmdb_rating']:
            reasons.append({'type': 'tmdb', 'rating': round(m['tmdb_rating'], 1)})
        fit = [(g, affinity[g]) for g in m['genres'] if g in affinity]
        if fit:
            gain = sum(v for _, v in fit) / len(fit)
            score += gain
            best = max(fit, key=lambda x: x[1])
            if best[1] > 0.1:
                reasons.append({'type': 'genre_liked', 'genre': best[0]})
            elif min(v for _, v in fit) < -0.3:
                reasons.append({'type': 'genre_disliked', 'genre': min(fit, key=lambda x: x[1])[0]})
        # Shown as a chip of its own, so no reason text for it.
        nope = [n for n in m.get('no_interest') or [] if n in who]
        score -= 0.5 * len(nope)
        # Shown as logos next to the title, so no reason text for it.
        offers = available.get(m['id']) or {}
        if offers.get('watch'):
            score += 0.5
        out.append({'id': m['id'], 'kind': m['kind'], 'seasons': m['seasons'], 'fsk': m['fsk'], 'title': m['title'], 'year': m['year'], 'genres': m['genres'],
                    'poster_path': m['poster_path'], 'score': round(score, 3), 'reasons': reasons,
                    'on_watchlist': on_list, 'rewatch': again, 'no_interest': nope, 'providers': offers.get('watch') or [],
                    'shop': offers.get('shop')})
    out.sort(key=lambda x: (-x['score'], x['title'].lower(), x['id']))
    return {'who': list(who), 'average': round(mean, 2) if mean is not None else None,
            'affinity': {g: round(v, 2) for g, v in sorted(affinity.items(), key=lambda x: -x[1])},
            'items': out[:limit], 'age_hidden': hidden}


# ---------- duplicates ----------

def norm_title(title):
    """"Der Herr der Ringe: Die Gefährten" -> "derherrderringediegefahrten"."""
    return re.sub(r'[^a-z0-9]', '', fold(title))


def brief(movie):
    """A title as the add dialog shows it when it is already there."""
    return {'id': movie['id'], 'kind': movie['kind'], 'title': movie['title'], 'year': movie['year'],
            'poster_path': movie['poster_path'], 'wanted_by': movie['wanted_by'], 'seen_by': seen_by(movie),
            'last_watched': movie['viewings'][0]['watched_on'] if movie['viewings'] else None,
            'watched': bool(movie['viewings'])}


def same_title(movie, title, year=None, kind=None):
    """The same title typed by hand: equal letters, same kind, and the same
    year when both have one."""
    return (norm_title(movie['title']) == norm_title(title) and (kind is None or movie['kind'] == kind)
            and (not year or not movie['year'] or int(year) == movie['year']))


def library_matches(movies, query, limit=3):
    """Titles already in the library that the typed text names: the same
    title, or one that starts with it once four letters are typed."""
    q = norm_title(query)
    if len(q) < 3:
        return []
    hits = [m for m in movies if norm_title(m['title']) == q
            or (len(q) >= 4 and norm_title(m['title']).startswith(q))
            or (m.get('original_title') and norm_title(m['original_title']) == q)]
    hits.sort(key=lambda m: (norm_title(m['title']) != q, m['title'].lower()))
    return [brief(m) for m in hits[:limit]]


# ---------- streaming offers ----------

# TMDB lists every booking path as its own provider ("Paramount+ Amazon
# Channel", "Netflix Kids"); a family is the service behind them.
_SUFFIXES = (' amazon channel', ' amzon channel', ' apple tv channel', ' roku premium channel', ' standard with ads',
             ' basic with ads', ' with ads', ' kids')
BUCKETS = {'flatrate': 'abo', 'free': 'free', 'ads': 'free', 'rent': 'store', 'buy': 'store'}
CATEGORIES = ('abo', 'free', 'store')
_STORES = {'amazonvideo', 'youtube', 'rakutentv', 'videoload', 'freenetmeinvod', 'chili', 'microsoftstore'}
# Subscriptions even when none of the titles runs there (yet).
_SUBSCRIPTIONS = {'netflix', 'amazonprimevideo', 'disney+', 'appletv', 'paramount+', 'hbomax', 'wow', 'skygo',
                  'rtl+', 'joyn+', 'magentatv+', 'ard+', 'crunchyroll', 'youtubepremium'}
# Shops that also stream some titles for free with ads, under the same id.
_ALSO_FREE = {'rakutentv'}
# Add-on subscriptions booked inside Prime Video or Apple TV.
_CHANNEL = re.compile(r'\b(amazon|amzon|apple tv|roku premium)\b.*\bchannel\s*$')
_FREE = re.compile(r'mediathek|\bzdf|\barte\b|3sat|pluto|plex|tubi|freevee|kika|joyn|filmfriend|kanopy|\bard\b')


def provider_family(name):
    n = re.sub(r'\s*\bplus\b', '+', fold(name).strip())
    changed = True
    while changed:
        changed = False
        for suffix in _SUFFIXES:
            if n.endswith(suffix):
                n, changed = n[:-len(suffix)], True
    return re.sub(r'\s+', '', n)


def _guess_category(name):
    """For a service none of the titles has shown yet."""
    n = fold(name)
    if 'store' in n or provider_family(name) in _STORES:
        return 'store'
    if _FREE.search(n):
        return 'free'
    return 'other'


def group_providers(catalog, payloads):
    """One entry per service family for the settings: the shortest name of
    the family, every TMDB id behind it, how many of the titles it has, and
    its category: abo for the well-known subscriptions, channel for a
    family that exists only as Amazon or Apple TV channels, else what it
    offers most for those titles (abo, free, store), else a guess from the
    name, else "other". also: free when a subscription or shop has free
    offers too. counts: titles per category.

    catalog: TMDB's provider list for the region (may be empty).
    payloads: the cached offers of the titles, as tmdb.providers() returns.
    """
    fams = {}

    def entry(p):
        f = provider_family(p['name'])
        e = fams.setdefault(f, {'members': {}, 'counts': dict.fromkeys(CATEGORIES, 0), 'titles': 0, 'prio': 999})
        e['members'].setdefault(p['id'], p)
        return f, e

    for i, p in enumerate(catalog):
        e = entry(p)[1]
        e['prio'] = min(e['prio'], i)
    for payload in payloads:
        seen = set()
        for bucket, cat in BUCKETS.items():
            for p in payload.get(bucket) or []:
                f, e = entry(p)
                if (f, cat) not in seen:
                    e['counts'][cat] += 1
                    seen.add((f, cat))
                if f not in seen:
                    e['titles'] += 1
                    seen.add(f)
    out = []
    for f, e in fams.items():
        rep = min(e['members'].values(), key=lambda p: (len(p['name']), p['id']))
        best = max(CATEGORIES, key=lambda c: e['counts'][c])
        if f in _SUBSCRIPTIONS:
            category = 'abo'
        elif all(_CHANNEL.search(fold(p['name']).strip()) for p in e['members'].values()):
            category = 'channel'
        else:
            category = best if e['counts'][best] else _guess_category(rep['name'])
        free_too = category in ('abo', 'store') and (e['counts']['free'] or f in _ALSO_FREE)
        out.append({'id': rep['id'], 'ids': sorted(e['members']), 'name': rep['name'], 'logo': rep.get('logo'),
                    'family': f, 'titles': e['titles'], 'counts': e['counts'], 'category': category,
                    'also': ['free'] if free_too else []})
    out.sort(key=lambda x: (-x['titles'], fams[x['family']]['prio'], x['name'].lower()))
    return out


def _unique(providers):
    out, fams = [], set()
    for p in providers:
        f = provider_family(p['name'])
        if f not in fams:
            fams.add(f)
            out.append(p)
    return out


def match_offers(payload, prefs):
    """Where a title runs for this household.

    prefs: {'mine': families of the ticked subscriptions and free services,
    'stores': families of the ticked shops, 'free_all': every free offer
    counts, 'buy': shops count at all}.
    Returns {'watch': [...], 'shop': None or {'rent': [...], 'buy': [...]}};
    shop only when nothing of their own has it. No shop ticked means any.
    """
    payload = payload or {}
    watch = []
    for bucket in ('flatrate', 'free', 'ads'):
        for p in payload.get(bucket) or []:
            f = provider_family(p['name'])
            if f in prefs['mine'] or (bucket != 'flatrate' and prefs['free_all']):
                watch.append({**p, 'free': bucket != 'flatrate'})
    watch = _unique(watch)
    shop = None
    if not watch and prefs['buy']:
        pick = lambda k: _unique([p for p in payload.get(k) or []
                                  if not prefs['stores'] or provider_family(p['name']) in prefs['stores']])
        rent, buy = pick('rent'), pick('buy')
        if rent or buy:
            shop = {'rent': rent, 'buy': buy}
    return {'watch': watch, 'shop': shop}


def newly_available(old, new, prefs):
    """Services in new where the household can watch a title and could not
    in old, by name; none when old is unknown."""
    if old is None:
        return []
    before = {provider_family(p['name']) for p in match_offers(old, prefs)['watch']}
    out = {}
    for p in match_offers(new, prefs)['watch']:
        out.setdefault(provider_family(p['name']), p['name'])
    return [name for fam, name in out.items() if fam not in before]


def started_by(movie):
    """Who finished at least one season of a series and did not say no
    interest."""
    names = []
    for v in movie['viewings']:
        if v.get('season'):
            names += [n for n in v['present'] if n not in names]
    return [n for n in names if n not in (movie.get('no_interest') or [])]


def offer_groups(payload, prefs):
    """The offers of one title for its page, one entry per service and
    kind; mine marks what the household ticked."""
    payload = payload or {}
    own = lambda p, bucket: (provider_family(p['name']) in prefs['stores'] if bucket in ('rent', 'buy') else
                             provider_family(p['name']) in prefs['mine'] or (bucket != 'flatrate' and prefs['free_all']))
    group = lambda buckets: _unique([{**p, 'mine': own(p, b)} for b in buckets for p in payload.get(b) or []])
    return {'abo': group(['flatrate']), 'free': group(['free', 'ads']), 'rent': group(['rent']), 'buy': group(['buy'])}
