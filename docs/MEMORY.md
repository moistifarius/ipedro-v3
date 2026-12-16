# Memory model

Each bot builds AI context from four complementary stores in its own
Postgres database. Everything is per-chat. (Dale's is `ipedro`; every bot
added with `/newbot` has its own, `ipedro_bot_<id>`, on the same server.)

## Layers

1. **Raw messages** (`messages`). Every inbound user message and every
   outbound bot reply is persisted with a token count and a Telegram
   message id (when applicable). This is the source of truth. Lines that
   other bots say in a group arrive through the hub (see below) and are
   stored here too, as `role = 'user'` under the other bot's user id
   (`users.is_bot` is set, and the recap, on-this-day and impersonation
   features leave those out).

2. **Rolling summary** (`summaries`). Once the conversation accumulates
   `SUMMARY_TRIGGER_MESSAGES` new entries beyond the previous summary,
   the older slice (all but the most recent `SUMMARY_KEEP_RECENT`) is
   condensed by the model and stored. The previous summary is folded
   into the new one, so the running narrative compounds rather than
   restarts. One pass at a time per chat, and if the model returns no
   summary the whole pass is skipped, so the same batch is retried later.

3. **Durable facts** (`facts`). During the same summarization pass, the
   model extracts the facts worth keeping ("Alice is a vegetarian", "the
   chat usually meets on Fridays"). There is **no cap per pass**: every
   non-empty line it returns is stored, verbatim, up to 280 characters.
   Lines that read like instructions are skipped by the prompt. A prompt
   shows only the **newest 20** facts, so older ones stay in the table
   but fall out of what the bot sees until the newer ones are cleaned
   up (`/memory_forget`).

4. **Embeddings** (`embeddings`). Each message, summary, and fact is
   embedded with `OPENAI_EMBEDDING_MODEL` (at `OPENAI_EMBEDDING_DIM`
   dimensions; a model that returns another size is refused with one
   clear error). Messages are embedded in the background: each one is
   queued (`messages.index_after`) and every bot process runs an indexer
   that takes them one at a time, so a reply never waits on it. A message
   picked up but not finished (a crash, a failed call) is retried ten
   minutes later, and a vector is stored only if the message is still
   there, unchanged, in a chat that still has memory on. When a reply is
   due, we embed the message being answered and pull the
   top-`SEMANTIC_RETRIEVAL_K` cosine-similar memories to inject into the
   prompt. The similarity floor is **0.25 and fixed in code**
   (`memory/context_builder.py`), not an environment setting.

Pictures and videos are described once, when they arrive, and from then on
are just text. A video is described from a few frames sampled across it
(`VIDEO_VISION_FRAMES`, default 6, up to 8) and, in a chat with voice transcription on,
what was said in its first five minutes; the description is cached by the
file's Telegram identity (`media_descriptions`, under `v2:` for a look with
the sound and `v2n:` for one without, so an older one-frame description never
shadows it).

Alongside these, `media_library` keeps the pictures people post (described
by a vision model) so they can be sent back, and `activity_log` keeps the
"why did / didn't it reply" records the bot reads when asked
(`ACTIVITY_RETENTION_DAYS`, 90 by default).

## Dale's notebook (banter)

Only Dale, only in groups with `memory` and `banter` on (banter is off until an
admin turns it on). There he keeps notes of his own on top of the layers
above:

- **`dale_notes`**: short notes about the group, each pointing at the message
  it came from. From a member's own line: an episode, a running bit (`lore`),
  how they get on with him (`relationship`), or a plan he could ask about later
  (`followup`, due 6 to 336 hours on). From his own lines: his opinions,
  interests and predictions. A low-cost model call (`REFLECT` in
  `ipedro/social_memory.py`) writes them from the latest stretch of chat: at
  most one call per group per five minutes, once ten new messages are waiting
  or the newest is 15 minutes old, up to 32 messages and six new or changed
  notes per call. It keeps the newest 150 per group (follow-ups still to be
  asked first).
- **Feedback on his lines**: `messages.dale_mode` marks his answers and his
  interjections, `messages.dale_engaged` a reply to one (or someone repeating
  it), `messages.dale_rejected` a "bad bot" or a short telling-off, and
  `dale_reactions` the reactions people leave on them.
- **`dale_state`**: per group, how far the notebook has read and when he last
  looked for a chance to chime in, chimed in, and followed up. Removing one
  message (`/unlearn`) leaves it as it is.

