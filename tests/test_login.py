"""The optional login against a provider on this machine (tests/provider.py)."""
import contextlib
import http.cookiejar
import io
import json
import os
import re
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

os.environ['MOVIESHEET_QUIET'] = '1'
os.environ.pop('TMDB_TOKEN', None)

from app import auth, db, server  # noqa: E402
from tests.provider import Provider  # noqa: E402

VERIFIER = 'v' * 43


class Browser:
    """Keeps cookies and follows redirects."""
    def __init__(self, base):
        self.base, self.jar = base, http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def ask(self, method, path, body=None, headers=None):
        data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        req = urllib.request.Request(path if '://' in path else self.base + path, method=method, data=data, headers=headers or {})
        try:
            with self.opener.open(req) as res:
                status, raw, self.url = res.status, res.read().decode(), res.url
        except urllib.error.HTTPError as e:
            with e:
                status, raw, self.url = e.code, e.read().decode(), e.url
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw

    def sign_in(self):
        return self.ask('GET', '/auth/login')

    def cookies(self):
        return {c.name for c in self.jar}


class LoginCase(unittest.TestCase):
    group = ''

    @classmethod
    def setUpClass(cls):
        cls.idp = Provider().start()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.srv = server.make_server(os.path.join(cls.tmp.name, 'login.db'), '127.0.0.1', 0)
        cls.base = f'http://127.0.0.1:{cls.srv.server_address[1]}'
        server.LOGIN = auth.from_env({
            'MOVIESHEET_OIDC_ISSUER': cls.idp.issuer, 'MOVIESHEET_OIDC_CLIENT_ID': cls.idp.client_id,
            'MOVIESHEET_OIDC_CLIENT_SECRET': cls.idp.client_secret, 'MOVIESHEET_OIDC_GROUP': cls.group,
            'MOVIESHEET_URL': cls.base})
        db.seed_people(server.CON, ['Alex', 'Kim'])
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.idp.stop()
        server.CON.close()
        server.LOGIN = None
        cls.tmp.cleanup()

    def setUp(self):
        self.idp.reset()
        server.LOGIN._meta = None
        with server.CON:
            for table in ('session', 'login_code', 'account'):
                server.CON.execute(f'DELETE FROM {table}')
        self.log = io.StringIO()
        out = contextlib.redirect_stdout(self.log)
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)
        self.browser = Browser(self.base)

    def count(self, table):
        return server.CON.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]


