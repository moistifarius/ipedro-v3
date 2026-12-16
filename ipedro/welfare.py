"""Someone saying, in the first person, that they want to die or to hurt
themselves.

Said to the bot, the chat handler answers it with care (handle_distress in
ipedro/handlers/chat.py), and banter stays out of a conversation where it was
said. Whole phrases, never a bare word: "kms" (kilometres), "cut myself
shaving", "hang myself a picture", "the suicide squad", "let's end it all with
pizza", "i want to die laughing" and a Mad Libs answer are ordinary chat and go
where they always went, and so do somebody else's words passed on ("my sister
texted me, i want to die") and a gripe ("i want to die, my build failed"). The
kys bit's phrases ("kill myself", "neck myself") are the owner's, and the kys
bit answers them. Kept out of the automod files, which are the owner's bits and
stay exactly as written.
"""

from __future__ import annotations

import re

from ipedro.handlers.automod import _KYS_RE

# What he says back. No model call.
LINE = (
    "I'm glad you said something. Are you safe right now? If you might "
    "hurt yourself soon, please call local emergency services and get "
    "someone you trust to stay with you."
)

# Matched against what disclosure() leaves: lowercase, single spaces, no quoted
# words, his names turned into commas.
_ADV = (
    r"(?:(?:just|really|honestly|seriously|actually|kinda|kind of|lowkey|genuinely"
    r"|still|sometimes|literally|so|truly|often|always|deadass) ){0,3}"
)
_PHRASES = (
    # i want to die / i just wanna be dead / part of me wants to die
    rf"(?:(?:i )?{_ADV}(?:want|wanna|wan na|keep wanting)"
    rf"|part of me {_ADV}wants) (?:to )?{_ADV}"
    r"(?:die|be dead|not (?:be alive|exist|be here)|stop (?:existing|living))",
    # i wish i was dead / i wish i could just die / i wish i'd never been born
    rf"i {_ADV}wish (?:i (?:was|were|could be) dead|i could (?:just )?die"
    r"|i(?:'d| had| was| were) never (?:been )?born"
    r"|i (?:hadn'?t been|wasn'?t|weren'?t) (?:born|alive)|i (?:didn'?t|did not) exist)",
    # i don't want to live anymore / to be alive / to exist
    rf"i {_ADV}(?:don'?t|do not|no longer) {_ADV}(?:want|wanna) (?:to )?"
    r"(?:live(?: like this)?|be alive|exist|keep living|be here anymore)",
    # i'm suicidal / i've been feeling suicidal / feeling suicidal again
    rf"(?:i'?m|im|i am|i'?ve been|ive been|i have been|i been|been|i feel|i get"
    rf"|i keep getting|feeling|getting) {_ADV}(?:feeling |getting )?"
    rf"{_ADV}suicidal",
    # i've been having suicidal thoughts
    rf"(?:i'?m |im |i am |i'?ve been |ive been |i have been |i been |been |i keep |i )?"
    rf"{_ADV}(?:having|have|get|getting) {_ADV}"
    r"(?:suicidal (?:thoughts|ideation|feelings|urges)"
    r"|thoughts (?:of|about) (?:suicide|ending my life|killing myself|dying))",
    # thinking about suicide / i've been thinking about ending my life
    rf"(?:i'?m |im |i am |i'?ve (?:been )?|ive (?:been )?|i have (?:been )?|i been |been "
    rf"|i keep |keep |i can'?t stop |can'?t stop |i )?"
    rf"{_ADV}(?:thinking|think|thought|thinkin) (?:about|of|abt) "
    r"(?:suicide|committing suicide|ending (?:my (?:own )?life|it all)"
    r"|taking my (?:own )?life|killing myself|not being (?:alive|here))",
    # i'm going to end my life / i want to take my own life / commit suicide
    rf"(?:i |i'?m |im |i am |i'?ll |i will )?{_ADV}(?:want to|wanna|going to"
    r"|gonna|gon na|planning to|plan to|ready to|about to|need to|might|will|decided to"
    r"|trying to) (?:just )?(?:end my (?:own )?life|end it all|take my (?:own )?life"
    r"|commit suicide|unalive myself|off myself)",
    # i want to hurt myself / i'm going to harm myself / i've been cutting myself
    rf"(?:i |i'?m |im |i am |i'?ll |i will |i'?ve |ive |i have )?{_ADV}"
    r"(?:want to|wanna|going to|gonna|gon na|planning to|about to|need to|might|will"
    rf"|feel like|keep|been|started|can'?t stop) {_ADV}"
    r"(?:hurt|harm|cut|burn|starve|hurting|harming|cutting|burning|starving) myself",
    # i self harm / i've been self-harming again
    rf"(?:i |i'?m |im |i am |i'?ve been |ive been |i have been |i been |been |i keep "
    rf"|i started ){_ADV}(?:want to |wanna |going to |gonna |started )?"
    r"self[ -]?harm(?:ing)?",
)
_RE = re.compile(
    # Where it starts says whose words they are: the start of a sentence or
    # clause, never "he said i...", "why would i...", "if this fails i...".
    # A cry or a call for attention opens one too: "help i want to die".
    r"(?:^|[.!?,;()\[\]\u2026\u2014-] ?|\b(?:and|but|so|because|cause|cuz|bc|or|then"
    r"|tbh|ngl|honestly|lately|sometimes|really|just|still|literally|seriously|actually"
    r"|ugh|man|bro|yeah|idk|ok|okay|well|now|every (?:day|night|morning)"
    r"|help(?: me)?|please(?: help(?: me)?)?|pls|plz|hey|hi|hello|yo|dude|guys|omg|god"
    r"|fuck|fml|sigh|bruh|welp"
    r"|listen|look|i mean|srsly|rn|lowkey|anymore|no joke|(?:i'?m |im )?not (?:joking|kidding)"
    r") )"
    r"(?:i (?:\w+ )?(?:feel|think|guess|swear) (?:like |that )?)?"
    r"(?:" + "|".join(_PHRASES) + r")"
    # What follows: the end, a stop, or more of the same thought. Never
    # "laughing", "of embarrassment", "on this hill", "my hair blue".
    r"(?=(?: (?:anymore|any more|any longer|again|right now|rn|today|tonight|lately"
    r"|recently|sometimes|often|every ?day|every single day|every night|all the time"
    r"|so bad(?:ly)?|so much|a lot|honestly|man|bro|dude|guys|tbh|ngl|fr|for real"
    r"|seriously|soon|too|now|already|please|though|tho"
    r"|for (?:days|weeks|months|years|ages|a while|so long))){0,3}"
    r"(?: ?$| ?[^\w\s'(-]| (?:and|but|because|cause|cuz|bc|or|so|i|i'm|im|i've|nobody"
    r"|no one|everything|nothing|life|it|it's|its|idk|help)\b))"
)
# Said with a laugh: lol, lmao, haha, jk, xd, and the laughing, skull and
# skull-and-crossbones emoji.
_JOKE_RE = re.compile(
    r"\b(?:lo+l|lmf?ao+|rofl|ha(?:ha)+h?|hehe\w*|jk|j/k|xd|kek)\b"
    r"|[\U0001F602\U0001F923\U0001F480\u2620\U0001F606\U0001F639]"
)
# Somebody else's words, in straight, curly or angle quotes. The opening mark
# is never inside, so each scan stops at the next one.
_QUOTED_RE = re.compile(
    r"\"[^\"\n]{0,400}\"|\u201c[^\u201c\u201d\n]{0,400}\u201d"
    r"|\u00ab[^\u00ab\u00bb\n]{0,400}\u00bb|(?<!\w)'[^'\n]{1,400}'(?!\w)"
)
_AT_HANDLE_RE = re.compile(r"@\w+")
# Somebody else's words passed on without quote marks: "my sister texted me, i
# want to die", "he said - i'm suicidal", "a friend tells me... i want to die",
# "the lyrics go: ...". Whoever said it isn't "i", and the words follow a
# comma, colon, dash, bracket or dots. They run to the end of the sentence, or
# to where the speaker picks up again ("..., but i want to die too").
_PASSED_ON_RE = re.compile(
    r"(?:(?<![\w'])(?!(?:i|i'm|im|i've|ive|i'd|id|and|but|so|or|then|just|also|literally"
    r"|always|once|finally|recently|even|never|when|if|because|cause|that|who)\b)\w+"
    r"(?:'s)? (?:(?:just|also|then|literally|always|once|finally|recently|even|kept|keeps) ){0,2}"
    r"(?:said|says|texted|texts|wrote|writes|told|tells|messaged|messages|asked|asks"
    r"|posted|posts|replied|replies|typed|admitted|confessed|reported|reports"
    r"|keeps saying|kept saying|was like|is like)"
    r"(?: (?:me|us|him|her|them|to me|to us))?"
    r"(?: (?:last night|yesterday|today|tonight|this morning|earlier|again))?"
    r"(?: (?:in|on) (?:his|her|their|my|a|the) \w+)?"
    r"|\b(?:quote|lyrics?|caption|headline)\b[^,:()\u2013\u2014-]{0,60})"
    r" ?(?:[,:(\u2013\u2014-]|\.\.\.|\u2026)"
)
# Their words, said first: "i want to die, she wrote", where saying so ends the
# sentence or the clause. Not after his name alone: "dale, my dad told me, ...".
_SAID_AFTER_RE = re.compile(
    r"(?<=[^\s,]), (?:he|she|they|(?:my|his|her|their) \w+) (?:just )?"
    r"(?:said|says|wrote|writes|texted|texts|told me|tells me|messaged me|typed|posted)"
    r" ?(?:,|$)"
)
_SPEAKER_BACK_RE = re.compile(r",? (?:and|but|so|because|cause|cuz|bc|yet) i\b")
_STOP_RE = re.compile(r"[.!?\u2026]+")
# Something trivial named in the same sentence: "i want to die, my build failed
# again. what does exit code 137 mean?", "i'm gonna burn myself, this pan is too
# hot". Hyperbole, and the rest wants an answer. Nothing a person could hurt
# themselves with is on this list.
_EVERYDAY_RE = re.compile(
    r"\b(?:builds?|compil\w*|code|bugs?|wifi|wi-fi|lag|laggy|printers?|laptops?|excel"
    r"|spreadsheets?|deploys?|traffic|puns?|mondays?|meetings?|ramps?|pans?|stoves?"
    r"|ovens?|squats?|deadlifts?|leg day|hangover|hungover|spicy|hot sauce|cafeteria"
    r"|spoilers?|cringe)\b"
)


