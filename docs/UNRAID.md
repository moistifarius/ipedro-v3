# Unraid deployment

## Prerequisites

- Unraid 6.12+ with the Community Applications and Compose Manager plugins
  installed (the Compose Manager plugin is the easiest way to drive
  docker-compose from the Unraid UI).
- A Telegram bot token (`/newbot` from `@BotFather`).
- An OpenAI API key (used for embeddings, image gen, audio).
- An Anthropic API key (optional but recommended — used for text
  completions via Claude). Omit it and the bot falls back to OpenAI for
  text too.

## Layout

Pick a folder on a cache share, e.g. `/mnt/user/appdata/ipedro/`. Put the
contents of this repo there (or clone it).

```
/mnt/user/appdata/ipedro/
├── docker/
│   ├── docker-compose.yml
│   └── Dockerfile
├── ipedro/...
├── requirements.txt
└── .env          <-- you create this from .env.example
```

`.env.example` lists every setting. Under Compose, `DATABASE_URL` is
overridden to point at the `postgres` service and is built from the
`POSTGRES_*` values, so what you put for it in `.env` only matters for runs
outside Docker.

Postgres data is stored in a **host bind-mount** at
`/mnt/user/appdata/ipedro/pgdata` (override with `PGDATA_HOST_PATH` in
`.env`). This is on purpose: the Unraid **Appdata Backup** plugin only backs
up host paths under `/mnt/user/appdata/`. A *named Docker volume* (the old
default) lives in `/var/lib/docker/volumes/` and the plugin can't see it —
it logs `'docker_ipedro_pgdata' does NOT exist!` and skips it, silently
leaving your database out of every backup.

## Compose

```bash
cd /mnt/user/appdata/ipedro
cp .env.example .env
$EDITOR .env                       # set tokens, etc.
cd docker
docker compose --env-file ../.env up -d --build
```

**Keep the `--env-file ../.env`.** The compose file's `env_file:` hands `.env`
to the containers, but the `${POSTGRES_PASSWORD}`, `${PGDATA_HOST_PATH}` ...
substitutions inside `docker-compose.yml` are resolved by Compose itself,
which only reads a `.env` sitting next to the compose file. Without the flag
they silently fall back to their defaults and whatever you set is ignored,
including where Postgres keeps its data. Use the flag on every `up`, `down`
and `build`, or run `ln -s ../.env .env` once inside `docker/` and plain
`docker compose` is right from then on.

> **Already running without the flag?** Then your database was created with
> the defaults (user and password `ipedro`, data under
> `/mnt/user/appdata/ipedro/pgdata`), whatever `.env` said. Adding the flag
> starts honouring `.env`: the bot would try a new `POSTGRES_PASSWORD`
> against a database that still has the old one. Either delete the
> `POSTGRES_*` / `PGDATA_HOST_PATH` lines from `.env`, or first make the
> database match them (`ALTER USER ipedro PASSWORD '...'`, move the data).

The Postgres database lives in a host bind-mount under appdata
(`/mnt/user/appdata/ipedro/pgdata`) so the data survives container/image
rebuilds **and** gets caught by the Appdata Backup plugin.

### Migrating from the old named volume

Earlier versions used a named volume (`ipedro_pgdata`, which Docker Compose
exposes as `docker_ipedro_pgdata`). If you're upgrading, move that data to
the host path **before** starting the stack with the new compose, or
Postgres will initialize an empty database at the new path:

```bash
cd /mnt/user/appdata/ipedro/docker
../scripts/migrate_pgdata_to_appdata.sh        # copies; old volume left intact
docker compose --env-file ../.env up -d
```

The script copies (never moves) read-only from the old volume, so you can
roll back. Once you've confirmed the bot's data is present, reclaim the old
volume with `docker volume rm docker_ipedro_pgdata`.

