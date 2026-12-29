"""Server messages for the page and the notifications. Written in English;
TEXTS holds the translations, picked per request from the Accept-Language
header the page sends (notifications: MOVIESHEET_LANGUAGE). Messages only
API callers see stay English.

A new language: add a dict under its code, and app/static/lang/<code>.js.
"""

TEXTS = {
    'de': {
        'Unknown person: {name}': 'Unbekannte Person: {name}',
        'Title not found': 'Titel nicht gefunden',
        'Title missing': 'Titel fehlt',
        'Invalid year': 'Jahr ungültig',
        'Date as YYYY-MM-DD': 'Datum im Format JJJJ-MM-TT',
        'The date is in the future': 'Das Datum liegt in der Zukunft',
        'TMDB is not set up (TMDB_TOKEN)': 'TMDB ist nicht eingerichtet (TMDB_TOKEN)',
        'Choose at least one person': 'Mindestens eine Person auswählen',
        'A film has no seasons': 'Ein Film hat keine Staffeln',
        'Season between 1 and {last}': 'Staffel zwischen 1 und {last} angeben',
        'Rating between 1 and 10': 'Bewertung zwischen 1 und 10',
        'Name missing': 'Name fehlt',
        'Name: at most 30 characters, no comma': 'Name: höchstens 30 Zeichen, ohne Komma',
        '{name} already exists': '{name} gibt es schon',
        'Unknown age rating: {rating}': 'Unbekannte Altersfreigabe: {rating}',
        'Person not found': 'Person nicht gefunden',
        'At least one person stays visible': 'Mindestens eine Person bleibt sichtbar',
        'No interest needs a title from TMDB': 'Kein Interesse geht nur bei Titeln aus TMDB',
        'Request too large': 'Anfrage zu groß',
        'Please sign in. The iPhone app needs its latest version for that.':
            'Bitte anmelden. Die iPhone-App braucht dafür ihre neueste Version.',
        'This sign-in is no longer valid. Please start again.': 'Diese Anmeldung gilt nicht mehr. Bitte noch einmal von vorn.',
        'The login service cannot be reached right now.': 'Der Anmeldedienst ist gerade nicht erreichbar.',
        'The login service gave an unexpected answer. The server log says more.':
            'Der Anmeldedienst hat unerwartet geantwortet. Mehr steht im Log des Servers.',
        'The login service did not let you in.': 'Der Anmeldedienst hat dich nicht hereingelassen.',
        'Your account may not use this MovieSheet.': 'Dein Konto darf dieses MovieSheet nicht benutzen.',
        'Signed in as {name}. Continue in the MovieSheet app?': 'Angemeldet als {name}. In der MovieSheet-App weitermachen?',
        'This link signs this browser in, once.': 'Dieser Link meldet diesen Browser an, einmal.',
        'Open the app': 'App öffnen',
        'Sign in': 'Anmelden',
        'Start again': 'Von vorn',
        'External service unreachable: {error}': 'Externer Dienst nicht erreichbar: {error}',
        '{title} is now on {services}, for {names}.': '„{title}“ läuft jetzt bei {services}, für {names}.',
        '{title}: season {season} is out, for {names}.': '„{title}“: Staffel {season} ist da, für {names}.',
        '{count} titles on your watchlists are now on your services: {titles}':
            '{count} Titel von euren Merklisten laufen jetzt bei euren Diensten: {titles}',
        'Test from MovieSheet: notifications arrive.': 'Test von MovieSheet: Benachrichtigungen kommen an.',
    },
}
LANGUAGES = ('en', *TEXTS)
AND = {'de': 'und'}


def language(accept):
    """'de-DE,de;q=0.9,en;q=0.8' -> 'de'; English if none fits."""
    for part in (accept or '').split(','):
        code = part.split(';')[0].strip().lower().split('-')[0]
        if code in LANGUAGES:
            return code
    return 'en'


def join(lang, items):
    """'A, B and C' in the language."""
    items = [str(i) for i in items]
    return f"{', '.join(items[:-1])} {AND.get(lang, 'and')} {items[-1]}" if len(items) > 1 else ''.join(items)


def text(lang, template, params=None):
    return TEXTS.get(lang, {}).get(template, template).format(**(params or {}))


class _Message:
    def __init__(self, template, **params):
        super().__init__(template.format(**params))
        self.template, self.params = template, params


class Problem(_Message, ValueError):
    """Bad input, with a message for the page."""


class Missing(_Message, LookupError):
    """Something that is not there, with a message for the page."""
