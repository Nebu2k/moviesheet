"""The viewing history Netflix exports per profile (Account, the profile,
Viewing activity, "Download all"): one row of Title and Date per episode or
film. Turned into titles with the seasons seen and the last day of each."""
import csv
import io
import re
from datetime import date

SEASON = re.compile(r'(?:staffel|season|teil|part|volume|vol\.|temporada|saison|stagione|seizoen)\s*(\d+)', re.I)
LIMITED = re.compile(r'limited series|miniseries|mini-series|miniserie|limitierte serie', re.I)
MOST = 500


def _day_parser(raw):
    """The export writes dates the way the profile's country does:
    03.12.24, 12/3/24, 3/12/2024 or 2024-12-03."""
    raw = [r for r in raw if r]
    if any('/' in r for r in raw):
        firsts = [int(r.split('/')[0]) for r in raw if r.split('/')[0].isdigit()]
        order = 'dmy' if any(f > 12 for f in firsts) else 'mdy'
    elif any('.' in r for r in raw):
        order = 'dmy'
    else:
        order = 'ymd'

    def parse(text):
        parts = [p for p in re.split(r'[./-]', text.strip()) if p]
        if len(parts) != 3 or not all(p.isdigit() for p in parts):
            return None
        y, m, d = ({'dmy': (2, 1, 0), 'mdy': (2, 0, 1), 'ymd': (0, 1, 2)}[order])
        year = int(parts[y]) + (2000 if len(parts[y]) == 2 else 0)
        try:
            return date(year, int(parts[m]), int(parts[d])).isoformat()
        except ValueError:
            return None
    return parse


def _split(title):
    """(name, season or None, is_series or None when unsure)."""
    parts = [p.strip() for p in title.split(': ')]
    if len(parts) >= 2:
        second = parts[1]
        hit = SEASON.fullmatch(second)
        if hit:
            return parts[0], int(hit[1]), True
        if LIMITED.fullmatch(second):
            return parts[0], 1, True
        # "Stranger Things: Stranger Things 4: Chapter One"
        tail = re.fullmatch(re.escape(parts[0]) + r'\s*(\d+)', second)
        if tail:
            return parts[0], int(tail[1]), True
        if len(parts) >= 3:
            return parts[0], None, True
    return parts[0], None, None if len(parts) == 2 else False


def parse(text):
    """Titles newest first: {name, kind, last, count, seasons: {n: day}}.
    A two-part title ("Name: Episode") counts as a series when its name
    comes up more than once, otherwise as a film with the whole title."""
    rows = [r for r in csv.reader(io.StringIO(text.lstrip('﻿'))) if len(r) >= 2 and r[0].strip()]
    if rows and rows[0][0].strip().lower() in ('title', 'titel'):
        rows = rows[1:]
    day = _day_parser([r[1] for r in rows])
    split = [(r[0].strip(), _split(r[0].strip()), day(r[1])) for r in rows]
    names = {}
    for _title, (name, _season, series), _day in split:
        names[name] = names.get(name, 0) + 1
    out = {}
    for title, (name, season, series), seen in split:
        if series is None:
            series = names[name] > 1
        key = ('serie', name) if series else ('film', title)
        e = out.setdefault(key, {'name': key[1], 'kind': key[0], 'last': None, 'count': 0, 'seasons': {}})
        e['count'] += 1
        if seen and (e['last'] is None or seen > e['last']):
            e['last'] = seen
        if series:
            n = season or 1
            if seen and (e['seasons'].get(n) is None or seen > e['seasons'][n]):
                e['seasons'][n] = seen
            else:
                e['seasons'].setdefault(n, None)
    return sorted(out.values(), key=lambda e: e['last'] or '', reverse=True)[:MOST]
