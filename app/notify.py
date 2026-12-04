"""Notices to a webhook: a title on a watchlist newly on the household's
services, or a new season of a series someone started. A JSON POST with
title and message, as Home Assistant and Gotify take it.

    python3 -m app.notify      sends a test message to MOVIESHEET_NOTIFY_URL
"""
import json
import os
import urllib.request

from . import i18n, tmdb

URL = os.environ.get('MOVIESHEET_NOTIFY_URL', '').strip()
# The page's address, for a link to the title; none without it.
PAGE = os.environ.get('MOVIESHEET_URL', '').strip().rstrip('/')
LANG = next((c for c in i18n.LANGUAGES if tmdb.LANGUAGE.lower().startswith(c)), 'en')
SUMMARY_FROM = 4  # titles available at once that make one message


def _payload(event, message, people=(), movie_id=None, poster=None):
    out = {'title': 'MovieSheet', 'message': message, 'event': event, 'people': list(people)}
    if PAGE:
        out['url'] = f'{PAGE}/#title/{movie_id}' if movie_id else f'{PAGE}/'
    if poster:
        out['image'] = f'{tmdb.IMAGE_BASE}w342{poster}'
    return out


def messages(rows, lang=LANG):
    """(payload, the rows it covers) per message: one per title, or one for
    all titles newly available at once when there are many."""
    say = lambda template, **p: i18n.text(lang, template, p)
    available = {}
    for r in rows:
        if r['event'] == 'available':
            available.setdefault(r['movie_id'], []).append(r)
    out = []
    if len(available) >= SUMMARY_FROM:
        titles = [group[0]['title'] for group in available.values()]
        people = sorted({n for group in available.values() for r in group for n in r['people']})
        text = say('{count} titles on your watchlists are now on your services: {titles}',
                   count=len(titles), titles=i18n.join(lang, titles))
        out.append((_payload('available', text, people), [r for group in available.values() for r in group]))
    else:
        for group in available.values():
            first = group[0]
            text = say('{title} is now on {services}, for {names}.', title=first['title'],
                       services=i18n.join(lang, [r['detail'] for r in group]), names=i18n.join(lang, first['people']))
            out.append((_payload('available', text, first['people'], first['movie_id'], first['poster_path']), group))
    for r in rows:
        if r['event'] == 'new_season':
            text = say('{title}: season {season} is out, for {names}.', title=r['title'], season=r['detail'],
                       names=i18n.join(lang, r['people']))
            out.append((_payload('new_season', text, r['people'], r['movie_id'], r['poster_path']), [r]))
    return out


def post(payload, url=None):
    req = urllib.request.Request(url or URL, data=json.dumps(payload, ensure_ascii=False).encode(),
                                 headers={'Content-Type': 'application/json', 'User-Agent': 'moviesheet'})
    with urllib.request.urlopen(req, timeout=15):
        pass


if __name__ == '__main__':
    if not URL:
        raise SystemExit('MOVIESHEET_NOTIFY_URL is not set')
    post(_payload('test', i18n.text(LANG, 'Test from MovieSheet: notifications arrive.')))
    print('sent')
