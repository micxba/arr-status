# arr-status

A read-only status page for a Usenet media stack: what was requested, where it is now, and why it's stuck.

    Seerr → Radarr / Sonarr → NZBGeek → SABnzbd → Downloads → Movies / TV (Bazarr) → Jellyfin
    Shelfmark → Audiobookshelf

It only reads from the apps. To fix something, follow the links into the app itself.

## Run it locally

    ARR_STATUS_DEMO=true uv run arr-status   # made-up data, contacts nothing
    cp .env.example .env                     # then add your URLs and API keys
    uv run arr-status                        # http://127.0.0.1:8787

Tests: `uv run pytest`. Lint: `uv run ruff check .`

## Run it in a container

    docker compose up -d --build

The container reads the same `.env`. If it shares a Docker network with the apps, you can set `RADARR_URL=http://radarr:7878` and so on, with `RADARR_PUBLIC_URL=http://192.168.1.10:7878` for the links your browser opens.

There is no login, and the page shows your titles and requesters' names. Keep it on your LAN or behind a proxy that has a login. API keys stay on the server and are never sent to the page.

## Deploy it

Every push to `main` runs the tests and publishes `ghcr.io/micxba/arr-status:main`. The homelab repo runs that image on lab at https://arr-status.sith.network.

The whole `.env` is stored as one Podman secret and mounted at `/app/.env`, where the app already looks. Nothing needs encoding. Real environment variables win over the file. To create or replace the secret from this folder:

    ssh -T lab.sith.network 'sudo -n podman secret create --replace arr-status-env -' < .env

Then restart `arr-status.service` on lab. The app never contacts GitHub. Only the host does, to pull the image, using its existing registry login.

## How titles are sorted

| Group | Means | Stuck? |
|---|---|---|
| Downloaded, but not moved | Radarr/Sonarr blocked the import | yes |
| Download not finishing | failed, or unfinished after `ARR_STATUS_STALL_HOURS` | yes |
| Nothing found to download | released, but no file and nothing in the queue | yes |
| Requested, but not in Radarr or Sonarr | Seerr's hand-off failed, or it was removed since | yes |
| On the way, Just requested, Waiting for approval, Not released yet | nothing to fix | no |
| Ready | available in the last 30 days | no |

NZBGeek's state is what Radarr and Sonarr report about it, so the page uses none of your NZBGeek API hits. One Radarr and one Sonarr are supported.

## Code

- `sources.py`: one small client per app
- `state.py`: joins and classifies everything, with no I/O
- `main.py`: background polling and the web server
- `demo.py`: fake apps, used by demo mode and the tests
- `static/`: the page, with no build step
