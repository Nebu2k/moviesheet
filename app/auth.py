"""Optional login through an OpenID Connect provider (Authelia, authentik,
Keycloak and others). Without MOVIESHEET_OIDC_ISSUER there is none.

    python3 -m app.auth      prints a link that signs in once, for when the
                             provider is away

The server is the only client: a browser gets a session cookie, the iPhone
app a token of its own.
"""
import base64
import hashlib
import hmac
import http.client
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from . import db

CODE_MINUTES = 10  # to finish a login, or to use a one-time link
LEEWAY = 60  # seconds the provider's clock may differ
META_TTL = 3600
MAX_ANSWER = 1024 * 1024


class LoginError(Exception):
    """A login that did not work, with a message (i18n) for whoever tried."""
    def __init__(self, template, detail='', status=400):
        super().__init__(detail or template)
        self.template, self.status = template, status


STALE = 'This sign-in is no longer valid. Please start again.'
AWAY = 'The login service cannot be reached right now.'
ODD = 'The login service gave an unexpected answer. The server log says more.'
DENIED = 'The login service did not let you in.'
NOT_ALLOWED = 'Your account may not use this MovieSheet.'


def new_token():
    return secrets.token_urlsafe(32)


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def unb64(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def challenge(verifier):
    """PKCE, S256 (RFC 7636)."""
    return b64(hashlib.sha256(verifier.encode()).digest())


def same(a, b):
    return hmac.compare_digest(str(a).encode(), str(b).encode())


def tls(url):
    """https, or this very machine. The ID token's signature is not checked,
    see Provider.identity, so nothing else will do."""
    u = urllib.parse.urlsplit(url if isinstance(url, str) else '')
    return bool(u.hostname) and (u.scheme == 'https' or u.scheme == 'http' and u.hostname in ('127.0.0.1', '::1', 'localhost'))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def _json(url, form=None, headers=None):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode() if form else None,
                                 headers={'Accept': 'application/json', 'User-Agent': 'moviesheet', **(headers or {})})
    try:
        with _open(req, timeout=10) as res:
            out = json.loads(res.read(MAX_ANSWER))
    except http.client.HTTPException as e:
        raise OSError(repr(e)) from e
    if not isinstance(out, dict):
        raise ValueError('not a JSON object')
    return out


