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
  you show all. A help, not parental control: there is no login.
- **Streaming offers** per title, with your services and shops ticked in the
  settings.
- **Notifications** to a webhook when a title on a watchlist arrives on your
  services, or a series someone started gets a new season.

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

## There is no login

Whoever reaches the page can change everything. Run MovieSheet in your home
network or VPN, or behind a reverse proxy that asks for a login. Never put it
on the internet as it is.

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
| `MOVIESHEET_URL` | | The page's address, for links in notifications |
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
`GET /api/state` carries `api_version` (1 since the notices), so the app can
tell an older server.

## TMDB and JustWatch

This application uses TMDB and the TMDB APIs but is not endorsed, certified,
or otherwise approved by TMDB. Film
data and posters come from [TMDB](https://www.themoviedb.org); the streaming
offers come from JustWatch through TMDB. Both are credited on the page.

## Development

```sh
python3 -m unittest discover -s tests -t .     # no network
```

- `app/server.py`: HTTP server and JSON API under `/api/`, serves the page
- `app/db.py`: SQLite schema and queries, migrations on start
- `app/logic.py`: suggestions, duplicates, grouping of streaming offers
- `app/tmdb.py`: the optional TMDB client
- `app/i18n.py`: server messages per language
- `app/static/`: the page; texts in `lang/`

Design notes in German: [`KONZEPT.md`](KONZEPT.md). Ideas: [`ROADMAP.md`](ROADMAP.md).

## License

[MIT](LICENSE)
