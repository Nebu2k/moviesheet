# <img src="app/static/favicon.svg" alt="" width="40" align="top"> MovieSheet

A shelf for the films and series of a household: what you watched, when and
with whom, how everyone liked it, what is on whose watchlist, and what to
watch next together. Small on purpose: the Python standard library, SQLite and
a page without a framework. The page speaks German and English. Formerly
called Filmregal; part of the Seb-IT Sheet apps. An iPhone app for your own
MovieSheet server is in testing. The server costs nothing; if you like it,
you can support it through [GitHub Sponsors](https://github.com/sponsors/Nebu2k).

- **Watched**: evenings with whoever was there (any combination), a date if
  you know it, finished seasons for series.
- **Ratings** per person, five stars in halves.
- **Watchlists** per person; several names show what all of them want to see.
  A new season of a series you started puts it back on the list.
- **Suggestions** for whoever is picked, each with its reasons: shared wishes,
  your taste in genres, the TMDB rating, and whether it is on your services.
- **Catch up**: well-known titles one after another, to log what you have
  seen in a few taps. Or import a profile's Netflix viewing history.
- **Review** of all time and of each year: favorites, who watched with whom,
  where opinions differ. In December it opens with the year so far.
- **Age limits** per person: catching up shows a kid only titles up to their
  age rating, and suggestions for a group keep to its strictest limit unless
  you show all. A help, not parental control: anyone can pick anyone.
- **Streaming offers** per title, with your services and shops ticked in the
  settings.
- **Notifications** to a webhook when a title on a watchlist arrives on your
  services, or a series someone started gets a new season.
- **Login**, if you want one, through your own OpenID Connect provider.

## Run it

Python 3.10 or newer, no packages:

```sh
python3 -m app.server          # http://127.0.0.1:8080
```

The first start asks who is watching. `python3 -m app.seed` fills an empty
database with three people and some demo titles instead.

### Docker Compose

`compose.yaml` runs the official Python image with the code from `./app`:

```sh
mkdir -p data
echo 'TMDB_TOKEN=your-token' > .env
docker compose up -d           # http://localhost:8080
```

`git pull && docker compose restart` updates it.

### Kubernetes

The repository root is a kustomize base: namespace `moviesheet`, a 1 GiB
volume, the official Python image with the code as a ConfigMap, and a
service on port 80. Add an Ingress in your overlay:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: moviesheet
resources:
  - https://github.com/Nebu2k/moviesheet?ref=v1.2.0
  - ingress.yaml
patches:
  # Only outside Germany, see below.
  - target: { kind: Deployment, name: moviesheet }
    patch: |
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: MOVIESHEET_REGION, value: US }
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: MOVIESHEET_LANGUAGE, value: en-US }
```

Every change to the app is released as a new tag as soon as its tests pass,
so pin the newest one; Renovate can keep the ref current.

The TMDB token goes into a Secret `moviesheet-tmdb`:

```sh
kubectl -n moviesheet create secret generic moviesheet-tmdb --from-literal=token=your-token
```

The volume uses the cluster's default storage class and holds the only copy
of the database: back it up.

## Login

Out of the box there is none: whoever reaches the page can change everything.
Run MovieSheet like that in your home network or VPN only, never on the
internet.

With an OpenID Connect provider (Authelia, authentik, Keycloak, Pocket ID and
others) the page and the API ask everyone to sign in. Register MovieSheet
there as a confidential client:

- redirect URI `https://films.example.org/auth/callback`, your address in front
- authorization code flow with PKCE (`S256`)
- scopes `openid` and `profile`, and `groups` if you want to ask for a group

Then set all of these; with only some of them the server does not start:

| Variable | |
|---|---|
| `MOVIESHEET_URL` | The page's address, with HTTPS |
| `MOVIESHEET_OIDC_ISSUER` | The provider's issuer, such as `https://auth.example.org`. It has to be HTTPS. |
| `MOVIESHEET_OIDC_CLIENT_ID`, `MOVIESHEET_OIDC_CLIENT_SECRET` | The client as registered |
| `MOVIESHEET_OIDC_GROUP` | Optional: only accounts with this entry in their `groups` claim get in |

**Who gets in is the provider's decision.** Use one that knows only your
household, or name a group: with a provider where anyone can open an account,
anyone could sign in.

- **No roles**: everyone signed in can log and rate for everyone, as an evening
  belongs to several people. After the first login the page asks which person
  you are, to start with you selected.
- **Sessions** last 90 days after their last use, whatever happens at the
  provider. An account you lock there stays signed in here until you sign its
  devices out in the settings (⚙), where all of them are listed.
- **The iPhone app** signs in through the same client and gets a token of its
  own. It needs a version with sign-in; an older one shows that it has to be
  updated.
- **When the provider is down**, whoever can run commands on the server gets a
  link that signs one browser in, good for ten minutes:

  ```sh
  docker compose exec moviesheet python -m app.auth
  kubectl -n moviesheet exec deploy/moviesheet -- python -m app.auth
  ```

- **Without a session** only `/healthz`, the files of the page (no data in
  them) and the login itself answer.

On Kubernetes, put the secret into a Secret and the variables into your
overlay:

```yaml
patches:
  - target: { kind: Deployment, name: moviesheet }
    patch: |
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: MOVIESHEET_URL, value: "https://films.example.org" }
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: MOVIESHEET_OIDC_ISSUER, value: "https://auth.example.org" }
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: MOVIESHEET_OIDC_CLIENT_ID, value: moviesheet }
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value:
          name: MOVIESHEET_OIDC_CLIENT_SECRET
          valueFrom: { secretKeyRef: { name: moviesheet-oidc, key: client-secret } }
```

