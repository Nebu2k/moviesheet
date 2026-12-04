"""Demo data for trying the prototype: python3 -m app.seed [db path]

Fills an empty database with three people, a dozen well-known films,
viewings and ratings. Everything here is invented sample data.
"""
import sys
from pathlib import Path

from . import db

ALL = ['Alex', 'Kim', 'Robin']
WITH_ROBIN = ['Alex', 'Robin']
WITH_KIM = ['Alex', 'Kim']

DEMO = [
    # title, year, genres, tmdb rating, viewings [(who was there, day, note)], ratings {person: stars}, wanted by
    ('Zurück in die Zukunft', 1985, ['Abenteuer', 'Komödie', 'Science-Fiction'], 8.3,
     [(ALL, '2026-01-17', 'Silvester-Nachholabend')], {'Alex': 9, 'Kim': 8, 'Robin': 10}, []),
    ('Ratatouille', 2007, ['Animation', 'Komödie', 'Familie'], 7.8,
     [(WITH_ROBIN, '2026-02-07', None)], {'Alex': 8, 'Robin': 9}, []),
    ('Interstellar', 2014, ['Abenteuer', 'Drama', 'Science-Fiction'], 8.4,
     [(WITH_KIM, '2026-03-14', 'zu spät angefangen')], {'Alex': 10, 'Kim': 6}, []),
    ('Paddington 2', 2017, ['Komödie', 'Familie', 'Abenteuer'], 7.6,
     [(ALL, '2026-04-04', 'Ostern')], {'Alex': 8, 'Kim': 9, 'Robin': 8}, []),
    ('Die Unglaublichen', 2004, ['Animation', 'Action', 'Familie'], 7.7,
     [(WITH_ROBIN, '2026-05-23', None), (ALL, '2026-09-12', 'Robin wollte ihn nochmal')],
     {'Alex': 8, 'Robin': 10, 'Kim': 7}, []),
    ('Der Teufel trägt Prada', 2006, ['Komödie', 'Drama'], 7.4,
     [(WITH_KIM, '2026-06-20', None)], {'Alex': 6, 'Kim': 9}, []),
    ('Der Herr der Ringe: Die Gefährten', 2001, ['Abenteuer', 'Fantasy', 'Action'], 8.4,
     [(WITH_ROBIN, '2026-08-08', 'extended, in zwei Hälften')], {'Alex': 9, 'Robin': 8}, []),
    ('Knives Out', 2019, ['Krimi', 'Komödie', 'Mystery'], 7.8,
     [(WITH_KIM, '2026-10-31', None)], {'Alex': 8, 'Kim': 8}, []),
    ('Wonka', 2023, ['Komödie', 'Familie', 'Fantasy'], 7.1,
     [(['Kim', 'Robin'], '2026-11-07', 'Alex war unterwegs')], {'Kim': 8, 'Robin': 9}, []),
    ('Oben', 2009, ['Animation', 'Komödie', 'Familie', 'Abenteuer'], 7.9, [], {}, ['Alex', 'Kim', 'Robin']),
    ('Dune', 2021, ['Science-Fiction', 'Abenteuer'], 7.8, [], {}, ['Robin']),
    ('Mamma Mia!', 2008, ['Komödie', 'Musik', 'Liebesfilm'], 6.6, [], {}, ['Alex', 'Kim']),
    ('Der gestiefelte Kater: Der letzte Wunsch', 2022, ['Animation', 'Abenteuer', 'Komödie', 'Familie'], 8.2,
     [], {}, ['Alex', 'Robin']),
    ('Die Truman Show', 1998, ['Komödie', 'Drama'], 8.1, [], {}, ['Alex']),
]

SERIES = [
    # title, year, genres, tmdb rating, seasons aired, status, viewings [(who, day, season)], ratings, wanted by
    ('Severance', 2022, ['Drama', 'Mystery', 'Science Fiction'], 8.4, 2, 'Returning Series',
     [(WITH_KIM, '2026-02-20', 1)], {'Alex': 9, 'Kim': 8}, []),
    ('Dark', 2017, ['Krimi', 'Drama', 'Science Fiction', 'Mystery'], 8.4, 3, 'Ended', [], {}, ['Alex', 'Robin']),
]


def seed(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = db.connect(path)
    if con.execute('SELECT 1 FROM movie LIMIT 1').fetchone():
        print('The database has titles already, nothing changed.')
        return
    db.seed_people(con, ALL)
    for title, year, genres, rating, viewings, ratings, watch in DEMO:
        mid = db.add_movie(con, title, year, {'title': title, 'year': year, 'genres': genres, 'tmdb_rating': rating})
        for name in watch:
            db.set_want(con, mid, name, True)
        for present, day, note in viewings:
            db.add_viewing(con, mid, present, day, note)
        for person, stars in ratings.items():
            db.set_rating(con, mid, person, stars)
    for title, year, genres, rating, seasons, status, viewings, ratings, watch in SERIES:
        mid = db.add_movie(con, title, year, {'title': title, 'year': year, 'genres': genres, 'tmdb_rating': rating,
                                              'seasons': seasons, 'series_status': status}, 'serie')
        for name in watch:
            db.set_want(con, mid, name, True)
        for present, day, season in viewings:
            db.add_viewing(con, mid, present, day, season=season)
        for person, stars in ratings.items():
            db.set_rating(con, mid, person, stars)
    print(f'{len(DEMO)} demo films and {len(SERIES)} series added to {path}')


if __name__ == '__main__':
    seed(sys.argv[1] if len(sys.argv) > 1 else 'data/moviesheet.db')
