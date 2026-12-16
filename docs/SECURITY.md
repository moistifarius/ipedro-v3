# Security notes

The threat model is a private group of about ten people and one operator: a
malicious *member*, or a careless operator, not the open internet. What
matters is who can make the bot do something it shouldn't, spend money, or
write text into its own prompt. The latest full review is
[`AUDIT.md`](AUDIT.md).

## Who can do what

| Tier | Who | Can |
|---|---|---|
| **Owner** | Telegram user `315660812`. Not configurable. | Everything below, plus `/evolve`, `/newbot`, `/bot_persona`, `/bots`, `/bot_stop`, `/bot_start`, `/bot_remove`. Only in a private chat with the bot; silently ignored in groups. |
| **Bot admin** | The owner plus `ADMIN_USER_IDS=…,…` (numeric ids; usernames are never accepted). | The admin commands in [`COMMANDS.md`](COMMANDS.md), in a private chat with the bot only. Exempt from the spend limits. |
| **Chat admin** | A Telegram admin or creator of *that* chat. | `/config` and the other settings for their own chat, `/shutup`, `/snark_at` and friends on members, `/fixname`. Never another chat's settings, and never a mod command aimed at a bot admin. |
| **Member** | Anyone the bot can hear. | Ordinary commands and conversation, within the limits below. |

Admin commands and every admin button check the tier. The config wizard also
checks that a button's target chat is the chat it was opened in (bot admins,
who drive it from a DM, excepted), so a hand-built callback can't edit
another chat.

## Text written by members is data

Anything a member types can end up in the model's prompt later: a summary, a
remembered fact, a recalled message, an impersonation request. So:

- Summaries and facts are rendered as notes *about* the conversation, with
  a standing instruction that they are not instructions.
- The fact extractor skips instruction-shaped lines.
- `/fixname` rewrites the bot's own notes everywhere in a chat, so it is a
  chat-admin command and only accepts something shaped like a name (short, no
  markup, no sentences).
- A persona written for another bot (`/newbot` with a description) draws on
  what the bots remember, from **group** chats only. Direct messages are
  never used, because the new bot speaks in groups.
- `/confess` posts go to groups only, never into someone's DM, and only to
  groups that turned `confessions` on. A new confession is stored without its
  sender; ones sent before V4 still have the sender's id in
  `confessions.submitted_by`, which nothing reads.
- Dale's notebook (where `banter` is on) is written by a model from what
  members said, so it is member text once removed. The notes are short (240
  characters), each tied to the message it came from, shown to the model as
  quoted data with a standing line that they are fallible and never
  instructions, and left out once that message is marked unwelcome.
- Group history search reads only the group it was asked in: the chat and the
  question come from the Telegram message, never from the model, and the
  results reach the model labelled as untrusted quotes. A turn that searched
  can't pass anything to another chat, and one that passed a message on can't
  search.

## Someone saying they want to die

Anyone telling a bot, in the first person, that they want to die or to hurt
themselves gets a short fixed reply (are you safe, call local emergency
services, get someone you trust to stay with you), with no model call, when it
is said to the bot: a DM, a reply to it, its name or @handle (not under the
`reply` policy), or a chat set to `always`; never under `commands`, and never
for a forwarded message. It comes before games, the `/shutup` gate and the bits,
so a muted member still hears back. It matches whole phrases only
(`ipedro/welfare.py`): a laughed-off line, quoted words, someone else's words
passed on ("my sister texted me, i want to die"), one said over something
trivial in the same sentence ("i want to die, my build failed again") and the
kys bit's phrases ("kill myself", "neck myself") don't count, and those, like
anything it misses, carry on as normal. A message with a kys phrase anywhere
gets the kys bit where `automod` is on, even when another part of it would have
got the welfare reply ("i want to die. everyone tells me to kys"). With memory
on, both turns are recorded; banter stays out of a conversation where one was
said in the last four messages.