## Away from home

The page and the iPhone app reach the server the same way: through a VPN
into your home network, with nothing opened to the internet. Two common ways:

- **WireGuard on your router**, if it has a VPN server built in (many do).
  Make one connection per phone, scan it into the WireGuard app, and switch
  it on when you are out. The server keeps the address it has at home.
- **Tailscale** on the computer that runs MovieSheet and on the phones. The
  server is then reachable at that computer's Tailscale address, with the
  same port, for example `http://100.101.102.103:8080`.

Type into the app the address that opens the page in the phone's browser.
The app speaks plain HTTP only to addresses in your network: IP addresses,
names without a dot (`http://homeserver:8080`) and names ending in `.local`.
Any other name needs HTTPS, as through a reverse proxy with a certificate.

## Settings

| Variable | Default | |
|---|---|---|
| `TMDB_TOKEN` | | TMDB "API Read Access Token" from [your TMDB account](https://www.themoviedb.org/settings/api), free for non-commercial use. Without it you add titles by hand, without posters, search, streaming offers or catch up. |
| `MOVIESHEET_REGION` | `DE` | Country for streaming offers and age ratings (ISO 3166-1: `US`, `GB`, `AT`, …) |
| `MOVIESHEET_LANGUAGE` | `de-DE` | Language of titles, overviews and genres from TMDB (`en-US`, …). Stored with each title, so a change applies to titles added afterwards. |
| `MOVIESHEET_NOTIFY_URL` | | Webhook for notifications: a JSON POST with `title`, `message`, `event` and `people`, plus `url` and `image` (the poster) when known. [Home Assistant](#notifications-in-home-assistant) and Gotify take it as it is. `python3 -m app.notify` sends a test. |
| `MOVIESHEET_URL` | | The page's address, for links in notifications and for the [login](#login) |
| `MOVIESHEET_OIDC_…` | | An optional [login](#login) |
| `MOVIESHEET_DB` | `data/moviesheet.db` | Database file |
| `MOVIESHEET_HOST`, `MOVIESHEET_PORT` | `127.0.0.1`, `8080` | Address to listen on |

The age ratings to pick from come from TMDB for the region. The price link
to JustWatch exists for `DE`, `AT`, `CH`, `US` and `GB`; elsewhere the title
page links to its offers at TMDB.

The page language follows the browser and can be switched in the settings
(⚙), per device. Another language: copy `app/static/lang/en.js` to
`<code>.js` and translate it, add it to `app/static/index.html`,
`kustomization.yaml` and `deploy/kubernetes/deployment.yaml`, and put the
server messages into `app/i18n.py`.

## Notifications in Home Assistant

An automation with a webhook trigger passes the messages on to the companion
app on your phones. A tap opens the title, and the poster comes along when
there is one. Paste this in the automation editor (⋮, Edit in YAML):

```yaml
alias: MovieSheet
triggers:
  - trigger: webhook
    webhook_id: moviesheet-a-long-random-id
    allowed_methods: [POST]
    local_only: true
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: "{{ trigger.json.title }}"
      message: "{{ trigger.json.message }}"
      data: >-
        {%- set d = {} -%}
        {%- if 'url' in trigger.json -%}{%- set d = dict(d, url=trigger.json.url, clickAction=trigger.json.url) -%}{%- endif -%}
        {%- if 'image' in trigger.json -%}{%- set d = dict(d, image=trigger.json.image) -%}{%- endif -%}
        {{ d }}
mode: queued
```

Add one `notify` action per phone. `people` in each message names who it is
for: to send a phone only its owner's titles, put its action in an `if` with
the template condition `{{ 'Anna' in trigger.json.people }}`.

Then set `MOVIESHEET_NOTIFY_URL` to
`http://<home-assistant>:8123/api/webhook/moviesheet-a-long-random-id`, with
Home Assistant's address in your network: `local_only` turns away calls from
outside it. Whoever knows the id can send messages, so make it long and
random. `MOVIESHEET_URL` gives the messages their link. A test message:

```sh
docker compose exec moviesheet python -m app.notify
kubectl -n moviesheet exec deploy/moviesheet -- python -m app.notify
```

## Notifications in the iPhone app

The iPhone app needs no webhook: it asks `GET /api/notices?since=<ISO time>`
now and then and shows what is new for the person the phone belongs to. The
server keeps notices 30 days, with or without `MOVIESHEET_NOTIFY_URL`.
`GET /api/state` carries `api` (1 since the notices, 2 since the login), so
the app can tell an older server.

## TMDB and JustWatch

This application uses TMDB and the TMDB APIs but is not endorsed, certified,
or otherwise approved by TMDB. Film
data and posters come from [TMDB](https://www.themoviedb.org); the streaming
offers come from JustWatch through TMDB. Both are credited on the page.

## Development

```sh
python3 -m unittest discover -s tests -t .     # no network
python3 -m tests.provider 9000                 # a provider to try the login with
```

- `app/server.py`: HTTP server and JSON API under `/api/`, serves the page
- `app/auth.py`: the optional login, an OpenID Connect client
- `app/db.py`: SQLite schema and queries, migrations on start
- `app/logic.py`: suggestions, duplicates, grouping of streaming offers
- `app/tmdb.py`: the optional TMDB client
- `app/i18n.py`: server messages per language
- `app/static/`: the page; texts in `lang/`

Design notes in German: [`KONZEPT.md`](KONZEPT.md). Ideas: [`ROADMAP.md`](ROADMAP.md).

## License

[MIT](LICENSE)
