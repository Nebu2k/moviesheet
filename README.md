# Filmregal

A shelf for the films and series of a household: what you watched, when and
with whom, how everyone liked it, what is on whose watchlist, and what to
watch next together. Small on purpose: the Python standard library, SQLite and
a page without a framework. The page speaks German and English.

- **Watched**: evenings with whoever was there (any combination), a date if
  you know it, finished seasons for series.
- **Ratings** per person, five stars in halves.
- **Watchlists** per person; several names show what all of them want to see.
  A new season of a series you started puts it back on the list.
- **Suggestions** for whoever is picked, each with its reasons: shared wishes,
  your taste in genres, the TMDB rating, and whether it is on your services.
- **Catch up**: well-known titles one after another, to log what you have
  seen in a few taps.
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

The repository root is a kustomize base: namespace `filmregal`, a 1 GiB
volume, the official Python image with the code as a ConfigMap, and a
service on port 80. Add an Ingress in your overlay:

```yaml
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: filmregal
resources:
  - https://github.com/Nebu2k/filmregal?ref=v1.0.0
  - ingress.yaml
patches:
  # Only outside Germany, see below.
  - target: { kind: Deployment, name: filmregal }
    patch: |
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: FILMREGAL_REGION, value: US }
      - op: add
        path: /spec/template/spec/containers/0/env/-
        value: { name: FILMREGAL_LANGUAGE, value: en-US }
```

The TMDB token goes into a Secret `filmregal-tmdb`:

```sh
kubectl -n filmregal create secret generic filmregal-tmdb --from-literal=token=your-token
```

The volume uses the cluster's default storage class and holds the only copy
of the database: back it up.

## There is no login

Whoever reaches the page can change everything. Run Filmregal in your home
network or VPN, or behind a reverse proxy that asks for a login. Never put it
on the internet as it is.

## Settings

| Variable | Default | |
|---|---|---|
| `TMDB_TOKEN` | | TMDB "API Read Access Token" from [your TMDB account](https://www.themoviedb.org/settings/api), free for non-commercial use. Without it you add titles by hand, without posters, search, streaming offers or catch up. |
| `FILMREGAL_REGION` | `DE` | Country for streaming offers and age ratings (ISO 3166-1: `US`, `GB`, `AT`, …) |
| `FILMREGAL_LANGUAGE` | `de-DE` | Language of titles, overviews and genres from TMDB (`en-US`, …). Stored with each title, so a change applies to titles added afterwards. |
| `FILMREGAL_NOTIFY_URL` | | Webhook for notifications: a JSON POST with `title`, `message`, `event` and `people`, plus `url` and `image` (the poster) when known. Home Assistant (a webhook trigger) and Gotify take it as it is. `python3 -m app.notify` sends a test. |
| `FILMREGAL_URL` | | The page's address, for links in notifications |
| `FILMREGAL_DB` | `data/filmregal.db` | Database file |
| `FILMREGAL_HOST`, `FILMREGAL_PORT` | `127.0.0.1`, `8080` | Address to listen on |

The age ratings to pick from come from TMDB for the region. The price link
to JustWatch exists for `DE`, `AT`, `CH`, `US` and `GB`; elsewhere the title
page links to its offers at TMDB.

The page language follows the browser and can be switched in the settings
(⚙), per device. Another language: copy `app/static/lang/en.js` to
`<code>.js` and translate it, add it to `app/static/index.html`,
`kustomization.yaml` and `deploy/kubernetes/deployment.yaml`, and put the
server messages into `app/i18n.py`.

## TMDB and JustWatch

This product uses the TMDB API but is not endorsed or certified by TMDB. Film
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
