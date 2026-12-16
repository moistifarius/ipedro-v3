# iPedro V4

A configurable, memory-aware Telegram bot.

iPedro talks via Claude
(Anthropic) for text completions and the OpenAI SDK for everything else
(embeddings, images, audio), keeps durable per-chat conversation memory in
Postgres (with pgvector for semantic recall), preserves every previous
command, and ships in a Docker container that runs comfortably on Unraid.

## Talking to Dale

Reply to a message or photo and ask “Dale, what do you think?” Dale gets the
speaker, the original post, and relevant group history. In groups with
banter and memory on he builds a separate notebook of experiences, changing
opinions, predictions, interests and relationships. Notes point to their
source turn. A “bad bot” reply deletes the line and, with banter on, marks it
unwelcome, and a short telling-off (“shut up dale”) marks it unwelcome too.
Reactions (where Telegram supplies them), replies and repeated lines shape
future choices.

Banter is off in every group until an admin turns it on with /config or
/chat_config banter on (upgrading from the first V4 build, which had it on,
switches every group off once). Off, none of it runs: no notebook, no feedback,
no interjections or follow-ups, and replies get no notes (stored notes are
kept, unused). Interjections also require memory, automod, mention or ambient
policy, and a chat that isn't silenced. With ambient policy a zero probability
disables them. Banter only decides what he does with a group message nobody
asked him about, after his canned bits (copypastas, GIFs, kys, thanks and
credit lines, cat facts, reactions) have had their turn, and those fire
exactly as they do with banter off. With banter on it stands in for the
reply the ambient chance would bring (the chance is still rolled, so the credit
line lands as before); with banter off, an ambient chat keeps that plain
chance. A follow-up is eligible only during 09:00–22:00 bot time, after a
lull in a recently active group. There is a maximum of one follow-up per
group per rolling day. /memory_wipe clears the notebook and feedback with
the underlying turns. Turning off memory pauses recall and learning and
leaves previous history in place.

### Searching group history

Try “Dale, what's the earliest thing you remember?” or “What was my first
message?” Dale checks saved messages in date order for these questions, with
no model call. He can only verify what the bot saved in this group with memory
on (not history brought in by `scripts/migrate_legacy.py`, which has no
Telegram message ids). The earliest saved message may be later than the
group's start.