class LoginTest(LoginCase):
    def test_nothing_of_the_api_without_a_session(self):
        for verb, pattern, _fn in server.ROUTES:
            path = pattern.replace(r'(\d+)', '1')
            status, out = self.browser.ask(verb, path, {} if verb in ('POST', 'PUT') else None)
            self.assertEqual(401, status, f'{verb} {path}')
            self.assertEqual({'error', 'login'}, set(out))
            self.assertEqual(f'{self.base}/auth/login', out['login'])
        for token in ('nonsense', ''):
            self.assertEqual(401, self.browser.ask('GET', '/api/state', headers={'Authorization': f'Bearer {token}'})[0])
        self.assertEqual(401, self.browser.ask('GET', '/api/state', headers={'Cookie': 'moviesheet=nonsense'})[0])

    def test_health_and_the_page_itself_stay_open(self):
        for path in ('/healthz', '/', '/app.js', '/style.css', '/lang/de.js', '/favicon.svg'):
            self.assertEqual(200, self.browser.ask('GET', path)[0], path)

    def test_round_trip(self):
        status, page = self.browser.sign_in()
        self.assertEqual((200, f'{self.base}/'), (status, self.browser.url))
        self.assertEqual({'moviesheet'}, self.browser.cookies(), 'the cookie of the login is gone')
        sent = self.idp.seen[0]
        self.assertEqual(('openid profile', 'S256', 'code'), (sent['scope'], sent['code_challenge_method'], sent['response_type']))
        status, state = self.browser.ask('GET', '/api/state')
        self.assertEqual(200, status)
        self.assertEqual(('Alex Example', None, True), tuple(state['login'][k] for k in ('account', 'person', 'ask')))
        self.assertEqual(401, Browser(self.base).ask('GET', '/api/state')[0], 'only this browser')

    def test_which_person_is_asked_once_and_grants_nothing(self):
        self.browser.sign_in()
        self.assertEqual(400, self.browser.ask('PUT', '/api/account', {'person': 'Nobody'})[0])
        _, state = self.browser.ask('PUT', '/api/account', {'person': 'Alex'})
        self.assertEqual(('Alex', False), (state['login']['person'], state['login']['ask']))
        other = Browser(self.base)
        other.sign_in()
        self.assertEqual(('Alex', False), tuple(other.ask('GET', '/api/state')[1]['login'][k] for k in ('person', 'ask')))
        self.assertEqual(1, self.count('account'), 'the same identity')
        status, m = other.ask('POST', '/api/movies', {'title': 'For Kim', 'wanted_by': ['Kim']})
        self.assertEqual((201, ['Kim']), (status, m['wanted_by']))
        _, state = other.ask('PUT', '/api/account', {'person': None})
        self.assertEqual((None, False), (state['login']['person'], state['login']['ask']))

    def test_an_id_token_that_does_not_fit_signs_nobody_in(self):
        bad = {'iss': 'https://elsewhere.example', 'aud': ['another'], 'azp': 'another', 'exp': 1000, 'nonce': 'other', 'sub': ''}
        cases = [{k: v} for k, v in bad.items()] + [{k: None} for k in ('iss', 'aud', 'exp', 'nonce', 'sub')]
        for change in [*cases, {'aud': ['moviesheet', 'another']}]:
            self.idp.token = change
            with self.subTest(change):
                self.assertEqual(502, self.browser.sign_in()[0])
                self.assertEqual(401, self.browser.ask('GET', '/api/state')[0])
        self.assertEqual((0, 0), (self.count('account'), self.count('session')))
        self.idp.token = {'aud': ['moviesheet', 'another'], 'azp': 'moviesheet'}
        self.assertEqual(200, self.browser.sign_in()[0])

    def test_userinfo_about_someone_else_is_not_used(self):
        self.idp.user['sub'] = 'u-2'
        self.assertEqual(502, self.browser.sign_in()[0])
        self.assertEqual(0, self.count('session'))

    def started(self):
        """The callback the provider sends to, and the cookie of that login."""
        no_redirect = urllib.request.build_opener(auth._NoRedirect)

        def location(url):
            with self.assertRaises(urllib.error.HTTPError) as e:
                no_redirect.open(url)
            with e.exception as answer:
                return answer.headers['Location'], answer.headers['Set-Cookie']
        to_provider, cookie = location(f'{self.base}/auth/login')
        return location(to_provider)[0], cookie.split(';')[0]

    def test_a_callback_belongs_to_the_browser_that_started(self):
        callback, cookie = self.started()
        self.assertEqual(400, self.browser.ask('GET', callback)[0], 'no cookie')
        forged = re.sub('state=[^&]+', 'state=forged', callback)
        self.assertEqual(400, self.browser.ask('GET', forged, headers={'Cookie': cookie})[0])
        self.assertEqual(400, self.browser.ask('GET', re.sub('iss=[^&]+', 'iss=https://elsewhere.example', callback),
                                               headers={'Cookie': cookie})[0])
        self.assertEqual(0, self.count('session'))
        self.assertEqual(200, self.browser.ask('GET', callback, headers={'Cookie': cookie})[0])
        self.assertEqual(1, self.count('session'))
        self.assertEqual(502, self.browser.ask('GET', callback, headers={'Cookie': cookie})[0], 'the provider takes a code once')
        self.assertEqual(1, self.count('session'))

    def test_the_provider_says_no_or_nothing(self):
        callback, cookie = self.started()
        denied = re.sub('code=[^&]+', 'error=access_denied', callback)
        self.assertEqual(403, self.browser.ask('GET', denied, headers={'Cookie': cookie})[0])
        server.LOGIN._meta = None
        self.idp.meta = {'token_endpoint': f'{self.idp.issuer}/nowhere'}
        self.assertEqual(502, self.browser.sign_in()[0])
        for meta in ({'issuer': 'https://elsewhere.example'}, {'token_endpoint': 'http://idp.example/token'}):
            server.LOGIN._meta, self.idp.meta = None, meta
            self.assertEqual(502, self.browser.sign_in()[0], meta)
        with mock.patch.object(server.LOGIN, 'issuer', 'http://127.0.0.1:1'):
            status, page = self.browser.ask('GET', '/auth/login', headers={'Accept-Language': 'de'})
        self.assertEqual(502, status)
        self.assertIn('nicht erreichbar', page)
        self.assertEqual(0, self.count('session'))

    def test_an_issuer_with_a_slash_at_the_end(self):
        self.idp.meta = {'issuer': self.idp.issuer + '/'}
        self.assertEqual(502, self.browser.sign_in()[0], 'the ID token has to name it exactly')
        self.idp.token = {'iss': self.idp.issuer + '/'}
        self.browser.sign_in()
        self.assertEqual(200, self.browser.ask('GET', '/api/state')[0])

    def test_a_wrong_length_does_not_hang(self):
        for length in ('-1', 'x', '99999999999'):
            with socket.create_connection(self.srv.server_address, timeout=5) as s:
                s.sendall(f'POST /auth/token HTTP/1.1\r\nHost: x\r\nContent-Length: {length}\r\n\r\n'.encode())
                s.shutdown(socket.SHUT_WR)
                self.assertIn(b' 400 ', s.recv(100), length)

    def test_client_secret_in_the_form_where_the_provider_wants_it(self):
        self.idp.meta = {'token_endpoint_auth_methods_supported': ['client_secret_post']}
        self.assertEqual(200, self.browser.sign_in()[0])

    def app_code(self, challenge=None):
        q = urllib.parse.urlencode({'challenge': challenge or auth.challenge(VERIFIER), 'device': 'iPhone'})
        status, page = self.browser.ask('GET', f'/auth/login?{q}')
        self.assertEqual(200, status)
        self.assertNotIn('moviesheet', self.browser.cookies(), 'the browser itself is not signed in')
        return re.search(r'href="com\.seb-it\.moviesheet:/auth\?code=([\w-]+)"', page)[1]

    def test_the_app_trades_its_code_for_a_token(self):
        app = Browser(self.base)
        code = self.app_code()
        status, out = app.ask('POST', '/auth/token', {'code': code, 'verifier': VERIFIER})
        self.assertEqual(200, status)
        bearer = {'Authorization': f"Bearer {out['token']}"}
        _, state = app.ask('GET', '/api/state', headers=bearer)
        self.assertEqual('Alex Example', state['login']['account'])
        self.assertEqual(('app', 'iPhone'), tuple(app.ask('GET', '/api/sessions', headers=bearer)[1]['items'][0][k] for k in ('kind', 'device')))
        self.assertEqual(201, app.ask('POST', '/api/movies', {'title': 'From the app'}, bearer)[0])
        self.assertEqual(400, app.ask('POST', '/auth/token', {'code': code, 'verifier': VERIFIER})[0], 'once')

    def test_an_app_code_is_worth_nothing_without_its_verifier(self):
        code = self.app_code()
        for body in ({'code': code, 'verifier': 'w' * 43}, {'code': code, 'verifier': VERIFIER}, {'code': code}, [], {}):
            self.assertEqual(400, self.browser.ask('POST', '/auth/token', body)[0], body)
        self.assertEqual(400, self.browser.ask('GET', '/auth/login?challenge=short')[0])
        code = self.app_code()
        self.assertEqual(400, self.browser.ask('POST', '/auth/link', f'code={code}'.encode())[0], 'nor as a link')
        self.assertEqual(0, self.count('session'))

    def test_one_time_link(self):
        link = auth.one_time_link(server.CON, server.LOGIN)
        code = link.split('code=')[1].encode()
        for _ in range(2):
            self.assertEqual(200, self.browser.ask('GET', link)[0], 'looking does not use it up')
        self.assertEqual(200, self.browser.ask('POST', '/auth/link', b'code=' + code)[0])
        _, state = self.browser.ask('GET', '/api/state')
        self.assertEqual((None, False), (state['login']['account'], state['login']['ask']))
        self.assertEqual(404, self.browser.ask('PUT', '/api/account', {'person': 'Alex'})[0])
        self.assertEqual(400, Browser(self.base).ask('POST', '/auth/link', b'code=' + code)[0])
        late = auth.one_time_link(server.CON, server.LOGIN).split('code=')[1].encode()
        with server.CON:
            server.CON.execute('UPDATE login_code SET expires_at = ?', (db.now_iso(minutes=-1),))
        self.assertEqual(400, Browser(self.base).ask('POST', '/auth/link', b'code=' + late)[0])

    def test_devices_are_listed_and_signed_out(self):
        phone = Browser(self.base)
        phone.sign_in()
        self.browser.sign_in()
        _, out = self.browser.ask('GET', '/api/sessions')
        self.assertEqual(2, len(out['items']))
        self.assertFalse(any('token' in k for s in out['items'] for k in s), 'no hashes')
        other = next(s['id'] for s in out['items'] if s['id'] != out['current'])
        self.browser.ask('DELETE', f'/api/sessions/{other}')
        self.assertEqual(401, phone.ask('GET', '/api/state')[0])
        self.browser.ask('DELETE', f"/api/sessions/{out['current']}")
        self.assertEqual(401, self.browser.ask('GET', '/api/state')[0])

    def test_an_old_device_list_does_not_sign_out_a_newer_device(self):
        self.browser.sign_in()
        old = self.browser.ask('GET', '/api/sessions')[1]['current']
        self.browser.ask('DELETE', f'/api/sessions/{old}')
        self.browser.sign_in()
        self.assertGreater(self.browser.ask('GET', '/api/sessions')[1]['current'], old)

    def test_signing_in_again_replaces_the_session(self):
        self.browser.sign_in()
        self.browser.sign_in()
        self.assertEqual(1, self.count('session'))

    def test_a_session_ends_after_its_days_without_use(self):
        self.browser.sign_in()
        used = lambda **ago: server.CON.execute('UPDATE session SET used_at = ?', (db.now_iso(**ago),))
        used(days=-db.SESSION_DAYS + 1)
        self.assertEqual(200, self.browser.ask('GET', '/api/state')[0])
        self.assertGreater(server.CON.execute('SELECT used_at FROM session').fetchone()[0], db.now_iso(minutes=-1), 'renewed')
        used(days=-db.SESSION_DAYS - 1)
        self.assertEqual(401, self.browser.ask('GET', '/api/state')[0])
        server.prune_logins()
        self.assertEqual(0, self.count('session'))

    def test_a_session_of_another_provider_does_not_count(self):
        self.browser.sign_in()
        with mock.patch.object(server.LOGIN, 'issuer', 'https://new.example'):
            self.assertEqual(401, self.browser.ask('GET', '/api/state')[0])

    def test_writes_from_another_site_are_refused(self):
        self.browser.sign_in()
        write = lambda **headers: self.browser.ask('POST', '/api/people', {'name': f'P{len(headers)}{list(headers.values())}'[:20]},
                                                   {k.replace('_', '-'): v for k, v in headers.items()})[0]
        self.assertEqual(403, write(Sec_Fetch_Site='same-site'))
        self.assertEqual(403, write(Sec_Fetch_Site='cross-site'))
        self.assertEqual(403, write(Origin='https://other.example.org'))
        self.assertEqual(200, write(Sec_Fetch_Site='same-origin'))
        self.assertEqual(200, write(Origin=self.base))

    def test_no_code_in_the_log(self):
        lines = []
        with mock.patch.dict(os.environ, {'MOVIESHEET_QUIET': '0'}), \
                mock.patch.object(server.Handler, 'log_message', lambda _s, fmt, *a: lines.append(fmt % a)):
            self.browser.sign_in()
            self.browser.ask('GET', '/auth/link?code=abc')
            self.browser.ask('GET', '/api/movies?kind=film')
        self.assertIn('"GET /auth/link HTTP/1.1" 200 -', lines)
        self.assertIn('"GET /api/movies?kind=film HTTP/1.1" 200 -', lines)
        self.assertFalse([x for x in lines if 'code=' in x or 'state=' in x], lines)


