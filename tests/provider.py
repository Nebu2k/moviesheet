"""An OpenID Connect provider for the tests, on this machine: it lets
everyone in as whoever .claims says.

    python3 -m tests.provider 9000      runs one to try the page with
"""
import base64
import hashlib
import json
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote_plus, urlencode, urlparse


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


class Provider:
    client_id, client_secret = 'moviesheet', 'secret of the/tests+'

    def __init__(self, port=0):
        self.reset()
        handler = type('Handler', (Handler,), {'provider': self})
        self.server = ThreadingHTTPServer(('127.0.0.1', port), handler)
        self.issuer = f'http://127.0.0.1:{self.server.server_address[1]}'

    def reset(self):
        # user: what userinfo says; token: changes to the ID token's claims,
        # None leaves one out; meta: changes to the discovery document.
        self.user = {'sub': 'u-1', 'name': 'Alex Example', 'groups': ['family']}
        self.token, self.meta, self.codes, self.seen = {}, {}, {}, []

    def start(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class Handler(BaseHTTPRequestHandler):
    provider = None

    def log_message(self, *_args):
        pass

    def answer(self, status, body, headers=()):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        p, url = self.provider, urlparse(self.path)
        if url.path == '/.well-known/openid-configuration':
            return self.answer(200, {'issuer': p.issuer, 'authorization_endpoint': f'{p.issuer}/authorize',
                                     'token_endpoint': f'{p.issuer}/token', 'userinfo_endpoint': f'{p.issuer}/userinfo',
                                     'scopes_supported': ['openid', 'profile', 'groups'], **p.meta})
        if url.path == '/authorize':
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            code = secrets.token_urlsafe(8)
            p.codes[code] = q
            p.seen.append(q)
            return self.answer(302, {}, [('Location', f"{q['redirect_uri']}?{urlencode({'code': code, 'state': q['state'], 'iss': p.issuer})}")])
        if url.path == '/userinfo' and self.headers.get('Authorization') == 'Bearer access':
            return self.answer(200, p.user)
        return self.answer(404, {})

    def do_POST(self):
        p = self.provider
        if self.path != '/token':
            return self.answer(404, {})
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode()).items()}
        basic = self.headers.get('Authorization', '')
        client = ([unquote_plus(x) for x in base64.b64decode(basic[6:]).decode().split(':')] if basic.startswith('Basic ')
                  else [form.get('client_id'), form.get('client_secret')])
        q = p.codes.pop(form.get('code'), None)
        if (client != [p.client_id, p.client_secret] or not q or form.get('redirect_uri') != q['redirect_uri']
                or b64(hashlib.sha256(form.get('code_verifier', '').encode()).digest()) != q['code_challenge']):
            return self.answer(400, {'error': 'invalid_grant'})
        claims = {'iss': p.issuer, 'aud': [p.client_id], 'sub': 'u-1', 'nonce': q['nonce'],
                  'iat': int(time.time()), 'exp': int(time.time()) + 300, **p.token}
        payload = b64(json.dumps({k: v for k, v in claims.items() if v is not None}).encode())
        return self.answer(200, {'access_token': 'access', 'token_type': 'Bearer',
                                 'id_token': f"{b64(b'{}')}.{payload}.{b64(b'unchecked')}"})


if __name__ == '__main__':
    PROVIDER = Provider(int(sys.argv[1]) if len(sys.argv) > 1 else 9000)
    print(f'MOVIESHEET_OIDC_ISSUER={PROVIDER.issuer} MOVIESHEET_OIDC_CLIENT_ID={PROVIDER.client_id} '
          f"MOVIESHEET_OIDC_CLIENT_SECRET='{PROVIDER.client_secret}'", flush=True)
    PROVIDER.server.serve_forever()