With the Claude tool loop enabled, ask “Who first mentioned the walnut desk?”,
“What did Sam say about it in June?” or “Have you changed your mind about
walnut?” Dale can compare dated replies and read the conversation around a
match. Give him an @handle if two people have the same first name. Each
search stays within the current group, requires memory on, and excludes
the question itself. The search tool cannot relay results to another chat.
Only a question that asks for proof (“who first said…”) gets “I can't verify
that” when nothing turns up; anything else gets his own answer. More in
[`docs/COMMANDS.md`](docs/COMMANDS.md#asking-dale-about-the-groups-past).

### Importing a pre-V4 group archive

With memory on, new messages get their search vectors in the background as
they arrive, and with banter on the notebook follows them too. For a one-time
import of older history, run
`python -m scripts.seed_dale_history --before <ISO-timestamp-with-timezone>`
in the primary bot environment (the Docker command is in
[`docs/UNRAID.md`](docs/UNRAID.md)). Use the original upgrade time as the cutoff.
The preview prints aggregate counts and makes no AI calls. Use `--apply` only
when the group history may be processed by the configured embedding and
low-cost chat providers. Their normal usage charges apply: one embedding
request per 100 messages without a search vector and one low-cost chat call per
240 messages (a second if the reply isn't a notes list), logged per chat in
`/cost`.

The importer fills missing search vectors and extracts selected, source-linked
memories. It skips DMs, commands-only chats, memory-disabled groups, rejected
turns and synthetic entries without Telegram message IDs. Legacy bot output
needs a matching AI reply record to become one of Dale's opinions. Old plans
cannot schedule follow-ups. It also runs for groups with banter off; their notes
stay unused until banter is on. The import has no Telegram sender. It checkpoints
per group independently of live conversation, so a rerun with the same cutoff
can resume without repeating completed batches.

## Highlights

- **Hybrid AI stack**: Claude Sonnet 5 for text completions (chat,
  `/a`, summaries, the duck personality, etc.); OpenAI for embeddings,
  image generation, and audio (Whisper). The text provider is
  runtime-switchable via `/ai_provider` so you can flip back to OpenAI
  GPT without a redeploy.
- **Sees pictures and watches videos**: photos, stickers and GIFs are
  described by a vision model; a video (or GIF, or round video note) is
  watched, meaning a few frames sampled across it plus, where the chat has
  voice transcription on, a transcript of what was said, described together
  and remembered like anything typed. Needs `ffmpeg` (the Docker image has
  it); without it, or past the size/length/rate limits, it falls back to the
  thumbnail.
- **Postgres + pgvector** memory: raw messages, rolling summaries, durable
  facts, embeddings — assembled on demand and token-budgeted.
- **Per-chat config**: response policy, persona, ambient probability,
  duckhunt toggle, voice transcription toggle, memory toggle, comic /
  fortune / share-photo / confessions opt-ins, Dale's **banter** (off by
  default), and **ether** — opt in to cross-chat
  transmissions, where a recent message from another opted-in chat may
  show up in yours: either as pager-style garbled text (the ambient
  loop) or, via `/ether`, as a far-away **HF radio voice** (TTS or a real
  voice note, run through a long-haul DX ffmpeg effect — narrow SSB band,
  wandering pitch, deep fading, overdrive, AGC hiss, heterodyne whistle).
- **Duckhunt** with flat per-duck points (rarity tiers temporarily disabled — every duck behaves identically; column preserved for future revival),
  streaks, miss tracking, leaderboards, per-user cooldowns, AI-gated
  `bef` (the duck personality decides whether to be your friend), and a
  retry-challenge mechanic. State is restart-safe.
- **Mad Libs** (`/madlibs`, or "let's play mad libs"): he asks the chat for
  words one at a time, then reads out the story.
- **Admin gating** by numeric Telegram user id (the owner, `315660812`,
  plus any `ADMIN_USER_IDS`) and **private DM
  only** — sensitive commands cannot be invoked from groups.
- **Graceful degradation**: missing `pgvector`, transient OpenAI/Anthropic
  errors, failed transcription, or unreachable Telegram do not crash the
  bot. A missing `ANTHROPIC_API_KEY` auto-falls back to OpenAI text.

## Quick start (local)

```bash
cp .env.example .env       # fill in TELEGRAM_BOT_TOKEN, OPENAI_API_KEY,
                           # ANTHROPIC_API_KEY (optional), DATABASE_URL
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m ipedro
```

A running Postgres with the `vector` extension is required for full memory.
Without it, the bot still works — semantic retrieval is disabled and a
warning is logged.

`ffmpeg` must be on `PATH` for the `/ether` radio-voice effect (the Docker
image installs it; for local runs use your package manager, e.g.
`apt install ffmpeg` or `brew install ffmpeg`). Without it, `/ether <text>`
degrades to a garbled text broadcast and voice-note transmission is
skipped.

## Docker / Unraid

See [`docs/UNRAID.md`](docs/UNRAID.md). TL;DR:

```bash
cp .env.example .env
# fill in TELEGRAM_BOT_TOKEN, OPENAI_API_KEY, etc.
cd docker && docker compose --env-file ../.env up -d --build   # keep the flag
```

## Commands

Full reference in [`docs/COMMANDS.md`](docs/COMMANDS.md). `/commands` lists the full command reference (so does `/help`, except Dale in a group, who answers it with a short card); bot admins get an extra admin section appended in
a second message, in a DM.

### Public

| Command | Purpose |
|---|---|
| `/start`, `/help`, `/get_chat_id` | Greeting, help, current chat id |
| `/chat_config [field value]`, `/config` | Show / change this chat's settings (group admins / DM only); `/config` is an inline-keyboard wizard |
| `/a`, `/askai`, `/ask <q>` | One-shot AI answer (no memory write) |
| `/aigen`, `/generate <prompt>` | Generate an image |
| `/aitranslate` | Translate a replied-to voice note (Whisper) |
| `/catfact` | Dubious cat fact |
| `/beneficiality` | Score whether the bot would butt in |
| `/whatdid @user` | Confidently summarize what someone's been up to |
| `/tldr [duration]` | Summarize the recent chat (default 24h) |
| `/haiku` | Haiku about the recent chat |
| `/this_or_that A \| B` | Bot picks, dramatically |
| `/echo @user [topic]` | Mimic that user's style |
| `/roast @user`, `/compliment @user` | What it says on the tin |
| `/lyric <line>` | Bot misheard it |
| `/meme top \| bottom` | Generate a meme image |
| `/reverse [mute]` | Play a video, GIF or round video backwards (reply to it, or send it with `/reverse`; or say "reverse this") |
| `/ether <text>` (or on/replying to a voice note) | Transmit a message into another ether-enabled chat as a far-away **HF radio voice** — text is TTS'd, a real voice note is used as-is, then both get a long-haul DX ffmpeg treatment (narrow SSB band, wandering pitch, fading, crush/overdrive, AGC hiss, heterodyne whistle) |
| `/duckhunt`, `/quackflag` | Spawn / check current duck |
| `/duckstats`, `/duckfriends`, `/duckname <id> <name>`, `/global_leaderboard` | Duckhunt stats and management |
| `/quote`, `/quotes`, `/unquote <id>` | Save / list / delete quotes |
| `/catchphrases @user`, `/lexicon @user` | Their repeated phrases / top words |
| `/heatmap` | Chat activity by hour-of-day |
| `/whoslurking` | Users silent >7 days |
| `/karma` | Chat karma leaderboard (👍/👎 reactions grant/dock) |
| `/remind <duration> <text>` | Schedule a future reminder (e.g. `1h30m`) |
| `/birthday MM-DD`, `/anniversary <name> MM-DD-YYYY`, `/dates` | Track / list chat dates |
| `/poll Q \| A \| B \| …` | Create a poll. Reply to a message, or send a screenshot or `.txt` with `/poll` (or say "make a poll from this"), and the bot drafts one from it. Say the kind (`quiz`, `public`, "pick all that apply", "closes in 10 minutes"), or leave out what it's about and he asks |
| `/madlibs [theme]` | Play Mad Libs: he asks for words one at a time (reply to his question; anyone can answer), then reads out the story with your words in bold. `/madlibs stop` ends it; or say "let's play mad libs" |
| `/confess send <text>` | Queue an unsigned post from DM for a random opted-in group. Receiving requires /chat_config confessions on. |

### Mod (chat admin or bot admin)

| Command | Purpose |
|---|---|
| `/shutup @user [duration]`, `/unshutup @user` | Ignore / release a user |
| `/snark_at @user`, `/unsnark @user` | Extra snark toward / release |
| `/ungrudge @user` | Forgive an auto-grudge |
| `/flags` | Active mod flags in this chat |

### Bot admin (DM only)

| Command | Purpose |
|---|---|
| `/list_chat_ids`, `/pick_chat` | Browse known chats (table / picker) |
| `/send_message <chat_id> <text>` | Send a message to a chat as the bot |
| `/delete_msg [chat_id]` | Picker → pick one of the bot's recent (≤ 20) messages in that chat to delete |
| `/delete_last [chat_id] [N]` | Delete the bot's last N (≤ 20) messages in a chat; confirm prompt when N > 1 |
| `/silent_chat <chat_id>`, `/unsilent_chat <chat_id>`, `/silenced_chats` | Admin-only override: silenced chats get `disable_notification=True` for celebration / fortune / retro / confession / ether sends. Not exposed in `/chat_config`. Reachable via `/manage → 💬 Chats → 🤫 Silenced chats`. |
| `/logs [N] [filter]` | Tail the program log ring buffer |
| `/cmdlog` | Command audit log from the DB |
| `/cost [chat_id]` | AI spend last 7 days (works for either provider) |
| `/master_prompt show \| set <text> \| setfile \| reset` | Global persona prompt (use `setfile` to upload a `.txt` for prompts >4079 chars) |
| `/ai_provider show \| claude \| openai` | Switch text-completion provider |
| `/ai_model show \| [provider] <model_id>` | Switch text model for the active (or named) provider |
| `/ai_advisor show \| off \| <model_id>` | The stronger model Dale may consult mid-reply on a hard question (Anthropic's advisor tool) |
| `/quack_chat`, `/quack_all` | Admin-spawn ducks via picker / in every enabled chat |
| `/duckstats_reset [chat_id] [user_id\|all]` | Wipe a user's (or every user's) duck_stats counters in a chat; leaderboard-style picker if no args |
| `/memory_facts [chat_id]` | Inline picker (or direct lookup) of stored durable facts |
| `/memory_facts_all` | Every stored fact across every known chat |
| `/memory_forget <fact_id>` | Delete a fact |
| `/memory_stats` | Per-chat memory diagnostics: counts, freshness, embedding coverage |
| `/memory_summary` | Show the latest stored summary (picker) |
| `/memory_summarize_now` | Force a summary + fact-extraction pass on a chat (picker) |
| `/memory_search [chat_id] <query>` | Semantic-search the embedding store; shows top hits with similarity scores |
| `/facts_chat` | Legacy alias for the `/memory_facts` picker |
| `/debug_help` | Index of the debug-only commands |
| `/debug_captcha`, `/debug_challenge`, `/debug_trivia`, `/debug_recipe`, `/debug_duck`, `/debug_sharephoto`, `/debug_ether` | Force-trigger flows for testing |
| `/debug_clear_challenge [chat_id]` | Clear stuck bef challenge(s) in a chat (default: current). Unsticks a chat where every message gets judged "Not quite. Try again." Challenges also now auto-expire after 1h. |

Plus the ambient triggers: `bang`, `bef`, `ignore` resolve an active duck
(`bef` is AI-gated and may be refused — see below); `bad bot` / `bad
dude` as a reply to a bot message deletes that message.

## AI providers

Text completions default to Claude **Sonnet 5**; embeddings, images,
and audio always go to OpenAI. Both keys live in `.env`:

```
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...   # optional — without it, text falls back to OpenAI
```

Runtime knobs (admin DM only, persisted across restarts):

```
/ai_provider show              # which provider is active + both models
/ai_provider claude            # use Claude for text
/ai_provider openai            # use OpenAI GPT for text
/ai_model claude-opus-5-5      # change the active provider's model (Claude ids are tried first)
/ai_model claude claude-haiku-4-5      # explicitly set Claude's model
/ai_model openai gpt-4.1-mini  # explicitly set OpenAI's model
```

Cost (token counts and a rough USD estimate) is logged per call into the
`openai_usage` table for either provider; `/cost` reports against the
combined log.

## Memory model

See [`docs/MEMORY.md`](docs/MEMORY.md). In short: every inbound and outbound
message is persisted; older messages get folded into a rolling summary;
high-signal facts get pulled out and stored separately; everything is
embedded for semantic recall; prompt assembly picks the most useful slices
within a token budget.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

Tests cover admin auth, chat policy, duckhunt scoring, context building,
token counting, persona resolution, and the OpenAI client wrapper. Set IPEDRO_TEST_DSN to a disposable pgvector database to run the isolated Postgres tests. Telegram and AI providers are mocked.

## Security

- `.env` is gitignored. Never commit your tokens.
- Admin gating uses **numeric Telegram user id only** — never usernames.
- Admin commands are private-DM only.
- `logging_setup.py` redacts plausible secrets from log lines.
- Who can do what, what's limited, and how `/evolve` is fenced in:
  [`docs/SECURITY.md`](docs/SECURITY.md). The latest full review:
  [`docs/AUDIT.md`](docs/AUDIT.md).

If you previously stored secrets in `agents.md` or anywhere in this repo's
git history, **rotate them** — they are considered leaked.

## Legacy import

To pull stats/messages from a V1 deployment, see
[`scripts/migrate_legacy.py`](scripts/migrate_legacy.py).