class Provider:
    def __init__(self, issuer, client_id, client_secret, url, group=''):
        self.issuer, self.client_id, self.client_secret = issuer.rstrip('/'), client_id, client_secret
        self.url, self.group = url.rstrip('/'), group
        parts = urllib.parse.urlsplit(self.url)
        self.origin = f'{parts.scheme}://{parts.netloc}'
        self.secure = parts.scheme == 'https'
        # __Host-: no other host of the domain can set it.
        prefix = '__Host-' if self.secure else ''
        self.cookie, self.login_cookie = f'{prefix}moviesheet', f'{prefix}moviesheet-login'
        self.redirect_uri = f'{self.url}/auth/callback'
        self._meta, self._meta_at = None, 0

    def set_cookie(self, name, value, max_age):
        return f'{name}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax' + ('; Secure' if self.secure else '')

    def meta(self):
        """The provider's endpoints, from its discovery document."""
        if self._meta and time.monotonic() - self._meta_at < META_TTL:
            return self._meta
        try:
            meta = _json(f'{self.issuer}/.well-known/openid-configuration')
        except OSError as e:
            raise LoginError(AWAY, f'discovery: {e}', 502) from e
        except ValueError as e:
            raise LoginError(ODD, f'discovery: {e}', 502) from e
        if str(meta.get('issuer')).rstrip('/') != self.issuer:
            raise LoginError(ODD, f"discovery names the issuer {meta.get('issuer')}", 502)
        for key in ('authorization_endpoint', 'token_endpoint'):
            if not tls(meta.get(key)):
                raise LoginError(ODD, f'discovery: {key} missing or without https', 502)
        self._meta, self._meta_at = meta, time.monotonic()
        return meta

    def authorize_url(self, state, nonce, verifier):
        meta = self.meta()
        scope = 'openid profile'
        if self.group and 'groups' in (meta.get('scopes_supported') or []):
            scope += ' groups'
        query = urllib.parse.urlencode({
            'response_type': 'code', 'client_id': self.client_id, 'redirect_uri': self.redirect_uri, 'scope': scope,
            'state': state, 'nonce': nonce, 'code_challenge': challenge(verifier), 'code_challenge_method': 'S256'})
        endpoint = meta['authorization_endpoint']
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"

    def identity(self, code, verifier, nonce):
        """(issuer, subject, name) of whoever came back with the code."""
        meta = self.meta()
        form = {'grant_type': 'authorization_code', 'code': code, 'redirect_uri': self.redirect_uri, 'code_verifier': verifier}
        headers = {}
        if 'client_secret_basic' in (meta.get('token_endpoint_auth_methods_supported') or ['client_secret_basic']):
            pair = ':'.join(urllib.parse.quote_plus(x) for x in (self.client_id, self.client_secret))
            headers['Authorization'] = 'Basic ' + base64.b64encode(pair.encode()).decode()
        else:
            form.update(client_id=self.client_id, client_secret=self.client_secret)
        tokens = self._ask('token endpoint', meta['token_endpoint'], form, headers)
        claims = self._claims(tokens.get('id_token'), meta['issuer'], nonce)
        if (not claims.get('name') or self.group and 'groups' not in claims) and tls(meta.get('userinfo_endpoint')):
            info = self._ask('userinfo', meta['userinfo_endpoint'], None, {'Authorization': f"Bearer {tokens.get('access_token')}"})
            if info.get('sub') != claims['sub']:
                raise LoginError(ODD, 'userinfo is about someone else', 502)
            claims = {**info, **claims}
        if self.group:
            groups = claims.get('groups') or []
            if self.group not in (groups if isinstance(groups, list) else [groups]):
                raise LoginError(NOT_ALLOWED, 'an account without the group in MOVIESHEET_OIDC_GROUP', 403)
        name = claims.get('name') or claims.get('preferred_username') or claims['sub']
        return self.issuer, claims['sub'], str(name)[:100]

    def _ask(self, what, url, form, headers):
        try:
            return _json(url, form, headers)
        except urllib.error.HTTPError as e:
            raise LoginError(ODD, f'{what}: {e.code} {e.read(500).decode(errors="replace")}', 502) from e
        except OSError as e:
            raise LoginError(AWAY, f'{what}: {e}', 502) from e
        except ValueError as e:
            raise LoginError(ODD, f'{what}: {e}', 502) from e

    def _claims(self, token, issuer, nonce):
        """The ID token's claims, checked as OpenID Connect Core, 3.1.3.7
        asks. It comes straight from the token endpoint, so the TLS
        certificate stands in for its signature (item 6)."""
        try:
            claims = json.loads(unb64(token.split('.')[1]))
            aud = claims['aud'] if isinstance(claims['aud'], list) else [claims['aud']]
            problem = ('iss' if claims['iss'] != issuer else
                       'aud' if self.client_id not in aud else
                       'azp' if claims.get('azp', None if len(aud) > 1 else self.client_id) != self.client_id else
                       'exp' if claims['exp'] + LEEWAY <= time.time() else
                       'nonce' if not same(claims.get('nonce'), nonce) else
                       'sub' if not (isinstance(claims['sub'], str) and claims['sub']) else None)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
            raise LoginError(ODD, f'ID token: {e.__class__.__name__} {e}', 502) from e
        if problem:
            raise LoginError(ODD, f'ID token: {problem} does not fit', 502)
        return claims


def from_env(env=os.environ):
    """The provider, or None without a login. Half a configuration stops
    the start: an open shelf would look like a protected one."""
    get = lambda key: env.get(key, '').strip()
    values = {k: get(f'MOVIESHEET_OIDC_{k}') for k in ('ISSUER', 'CLIENT_ID', 'CLIENT_SECRET', 'GROUP')}
    if not any(values.values()):
        return None
    missing = [f'MOVIESHEET_OIDC_{k}' for k in ('ISSUER', 'CLIENT_ID', 'CLIENT_SECRET') if not values[k]]
    if not get('MOVIESHEET_URL'):
        missing.append('MOVIESHEET_URL')
    if missing:
        raise SystemExit(f"The login needs {', '.join(missing)}")
    if not tls(values['ISSUER']):
        raise SystemExit('MOVIESHEET_OIDC_ISSUER has to be an https address')
    url = urllib.parse.urlsplit(get('MOVIESHEET_URL'))
    if url.scheme not in ('http', 'https') or not url.hostname or url.path.strip('/'):
        raise SystemExit('MOVIESHEET_URL has to be the address of the page, such as https://films.example.org')
    return Provider(values['ISSUER'], values['CLIENT_ID'], values['CLIENT_SECRET'], get('MOVIESHEET_URL'), values['GROUP'])


def one_time_link(con, provider):
    code = new_token()
    db.add_code(con, digest(code), 'link', CODE_MINUTES)
    return f'{provider.url}/auth/link?code={code}'


if __name__ == '__main__':
    PROVIDER = from_env()
    if PROVIDER is None:
        raise SystemExit('There is no login: MOVIESHEET_OIDC_ISSUER is not set')
    print(f'Good for one sign-in within {CODE_MINUTES} minutes:')
    print(one_time_link(db.connect(os.environ.get('MOVIESHEET_DB', 'data/moviesheet.db')), PROVIDER))