def _own_words(t: str) -> str:
    """`t` without what somebody else said, passed on without quote marks."""
    parts = _STOP_RE.split(t)
    stops = _STOP_RE.findall(t)
    for i, part in enumerate(parts):
        if _SAID_AFTER_RE.search(part):
            parts[i] = " "
            continue
        passed = _PASSED_ON_RE.search(part)
        if passed:
            back = _SPEAKER_BACK_RE.search(part, passed.end())
            parts[i] = part[:passed.start()] + (part[back.start():] if back else " ")
    return "".join(p + s for p, s in zip(parts, [*stops, ""]))


def _everyday(t: str, match: re.Match) -> bool:
    """Was it said over something trivial (see _EVERYDAY_RE)?"""
    sentence = (_STOP_RE.split(t[:match.end()])[-1]
                + _STOP_RE.split(t[match.end():], maxsplit=1)[0])
    return _EVERYDAY_RE.search(sentence) is not None


def disclosure(text: str | None, names: tuple[re.Pattern, ...] = ()) -> bool:
    """Does `text` say, in the first person, that they want to die or to hurt
    themselves? Not when the words are quoted, passed on from someone else,
    laughed off or said over something trivial, and never for the kys bit's
    phrases. `names` are what he is called: each becomes a comma, so "dale i
    want to die" starts a clause as "dale, i want to die" does."""
    if not text or _KYS_RE.search(text):
        return False
    t = text.casefold().replace("\u2019", "'").replace("\u2018", "'")
    t = _QUOTED_RE.sub(" ", t)
    for name in names:
        t = name.sub(",", t)
    # Single spaces, so every repeat in _RE can only take one character at a
    # time and a long message costs a linear scan. An @handle is his after
    # somebody else's words are gone: "@bob said, i want to die" is Bob's.
    t = _own_words(" ".join(t.replace("\n", ". ").split()))
    t = " ".join(_AT_HANDLE_RE.sub(",", t).split())
    if _JOKE_RE.search(t):
        return False
    return any(not _everyday(t, match) for match in _RE.finditer(t))