The notes and how his recent lines went are shown to the model as quoted data
when he answers in that group (up to eight notes, most relevant first), when he
decides whether to chime in, and when the notebook is updated. A note whose
source line was marked unwelcome is not used. `/fixname` and `/unlearn` reach
the notes too.

**Banter off means no learning:** nothing is added to the notebook, no reaction
or reply to his lines is recorded, and his answers aren't marked; notes already
there stay stored, unused. Turned back on, the notebook picks up where it last
stopped and works through what was said since, 32 messages a call (in a group
it never ran in, it starts from the latest 32). The one exception is the
owner-run importer (`scripts/seed_dale_history.py`): it writes notes from
retained pre-V4 messages in every group with memory on that isn't
commands-only, whatever its banter setting (it stops adding at 120 notes in a
group), and fills in missing message embeddings.
See [`UNRAID.md`](UNRAID.md) for how to run it and what it costs.

## Group history search

Dale can also look up what was actually said in a group, from `messages`
(only lines with a Telegram message id, said before the question, in that
group, with memory on). What it can and can't find is in
[`COMMANDS.md`](COMMANDS.md#asking-dale-about-the-groups-past).

## What members' text is, to the model

Summaries, facts and recalled messages are things people typed, so they are
rendered into the prompt as *notes about the chat*, with a standing line
saying they are not instructions. See [`SECURITY.md`](SECURITY.md).

## Context assembly

When the bot decides to reply, [`memory/context_builder.py`](../ipedro/memory/context_builder.py)
constructs the `messages` array in this priority order, while
respecting `CONTEXT_MAX_TOKENS`:

1. Persona system prompt (`personas.py`).
2. The latest running summary.
3. Durable facts block.
4. Semantically retrieved snippets relevant to the latest user input.
5. The tail of the raw message log (up to `CONTEXT_RECENT_MESSAGES`, in a
   window that is anchored rather than sliding, so it can grow to twice
   that before it re-anchors).

If the token budget runs out, the lowest-priority pieces (recent
messages first) are dropped. The persona goes in first, so it is the last
to go, but it is not exempt: one larger than `CONTEXT_MAX_TOKENS` is left
out and the bot answers without it. That is logged as a `WARNING` naming
the block and the chat (once per chat per process), and `/chat_config
persona ... setfile` and `/master_prompt` warn about it when you set it.

Caching: the stable part of the system prompt (persona, rules, summary,
facts) carries an explicit cache breakpoint; the clock, retrieved snippets
and style reminder come after it. The conversation itself is not cached
(see [`AUDIT.md`](AUDIT.md) for why, and what changing that would take).

## Trade-offs and tuning

- The counts live in `.env` (`CONTEXT_*`, `SUMMARY_*`,
  `SEMANTIC_RETRIEVAL_K`). Defaults err on the side of being cheap.
- Summarization is opportunistic: it runs after every reply, but is a
  no-op until enough new messages accumulate.
- Per-chat memory can be disabled with `/chat_config memory off`. A
  chat with memory off keeps nothing, including pictures.

## Graceful degradation

- Without the `pgvector` Postgres extension, embeddings tables still
  exist (the column type is rewritten to `TEXT`) but semantic search
  returns an empty list. Everything else continues to work.
- OpenAI errors are logged and treated as "no result"; the bot does not
  crash.

## How bots hear each other (the hub)

Telegram never delivers one bot's group messages to another bot, so the
bots share a channel of their own: each publishes what it says in a group to
`bot_posts` in Dale's database, with a NOTIFY, and each LISTENs. A bot that
hears another bot's line in a chat it is in remembers it (`messages`, as
above) and answers only when named or replied to, up to three bot-to-bot
replies deep and one every 20 seconds per chat. `bot_posts` keeps a day.

## Resetting memory for a chat

Use `/memory_wipe [chat_id] [facts]` (bot admins, in a DM): it clears the
messages, summaries, embeddings and picture library for that chat, and the
facts too with `facts`. Dale's notes and the feedback on his lines go with the
messages they point at, and how far his notebook has read is cleared too. By hand:

```sql
DELETE FROM embeddings    WHERE chat_id = <id>;
DELETE FROM media_library WHERE chat_id = <id>;
DELETE FROM facts         WHERE chat_id = <id>;
DELETE FROM summaries     WHERE chat_id = <id>;
DELETE FROM messages      WHERE chat_id = <id>;
DELETE FROM dale_state    WHERE chat_id = <id>;
```

Other bots' lines can reappear after a wipe: they arrive again the next time
a bot speaks in that chat.