class GroupTest(LoginCase):
    group = 'family'

    def test_only_the_group_gets_in(self):
        self.assertEqual(200, self.browser.sign_in()[0])
        self.assertEqual('openid profile groups', self.idp.seen[0]['scope'])
        for groups in (['others'], [], 'fam', None):
            self.idp.user['groups'] = groups
            stranger = Browser(self.base)
            self.assertEqual(403, stranger.sign_in()[0], groups)
            self.assertEqual(401, stranger.ask('GET', '/api/state')[0])

    def test_a_provider_without_the_scope_is_not_asked_for_it(self):
        self.idp.meta = {'scopes_supported': ['openid']}
        self.assertEqual(200, self.browser.sign_in()[0])
        self.assertEqual('openid profile', self.idp.seen[0]['scope'])


class ConfigTest(unittest.TestCase):
    ENV = {'MOVIESHEET_OIDC_ISSUER': 'https://auth.example.org', 'MOVIESHEET_OIDC_CLIENT_ID': 'moviesheet',
           'MOVIESHEET_OIDC_CLIENT_SECRET': 'x', 'MOVIESHEET_URL': 'https://films.example.org/'}

    def test_no_login_unless_configured(self):
        self.assertIsNone(auth.from_env({}))
        self.assertIsNone(auth.from_env({'MOVIESHEET_URL': 'https://films.example.org', 'MOVIESHEET_OIDC_ISSUER': ' '}))

    def test_half_a_configuration_does_not_start(self):
        for key in self.ENV:
            with self.subTest(key), self.assertRaises(SystemExit) as e:
                auth.from_env({**self.ENV, key: ''})
            self.assertIn(key, str(e.exception))
        for change in ({'MOVIESHEET_OIDC_ISSUER': 'http://auth.example.org'}, {'MOVIESHEET_URL': 'films.example.org'},
                       {'MOVIESHEET_URL': 'https://example.org/films'}):
            with self.subTest(change), self.assertRaises(SystemExit):
                auth.from_env({**self.ENV, **change})

    def test_cookies_over_https(self):
        p = auth.from_env(self.ENV)
        self.assertEqual('https://films.example.org/auth/callback', p.redirect_uri)
        cookie = p.set_cookie(p.cookie, 'x', 60)
        self.assertTrue(cookie.startswith('__Host-moviesheet=x; Path=/;'))
        for flag in ('HttpOnly', 'Secure', 'SameSite=Lax'):
            self.assertIn(flag, cookie)

    def test_without_a_login_everything_is_as_open_as_ever(self):
        with tempfile.TemporaryDirectory() as tmp:
            srv = server.make_server(os.path.join(tmp, 'open.db'), '127.0.0.1', 0)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                b = Browser(f'http://127.0.0.1:{srv.server_address[1]}')
                status, state = b.ask('GET', '/api/state')
                self.assertEqual((200, None), (status, state['login']))
                self.assertEqual(200, b.ask('POST', '/api/people', {'name': 'Alex'}, {'Sec-Fetch-Site': 'same-site'})[0])
                for path in ('/auth/login', '/auth/callback', '/auth/link', '/api/sessions'):
                    self.assertEqual(404, b.ask('GET', path)[0], path)
                self.assertEqual(404, b.ask('PUT', '/api/account', {'person': 'Alex'})[0])
            finally:
                srv.shutdown()
                srv.server_close()
                server.CON.close()


if __name__ == '__main__':
    unittest.main()
