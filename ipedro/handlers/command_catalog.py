"""Single source of truth for every command surfaced through /manage.

The /manage hub is rendered ENTIRELY from this catalog: top-level
categories, per-category submenus, and the per-command "card" screens
that show a description + a copy-pasteable usage hint for free-text
commands. Adding a new command later means appending one ``Command``
row here and (if it's interactive) wiring its mgm: action callback in
admin.py — no menu code to touch.

Two flavors of leaf:

* ``action=None`` — a *card* leaf. Tapping it shows the description and
  the usage line in a <code> block so the admin can copy it. Used for
  free-text commands (``/remind <duration> <text>``, ``/aigen <prompt>``,
  etc.) since inline keyboards can't gather their arguments.
* ``action="mgm:..."`` — a *wired* leaf. Tapping it routes to an
  already-implemented mgm: callback (a chat picker, a status panel, a
  toggle screen, etc.). The button label still comes from this catalog
  so the help text and the menu stay in sync.

Categories appear in the /manage top menu in the order they are
*first* introduced below. Commands within each category render in the
order they appear here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    slug: str          # unique key; embedded in callback as ``mgm:cmd:<slug>``
    category: str      # category key (basics, ai, duckhunt, …)
    name: str          # leading-slash command name (``/remind``)
    usage: str         # one-line usage hint for the card (``/remind <duration> <text>``)
    desc: str          # one-line description (shown in card body)
    action: str | None = None  # when set: route to this existing mgm: leaf


@dataclass(frozen=True)
class Category:
    key: str           # short key (matches Command.category)
    label: str         # full button label including emoji
    blurb: str         # one-line caption shown above the submenu


# Order here is the order categories appear in the /manage top menu.
CATEGORIES: tuple[Category, ...] = (
    Category("basics",    "🛠 Basics",            "Core commands and settings."),
    Category("ai",        "🤖 AI",                "Chat, image, voice, snark."),
    Category("duckhunt",  "🦆 Duckhunt",          "Game commands + admin spawns."),
    Category("quotes",    "💬 Quotes & lore",     "Quotes, lexicon, chat stats."),
    Category("reminders", "⏰ Reminders & dates",  "Timers, birthdays, polls."),
    Category("dm",        "🤫 Anonymous (DM)",    "Confessions and private notes."),
    Category("mod",       "🛡 Moderation",         "Shut up, snark, flags."),
    Category("memory",    "💾 Memory",            "Facts, summaries, embeddings."),
    Category("chats",     "🌐 Chats & messaging", "List, pick, send, delete, silent."),
    Category("ai_admin",  "🎛 AI providers",       "Switch text providers + models."),
    Category("debug",     "🛠 Debug & status",     "Diagnostics, logs, toggles."),
)


# ─────────────────────────── COMMAND CATALOG ──────────────────────────────
# Keep slugs ASCII-only and unique. Slug = command name minus the slash, with
# any disambiguating suffix tacked on (e.g. ``ai_provider_admin``).
COMMANDS: tuple[Command, ...] = (
    # ── Basics ───────────────────────────────────────────────────────────
    Command("start",        "basics", "/start",
            "/start", "Greeting + a pointer to /help."),
    Command("help",         "basics", "/help",
            "/help", "Public command index."),
    Command("get_chat_id",  "basics", "/get_chat_id",
            "/get_chat_id", "Echo this chat's id."),
    Command("chat_config",  "basics", "/chat_config",
            "/chat_config [field] [value]",
            "Show or change this chat's settings (slash form)."),
    Command("config",       "basics", "/config",
            "/config",
            "Inline-keyboard settings wizard. From this menu it opens the "
            "chat picker first (same as /config_for); run /config inside a "
            "chat to configure that chat directly.",
            action="mgm:chats:config"),
    Command("manage",       "basics", "/manage",
            "/manage",
            "This hub — every admin function, categorized (admin, DM).",
            action="mgm:top"),

    # ── AI ───────────────────────────────────────────────────────────────
    Command("a",            "ai", "/a, /askai, /ask",
            "/a <question>",
            "Quick AI answer (no memory write)."),
    Command("aigen",        "ai", "/aigen, /generate",
            "/aigen <prompt>",
            "Generate an image."),
    Command("aitranslate",  "ai", "/aitranslate",
            "/aitranslate",
            "Translate a replied-to voice note."),
    Command("catfact",      "ai", "/catfact",
            "/catfact", "Dubious cat fact."),
    Command("beneficiality","ai", "/beneficiality",
            "/beneficiality",
            "Score whether I'd butt in right now."),
    Command("dalegif",      "ai", "/dalegif",
            "/dalegif <tags> (as a reply to a GIF)",
            "Curate the Dale GIF library: reply to a GIF to save it, "
            "or list / test / remove / seed."),
    Command("whatdid",      "ai", "/whatdid",
            "/whatdid @user",
            "Summarize what they've been up to."),
    Command("tldr",         "ai", "/tldr",
            "/tldr [duration]",
            "Summarize the recent chat (default 24h)."),
    Command("haiku",        "ai", "/haiku",
            "/haiku", "Haiku about the recent chat."),
    Command("this_or_that", "ai", "/this_or_that",
            "/this_or_that A | B",
            "I decide, dramatically."),
    Command("echo_cmd",     "ai", "/echo",
            "/echo @user [topic]",
            "Mimic that user's style."),
    Command("unlearn",      "ai", "/unlearn",
            "/unlearn <the false belief>  (admin)",
            "Scrub something the chat tricked the bot into believing — across "
            "facts, the summary and the bot's own messages — and leave a "
            "correction so it sticks. Never touches what people typed."),
    Command("fixname",      "ai", "/fixname",
            "/fixname <wrong> -> <right>  (chat admin)",
            "Fix a name the bot keeps getting wrong — recursively across "
            "summaries, facts, and the bot's own past messages. Never "
            "rewrites what people actually typed. Careful with names that "
            "are also common words (Will, Grace, Rose, ...) — it's a "
            "whole-word replace."),
    Command("roast",        "ai", "/roast",
            "/roast @user", "Toast that user."),
    Command("compliment",   "ai", "/compliment",
            "/compliment @user", "Compliment that user."),
    Command("lyric",        "ai", "/lyric",
            "/lyric <line>",
            "I confidently mishear the lyric."),
    Command("meme",         "ai", "/meme",
            "/meme top text | bottom text",
            "Generate a meme image."),
    Command("reverse",      "ai", "/reverse",
            "/reverse [mute]  (on a video or GIF)",
            "Play a video, GIF or round video backwards."),
    Command("redditmeme",   "ai", "/redditmeme, /rmeme",
            "/redditmeme [topic]  (or /rmeme)",
            "No topic: a post from Reddit's r/popular. With a topic: search "
            "Reddit for a relevant meme. Caption is the post's top comment. "
            "Also triggers in chat: 'hey dale, give me a meme about this'."),
    Command("ether",        "ai", "/ether",
            "/ether <text> | /ether (reply to voice)",
            "Transmit a message as staticky shortwave-voice into another "
            "ether-tuned chat."),
    Command("tests",        "ai", "/tests, /quiz, /quizzes",
            "/tests  (or /quiz, /quizzes)",
            "Menu of personality tests — tap one to take it. Each is a picture "
            "per question, tap the scale, scored profile + result card + "
            "Retake. Based on validated, cited scales; for fun, not diagnoses."),
    Command("disgusttest",  "ai", "/disgusttest",
            "/disgusttest  (or /icktest)",
            "How easily grossed out you are — food + the macabre (Food Disgust "
            "Scale + Disgust Scale-Revised)."),
    Command("darktriad",    "ai", "/darktriad",
            "/darktriad  (or /villain)",
            "How much of a bastard you are: Machiavellianism, psychopathy, "
            "narcissism (Dirty Dozen)."),
    Command("foodtest",     "ai", "/foodtest",
            "/foodtest  (or /neophobia)",
            "Picky vs adventurous eater (Food Neophobia Scale)."),
    Command("bigfive",      "ai", "/bigfive",
            "/bigfive  (or /personality)",
            "Your OCEAN personality profile (Ten-Item Personality Inventory)."),
    Command("disgustboard", "ai", "/disgustboard",
            "/disgustboard  (or /ickboard)",
            "This chat's disgust-test leaderboard."),
    Command("darktriadboard","ai", "/darktriadboard",
            "/darktriadboard  (or /villainboard)",
            "This chat's dark-triad leaderboard."),
    Command("foodboard",    "ai", "/foodboard",
            "/foodboard  (or /pickyboard)",
            "This chat's food-neophobia leaderboard."),
    Command("quiz_warmup",  "ai", "/quiz_warmup",
            "/quiz_warmup  (admin, DM)",
            "Pre-generate & cache every quiz's question illustrations so the "
            "tests run in picture mode. Shows cache counts; makes the rest in "
            "the background."),

    # ── Duckhunt ─────────────────────────────────────────────────────────
    Command("duckhunt",     "duckhunt", "/duckhunt",
            "/duckhunt", "Spawn a duck in this chat (if enabled)."),
    Command("quackflag",    "duckhunt", "/quackflag",
            "/quackflag", "Is there an active duck?"),
    Command("duckstats",    "duckhunt", "/duckstats",
            "/duckstats", "Leaderboard for this chat."),
    Command("duckfriends",  "duckhunt", "/duckfriends",
            "/duckfriends",
            "Your roster of befriended ducks here."),
    Command("duckname",     "duckhunt", "/duckname",
            "/duckname <id> <name>",
            "Name one of your befriended ducks."),
    Command("ducknames",    "duckhunt", "/ducknames",
            "/ducknames [page]",
            "Every named duck across every chat (paginated)."),
    Command("global_leaderboard", "duckhunt", "/global_leaderboard",
            "/global_leaderboard",
            "Duck leaderboard across all chats."),
    Command("quack_chat",   "duckhunt", "/quack_chat",
            "/quack_chat",
            "Admin: spawn a duck in a chat (picker).",
            action="mgm:duck:spawn"),
    Command("quack_all",    "duckhunt", "/quack_all",
            "/quack_all",
            "Admin: spawn a duck in every duckhunt-enabled chat.",
            action="mgm:duck:spawnall"),
    Command("duckstats_reset", "duckhunt", "/duckstats_reset",
            "/duckstats_reset",
            "Admin: wipe one (or all) user's duck_stats counters in a chat.",
            action="mgm:duck:reset"),
    Command("duckstats_edit",  "duckhunt", "/duckstats_edit",
            "/duckstats_edit",
            "Admin: edit a user's duck_stats fields (+/- buttons).",
            action="mgm:duck:edit"),

    # ── Quotes & lore ────────────────────────────────────────────────────
    Command("quote",        "quotes", "/quote",
            "/quote (reply to save) | /quote (alone for random)",
            "Save a replied-to message, or surface a random saved one."),
    Command("quotes",       "quotes", "/quotes",
            "/quotes", "List recent quotes."),
    Command("unquote",      "quotes", "/unquote",
            "/unquote <id>", "Delete a saved quote."),
    Command("catchphrases", "quotes", "/catchphrases",
            "/catchphrases @user",
            "Their repeated phrases."),
    Command("lexicon",      "quotes", "/lexicon",
            "/lexicon @user", "Their top words."),
    Command("heatmap",      "quotes", "/heatmap",
            "/heatmap",
            "This chat's activity by hour-of-day."),
    Command("whoslurking",  "quotes", "/whoslurking",
            "/whoslurking",
            "Users silent for more than 7 days."),
    Command("karma",        "quotes", "/karma",
            "/karma",
            "Chat karma leaderboard (👍/👎 reactions grant/dock)."),
    Command("onthisday",    "quotes", "/onthisday",
            "/onthisday",
            "Resurface what people said on this calendar day in the past."),
    Command("pic",          "quotes", "/pic",
            "/pic <what it showed / who posted it / when>",
            "Send back a picture posted in this chat, found by what's in it. "
            "Or just say 'dale send that pic of the grill'."),
    Command("pics",         "quotes", "/pics",
            "/pics",
            "The last few pictures posted here, as the bot remembers them."),

    # ── Reminders & dates ────────────────────────────────────────────────
    Command("remind",       "reminders", "/remind",
            "/remind <duration> <text>",
            "Ex: /remind 1h30m feed the cat."),
    Command("birthday",     "reminders", "/birthday",
            "/birthday MM-DD",
            "Set your birthday."),
    Command("anniversary",  "reminders", "/anniversary",
            "/anniversary <name> MM-DD-YYYY",
            "Mark a chat date."),
    Command("dates",        "reminders", "/dates",
            "/dates", "List all tracked dates here."),
    Command("poll",         "reminders", "/poll",
            "/poll Q | A | B | …",
            "Create a poll (quiz, public, timed…), or draft one from a reply or screenshot."),
    Command("madlibs",      "reminders", "/madlibs",
            "/madlibs [theme | stop]",
            "Play Mad Libs: I ask for words one at a time, then read out the story."),

    # ── Anonymous (DM only) ──────────────────────────────────────────────
    Command("confess",      "dm", "/confess",
            "/confess send <text>",
            "Queue a post for a random opted-in group (DM only)."),

    # ── Moderation ───────────────────────────────────────────────────────
    Command("shutup",       "mod", "/shutup",
            "/shutup @user [duration]",
            "Bot ignores them."),
    Command("unshutup",     "mod", "/unshutup",
            "/unshutup @user", "Release the shutup flag."),
    Command("snark_at",     "mod", "/snark_at",
            "/snark_at @user",
            "Extra snark toward them."),
    Command("unsnark",      "mod", "/unsnark",
            "/unsnark @user", "Release the snark flag."),
    Command("ungrudge",     "mod", "/ungrudge",
            "/ungrudge @user", "Release the auto-grudge flag."),
    Command("flags",        "mod", "/flags",
            "/flags", "Active flags in this chat."),

    # ── Memory / embeddings (admin) ─────────────────────────────────────
    Command("memory_facts", "memory", "/memory_facts",
            "/memory_facts [chat_id]",
            "Browse stored facts for a chat.",
            action="mgm:memory:facts"),
    Command("facts_chat",   "memory", "/facts_chat",
            "/facts_chat",
            "Legacy alias for /memory_facts (chat picker).",
            action="mgm:memory:facts"),
    Command("memory_facts_all", "memory", "/memory_facts_all",
            "/memory_facts_all",
            "Every fact across every chat."),
    Command("memory_forget","memory", "/memory_forget",
            "/memory_forget <fact_id>",
            "Delete a single fact."),
    Command("memory_wipe",  "memory", "/memory_wipe",
            "/memory_wipe [chat_id] [facts]",
            "Erase a chat's conversation memory (messages + summary + "
            "embeddings). Add ``facts`` to also clear durable facts."),
    Command("memory_stats", "memory", "/memory_stats",
            "/memory_stats",
            "Per-chat memory diagnostics (picker).",
            action="mgm:memory:stats"),
    Command("memory_summary", "memory", "/memory_summary",
            "/memory_summary",
            "Latest stored summary (picker).",
            action="mgm:memory:summary"),
    Command("memory_summarize_now", "memory", "/memory_summarize_now",
            "/memory_summarize_now",
            "Force a summary + fact-extraction pass (picker).",
            action="mgm:memory:force"),
    Command("memory_search","memory", "/memory_search",
            "/memory_search [chat_id] <query>",
            "Semantic search the embedding store."),

    # ── Chats & messaging (admin) ────────────────────────────────────────
    Command("list_chat_ids","chats", "/list_chat_ids",
            "/list_chat_ids", "List all known chats.",
            action="mgm:chats:list"),
    Command("pick_chat",    "chats", "/pick_chat",
            "/pick_chat", "Picker that returns a chat id.",
            action="mgm:chats:pick"),
    Command("config_for",   "chats", "/config_for",
            "/config_for [chat_id]",
            "Open the /config wizard for any chat from DM.",
            action="mgm:chats:config"),
    Command("send_message", "chats", "/send_message",
            "/send_message <chat_id> <text>",
            "Send a message as the bot."),
    Command("delete_msg",   "chats", "/delete_msg",
            "/delete_msg [chat_id]",
            "Pick a recent bot message to delete."),
    Command("delete_last",  "chats", "/delete_last",
            "/delete_last [chat_id] [N]",
            "Delete the last N (≤ 20) bot messages in a chat."),
    Command("silenced_chats", "chats", "/silenced_chats",
            "/silenced_chats",
            "Show the admin-only 'silent' override list.",
            action="mgm:chats:silenced"),
    Command("silent_chat",  "chats", "/silent_chat",
            "/silent_chat <chat_id>",
            "Add a chat to the silenced set."),
    Command("unsilent_chat","chats", "/unsilent_chat",
            "/unsilent_chat <chat_id>",
            "Remove a chat from the silenced set."),

    # ── AI providers / persona (admin) ───────────────────────────────────
    Command("ai_provider",  "ai_admin", "/ai_provider",
            "/ai_provider show|claude|openai",
            "Show or switch the text-completion provider.",
            action="mgm:ai:show"),
    Command("ai_model",     "ai_admin", "/ai_model",
            "/ai_model show | [provider] <model_id>",
            "Show or switch the active text model."),
    Command("ai_advisor",   "ai_admin", "/ai_advisor",
            "/ai_advisor show | off | <model_id>",
            "Show, set or turn off the stronger model Dale may consult "
            "mid-reply on a hard question."),
    Command("master_prompt","ai_admin", "/master_prompt",
            "/master_prompt show | set <text> | setfile | reset",
            "Inspect or override the global persona prompt."),
    Command("evolve",       "ai_admin", "/evolve",
            "/evolve <what you want changed>",
            "Owner only, in DM: ask the bot to change its own code. Files "
            "a GitHub issue on your approval; a build turns it into a PR."),
    Command("newbot",       "ai_admin", "/newbot",
            "/newbot <token> <Name>[, aliases] (persona on later lines)",
            "Owner only, in DM: add another bot — its own Telegram "
            "account, process and memory, run by the supervisor."),
    Command("bot_persona",  "ai_admin", "/bot_persona",
            "/bot_persona <#n or name> [new description]",
            "Owner only, in DM: show another bot's persona, or rewrite it "
            "from a new description and the chats' memory."),
    Command("bots",         "ai_admin", "/bots",
            "/bots · /bot_stop|/bot_start|/bot_remove <#n or name>",
            "Owner only, in DM: list the other bots and whether they're "
            "running; stop, start or remove one."),

    # ── Debug & status (admin) ───────────────────────────────────────────
    Command("debug_help",   "debug", "/debug_help",
            "/debug_help", "Index of debug-only commands."),
    Command("debug_status", "debug", "(status)",
            "(panel)",
            "Diagnostics: provider, models, chat/message/fact counters, "
            "pgvector availability.",
            action="mgm:debug:status"),
    Command("debug_logs",   "debug", "/logs",
            "/logs [N] [filter]",
            "Tail the bot's program logs.",
            action="mgm:debug:logs"),
    Command("debug_cost",   "debug", "/cost",
            "/cost [chat_id]",
            "AI spend (last 7 days).",
            action="mgm:debug:cost"),
    Command("debug_cmdlog", "debug", "/cmdlog",
            "/cmdlog",
            "Command audit log from the DB.",
            action="mgm:debug:cmdlog"),
    Command("debug_activity", "debug", "/activity",
            "/activity [N] [chat_id] [event_type]",
            "Why the bot did or didn't answer: every reply, deliberate "
            "silence, canned line, GIF and reaction, with its reason."),
    Command("debug_toggles","debug", "/debug_toggle",
            "/debug_toggle [name] [on|off]",
            "Admin-scoped duckhunt cheats: always_hit, always_miss, "
            "always_pass_challenge, always_fail_challenge, "
            "always_refuse_bef, bypass_cooldowns.",
            action="mgm:debug:toggles"),
    Command("debug_captcha","debug", "/debug_captcha",
            "/debug_captcha", "Force a captcha challenge here."),
    Command("debug_challenge","debug", "/debug_challenge",
            "/debug_challenge",
            "Random bef challenge (captcha|trivia|recipe)."),
    Command("debug_trivia", "debug", "/debug_trivia",
            "/debug_trivia", "Force a trivia challenge."),
    Command("debug_recipe", "debug", "/debug_recipe",
            "/debug_recipe", "Force a recipe challenge."),
    Command("debug_duck",   "debug", "/debug_duck",
            "/debug_duck", "Alias for /duckhunt (force-spawn here)."),
    Command("debug_sharephoto","debug", "/debug_sharephoto",
            "/debug_sharephoto",
            "Force Dale to generate + post a photo now."),
    Command("debug_redditmeme","debug", "/debug_redditmeme",
            "/debug_redditmeme",
            "Diagnose /redditmeme: oauth mode, token acquisition, and the "
            "HTTP status of a real Reddit data call."),
    Command("debug_ether",  "debug", "/debug_ether",
            "/debug_ether",
            "Force one ether broadcast right now (needs ≥ 2 ether-enabled chats)."),
    Command("debug_clear_challenge","debug", "/debug_clear_challenge",
            "/debug_clear_challenge [chat_id]",
            "Clear stuck bef challenge(s) in a chat."),
    Command("debug_clear_duck","debug", "/debug_clear_duck",
            "/debug_clear_duck",
            "Force-resolve a chat's active duck (picker).",
            action="mgm:debug:cleard"),
    Command("debug_persona","debug", "/debug_persona",
            "/debug_persona",
            "Show the exact system prompt this chat resolves to + which "
            "layer (master_prompt / persona_custom / NEUTRAL) won."),
    Command("ether_status", "debug", "/ether_status",
            "/ether_status",
            "Which interference source the last /ether used + cache state."),
    Command("ether_refresh","debug", "/ether_refresh",
            "/ether_refresh",
            "Drop the live shortwave cache; next /ether refetches."),
)


def categories_in_order() -> tuple[Category, ...]:
    """The order categories should appear in the /manage top menu."""
    return CATEGORIES


# Commands that only the deployment that runs the other bots registers
# (settings.manages_bots, i.e. Dale). Another bot's /manage menu must not
# offer buttons for commands its router doesn't have.
MANAGER_ONLY: frozenset[str] = frozenset({"evolve", "newbot", "bot_persona", "bots"})


def commands_in_category(
    category: str, *, manages_bots: bool = True,
) -> tuple[Command, ...]:
    """Every command tagged ``category``, in declaration order."""
    return tuple(
        c for c in COMMANDS
        if c.category == category and (manages_bots or c.slug not in MANAGER_ONLY)
    )


def command_by_slug(slug: str) -> Command | None:
    """O(n) lookup is fine — catalog is <200 rows. Returns None if absent."""
    for c in COMMANDS:
        if c.slug == slug:
            return c
    return None


def category_by_key(key: str) -> Category | None:
    for cat in CATEGORIES:
        if cat.key == key:
            return cat
    return None


def all_action_targets() -> tuple[str, ...]:
    """Every distinct ``action`` value referenced by a catalog row.

    Used by the leaf-manifest test to confirm wired actions resolve to
    real mgm: leaves so we don't ship a button that goes nowhere.
    """
    return tuple(sorted({c.action for c in COMMANDS if c.action}))