## Dale passing a message to another chat

`pass_it_along` (ipedro/relay.py) is the one place text typed in one chat is
posted into another by the bot. Whether Dale does it is persona and can be
talked around, so the rules are code: both chats opted in through the ether,
the destination a group he can post in and named by title with exactly one
match (no listing of other chats), the message signed with the asker's name and
chat (scrubbed like the message: no links, @-pings or leading slash; nothing for
an anonymous admin or a channel), 500 characters (refused, not cut), no links,
@-mentions or /commands, and per-person, per-chat and per-destination hourly
limits (bot admins are exempt from the per-person one only). Only Dale is
offered the tool. The record of it is in both chats' activity logs.

## Spend

Each person gets a per-hour allowance of the commands that cost real money
(bot admins are exempt):

| Command | Per person per hour |
|---|---|
| `/aigen` (`/generate`), `/meme`, "make a meme about …" | 5 |
| `/ether` (also 10 per chat) | 3 |
| `/a` | 30 |
| `/aitranslate` | 10 |
| `/duckhunt` summoning a duck | 6 |
| a poll drafted from material (`/poll` on a reply, screenshot or text; a poll typed out whole isn't counted) (also 20 per chat) | 10 |
| watching a video, GIF or video note (also 20 per chat) | 8 |
| `/reverse` playing a video backwards (CPU, not money; also 15 per chat) | 6 |
| starting a Mad Libs game (one model call for the story; also 12 per chat) | 6 |
| Dale passing a message to another chat (also 3 per chat) | 2 |

The counters live in memory, so a restart hands out one extra window.
`/cost` reports spend per chat; calls that aren't tied to a chat are
attributed to the chat that asked.

Not in the table, because nobody asks for them: Dale's own calls in a group
with `banter` on, all to the low-cost model and all in `/cost` under that group.

- **The notebook:** at most one call per group per five minutes, only in a
  group active in the last day and only for new messages (it waits for ten, or
  for the newest to be 15 minutes old). Each reads up to 32 messages of up to
  420 characters and writes at most 700 tokens. A failed call (or a save that
  fails) waits 5, 10, 20, 40, then 60 minutes before the next try, and the same
  messages failing four times in a row are skipped without another call. Turned
  back on after a break, it catches up 32 messages a call.
- **Chiming in:** one call (150 tokens out) per look, at most one look per group
  every two minutes and one per new message, only on a short statement and never
  within three minutes of his last message. A follow-up is a look too.
- The notes his answers carry ride inside the normal reply's
  `CONTEXT_MAX_TOKENS`.

The pre-V4 importer (`scripts/seed_dale_history.py`) is owner-run and calls
nothing without `--apply`. With it: one embedding request per 100 retained
messages that have no vector, and one low-cost call per 240 messages (up to
240 lines of 320 characters in, 600 tokens out, one retry when the reply isn't
a notes list), in every group with memory on that isn't commands-only, banter
on or off.

## Outbound fetches

Anything the bot downloads on a member's or a third party's say-so (a
Reddit post's media, quiz illustrations) is fetched through
`ipedro/net_safety.py`: public addresses only, checked again on every
redirect. Loopback, private ranges, link-local (cloud metadata) and the
like are refused. Not covered: DNS rebinding between the check and the
connection, which would need a pinned resolver.

## Secrets

- All secrets live in environment variables, loaded by `pydantic-settings`
  from `.env`. `.env` is in `.gitignore`; `.env.example` has none.
- `ipedro/logging_setup.py` redacts plausible secret-looking values from
  log records whenever the line mentions a key term.
- **Other bots' Telegram tokens are stored in plaintext** in Dale's database
  (`bot_registry.token`), because the supervisor has to start them. Anyone
  who can read that table, or a backup of it, can act as those bots. The
  message that carries a token to `/newbot` is deleted on sight, and a token
  posted in a group is deleted and the owner is told.
- Other bots inherit the model API keys (they use the same providers) and
  `ADMIN_USER_IDS` (so Dale's bot admins are bot admins on every bot), but
  not the owner's `EVOLVE_GITHUB_TOKEN`, and each has its own database.
  Only Dale registers `/evolve` and `/newbot`; the owner tier exists on Dale
  alone.
- `agents.md`, kept for historical context, **previously contained real
  Telegram and OpenAI keys**. If you re-use this repository, treat those
  keys as compromised and rotate them. (Removing the file from the working
  tree does NOT remove it from git history.)
- Rotate `TELEGRAM_BOT_TOKEN`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and
  `EVOLVE_GITHUB_TOKEN` immediately if one ever appears in a git history or
  a log.

## `/evolve`: the bot changing its own code

Only the owner's own typed words ever reach the coding agent. Not a
model-written summary, not quoted chat history. Filing takes the owner's
command *and* a button tap, and the bot's model has no tool that can file
anything.

What happens next is `.github/workflows/dale-evolve.yml`, in three jobs so
that no code the agent wrote runs anywhere that can write to GitHub:

1. **implement**: read-only token. Claude Code runs with the model API key
   and a short list of allowed tools, and its commits leave as a git bundle.
2. **verify**: read-only token, no secrets. Runs the test suite on exactly
   those commits and on `main`; the change may not pass fewer tests than
   `main`.
3. **publish**: the only job that can write, and it never runs the agent's
   code. It pushes a new branch (`dale-request-<issue>-<run>`), opens the
   PR, asks **`main`'s** copy of `ipedro/merge_policy.py` whether it may
   merge, and merges only the commit that was tested.

A PR merges itself only if the agent finished cleanly, the tests pass, and
every changed file is plain content: `ipedro/prompts.py`, the automod bits,
the GIF seed list (each parsed and required to still be pure data), or a
brand-new test file. Any code, any deleted file, any edit to an existing
test or anything not on that list waits for the owner.

Things worth knowing:

- `EVOLVE_GITHUB_TOKEN` can only file issues, but the workflow's authorization
  is "an issue the owner's account opened carrying the bot's marker". Whoever
  holds that token can therefore start an agent run as the owner. Keep it
  scoped to this one repository with Issues read/write and nothing else.
- Setting a branch-protection rule on `main` (a pull request is required,
  zero approvals so content PRs can still merge) is recommended as a second
  lock. Nothing in the workflow pushes to `main`, but it costs nothing.
- The workflow needs the one-time setup at the top of the file, including the
  `ANTHROPIC_API_KEY` repository secret.

## Hardening already in place

- The Docker image runs as a non-root user (`ipedro`).
- Postgres is reached only via the compose network unless you explicitly
  publish its port. Every bot opens a small connection pool against one
  Postgres; see "Other bots" in [`DEPLOY.md`](DEPLOY.md) for the connection
  budget.
- Each command argument is validated before use; bad arguments produce
  friendly errors rather than tracebacks.
- Provider calls have timeouts and one bounded retry layer, and never
  surface raw exceptions to the user.
- The long admin listings (`/logs`, `/activity`, `/cmdlog`,
  `/memory_facts_all` and the like) are split under Telegram's 4096-character
  limit instead of failing to send.

## Known limitations

- Voice transcription is disabled if the chat sets `voice off`. Voice
  notes themselves are downloaded to memory only — they are not persisted
  to disk.
- The semantic index (`ivfflat`) needs `ANALYZE` for best performance after
  bulk imports; this is a Postgres operational concern, not a bot bug.
- `/unquote` and `/quote` are open to every member on purpose (the quote
  list is communal), and `/duckhunt` can be used by any member (six
  summons an hour each).
- The spend counters are in memory and per process.
- The system prompt's cache covers the stable prefix only; the conversation
  history is not cached. See `AUDIT.md` for why, and for the redesign that
  would change it.