Then point the **Appdata Backup** plugin at `/mnt/user/appdata/ipedro/`
(it'll now include `pgdata/`).

## Logs

```bash
docker compose logs -f bot
docker compose logs -f postgres
```

In the Unraid UI you can also click the container's log button.

## Health checks

Both bot services carry a Docker health check:

- **`bot`** (Dale) is healthy while Telegram polling works: every completed
  poll touches `/tmp/ipedro-polling` in the container, and the check fails when
  that file is more than two minutes old or missing (Telegram unreachable, the
  token refused, the process stuck).
- **`bots`** (the supervisor for the `/newbot` bots) touches
  `/tmp/ipedro-supervisor` after every pass, every five seconds, and fails the
  same way. Until Dale has started once and created the bot registry it never
  makes a pass, so it shows unhealthy.

Docker runs the check every 30 seconds and ignores failures in the first 60. A
container is `starting` until its first pass, `unhealthy` after three failures
in a row, and `healthy` again after one pass. **Docker does not restart an
unhealthy container by itself**: `restart: unless-stopped` only acts when the
process exits. Restart it yourself (`docker compose restart bot`). To see the
state and the last few results:

```bash
docker compose ps                     # STATUS shows (healthy) / (unhealthy)
docker inspect --format '{{json .State.Health}}' $(docker compose ps -q bot)
```

`Status` is the state, `FailingStreak` the failures in a row, and `Log` the last
few checks with their exit code and output (a missing file shows up as a
`FileNotFoundError`).

## Updating

```bash
git pull
cd docker
docker compose --env-file ../.env build --pull
docker compose --env-file ../.env up -d
```

The schema is applied at startup; new schema versions are idempotent.

**Image names.** The compose file builds `ipedro-v4:<IPEDRO_REVISION>`
(`ipedro-v4:local` unless you set it) for both bot services. Older versions
built `ipedro-v2:latest`; Compose leaves that image on disk. Once the new
containers are up, `docker image rm ipedro-v2:latest` frees the space. Every
revision you build keeps its own tag too (`docker image ls ipedro-v4`).

**`IPEDRO_REVISION`** (optional, in `.env` or the shell) is that tag and the
image's `org.opencontainers.image.revision` label, e.g. the commit you built:
`IPEDRO_REVISION=$(git rev-parse --short HEAD) docker compose --env-file ../.env up -d --build`.
Read it back with
`docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' $(docker compose ps -q bot)`.
Nothing in the bot reads it.

## Dale's banter

Off in every group by default. The first start of this version also switches
it off, once, in every chat that had it on (the first V4 build turned it on
everywhere). To turn it on for one group, a group admin sends
`/chat_config banter on` there (or taps Banter in `/config`), or you use
`/config_for <chat_id>` from your DM. It needs memory on; chiming in and
follow-ups also need automod on and the `mention` or `ambient` policy. It makes
low-cost model calls on its own: see "Spend" in [`SECURITY.md`](SECURITY.md).
What it does is in [`COMMANDS.md`](COMMANDS.md).

## Importing pre-V4 history

A one-time, owner-run job that fills in missing search vectors for retained
group messages and writes Dale's notebook from them. Run it in Dale's
container, from `docker/`, with the time V4 first started as the cutoff (the
date below is only an example; keep the UTC offset):

```bash
docker compose exec bot python -m scripts.seed_dale_history --before 2026-12-15T17:00:00-08:00
docker compose exec bot python -m scripts.seed_dale_history --before 2026-12-15T17:00:00-08:00 --apply
```

The first is a preview: it prints how many groups and messages qualify and how
many have no search vector, and makes no AI calls. `--apply` costs one embedding
request per 100 messages without a vector and one low-cost chat call per 240
messages (a second when the reply isn't a notes list), logged per group in
`/cost`. It covers every group with memory on that isn't commands-only, banter
on or off; notes for a group with banter off stay unused until it is on. Stopped
part-way, the same command resumes from its checkpoints.

## Backup / restore

Every bot has its own database on this server: Dale's is `ipedro`, and each
bot added with `/newbot` has `ipedro_bot_<id>`. Dump the **whole server**, so
the other bots' memory is in the backup too:

```bash
# Backup
docker compose exec postgres pg_dumpall -U ipedro \
    | gzip > /mnt/user/backups/ipedro-$(date +%F).sql.gz

# Restore (into a fresh, empty server)
gunzip -c /mnt/user/backups/ipedro-YYYY-MM-DD.sql.gz \
    | docker compose exec -T postgres psql -U ipedro -d postgres
```

(`pg_dump -U ipedro ipedro` alone saves only Dale: after a restore from it
the supervisor would create the other bots' databases empty.) The registry in
Dale's database holds the other bots' Telegram tokens in plaintext, so keep
the backups where only you can read them. The Appdata Backup plugin copies
the whole `pgdata` folder, which includes every database.

## Reddit memes (`/redditmeme`)

Reddit blocks its anonymous `.json` API from server/datacenter IPs (HTTP
403), so `/redditmeme` uses Reddit's OAuth **application-only** (read-only)
access. You need a free Reddit "script" app:

1. Sign in to Reddit, go to <https://www.reddit.com/prefs/apps>.
2. Click **create another app…** at the bottom.
3. Name it anything (e.g. `ipedro`), choose type **script**.
4. Set **redirect uri** to `http://localhost:8080` (unused for read-only,
   but the form requires one).
5. Create it. The **client id** is the string just under the app name
   (near "personal use script"); the **secret** is the `secret` field.

Add both to `.env`:

```bash
REDDIT_CLIENT_ID=your_client_id
REDDIT_CLIENT_SECRET=your_client_secret
# Optional — a descriptive UA cuts throttling. Defaults to /u/moistifarius.
REDDIT_USER_AGENT=python:ipedro:1.0 (by /u/yourname)
```

Restart the stack, then run `/debug_redditmeme` (admin) in a chat: it
reports the mode (oauth vs anonymous), whether the token was obtained, and
the HTTP status of a real Reddit call — so you can tell at a glance if the
credentials are wired up. The bot caches the bearer token and reuses it
(re-minting only near expiry), and honors Reddit's rate limits.

### Extra meme sources (optional, recommended)

Topic hunts ("gimme a meme about X") search more than Reddit when keys are
present — both are free and take ~2 minutes each:

```bash
# Giphy: create an app at https://developers.giphy.com → API key.
GIPHY_API_KEY=your_key
# Imgur: register at https://api.imgur.com/oauth2/addclient
# (choose "anonymous usage without user authorization") → Client ID.
IMGUR_CLIENT_ID=your_client_id
```

Unset keys just skip those sources. KnowYourMeme is also consulted
(keyless, best-effort) to learn the meme-format names for a topic —
"distracted boyfriend" searches far better than a raw topic phrase.

## Troubleshooting

- **`extension "vector" does not exist`** — `pgvector/pgvector:pg16` ships
  the extension. If you swap the image for vanilla `postgres`, install
  pgvector or accept that semantic memory will be disabled (the bot logs
  a warning and continues).
- **Bot never replies in group** — by default the group response policy
  is `mention`. Mention the bot, reply to it, or set
  `/chat_config policy always` from the chat.
- **Duck never spawns** — duckhunt is off by default. Run
  `/chat_config duckhunt on` in the chat where you want it.
