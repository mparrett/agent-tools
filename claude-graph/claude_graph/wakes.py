"""Who started each turn: a person, or something automated (a /loop or cron wakeup, a
background task finishing, another session's message, an SDK call, a resume whose
hooks wrote to the transcript without running a turn).

Only the row that starts a turn is classified; every record after it inherits that
label until the next one. Most user rows are not turn starters: tool results, and the
"ride-alongs" Claude Code injects inside a turn someone else started (skill bodies,
command caveats, provenance markers, `!` output, interruption notices). Treating those
as starters is what makes a naive "origin isn't human" rule mark human turns as
automated.

The fields are a fact about Claude Code's wire format, re-derived from a real store:
`turnOrigin` is the most specific, `origin.kind` the next. Transcripts older than
those fields carry neither; their turns are left unmarked rather than guessed at.
"""

# turnOrigin / origin.kind values that mean nobody typed the turn, mapped to the
# label the page shows.
_AUTO_TURN_ORIGINS = {
    "scheduled": "scheduled",
    "task_notification": "task",
    "peer": "peer",
    "sdk": "sdk",
}
_AUTO_ORIGIN_KINDS = {
    "task-notification": "task",
    "peer": "peer",
    "coordinator": "coordinator",
}

# Rows that ride along inside a turn and never start one. Matched on the text's
# opening, since most carry no origin fields.
_RIDE_ALONG_PREFIXES = (
    "<local-command-caveat>",
    "<artifact-content-authored-by-others",
    "<bash-stdout>",
    "<bash-stderr>",
    "<system-reminder>",
    "[Request interrupted by user",
    "Base directory for this skill:",
    "This session is being continued from a previous conversation",
)

HUMAN = "human"
RESUME = "resume"


def _prompt_text(entry):
    """The text of a user prompt row; None for tool results and non-user rows."""
    if entry.get("type") != "user":
        return None
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
        return None
    return " ".join(c.get("text", "") for c in content if isinstance(c, dict))


def turn_starter(entry):
    """HUMAN, an automated label, or None when the row doesn't start a turn."""
    text = _prompt_text(entry)
    if text is None:
        return None
    origin = entry.get("origin") if isinstance(entry.get("origin"), dict) else {}
    # Pulse relays a phone message as a plugin turn marked asUser: a person typed it.
    if origin.get("asUser"):
        return HUMAN
    turn_origin, kind = entry.get("turnOrigin"), origin.get("kind")
    if turn_origin == "human" or kind == "human":
        return HUMAN
    if turn_origin in _AUTO_TURN_ORIGINS:
        return _AUTO_TURN_ORIGINS[turn_origin]
    if kind in _AUTO_ORIGIN_KINDS:
        return _AUTO_ORIGIN_KINDS[kind]
    if entry.get("isMeta") or text.lstrip().startswith(_RIDE_ALONG_PREFIXES):
        return None
    # No origin fields: an older transcript, a typed /command or `!` input. Unmarked.
    return HUMAN


def _is_resume_hook(entry):
    att = entry.get("attachment")
    return (
        entry.get("type") == "attachment"
        and isinstance(att, dict)
        and att.get("hookName") == "SessionStart:resume"
    )


def classify(entries):
    """Walk a transcript's records in order. Returns (auto_timestamps, wakes, tokens):
    the timestamps of every record inside an automated turn, the count of automated
    turns by label, and the context tokens the first API call of each one read."""
    current = None
    auto_ts, wakes, tokens = [], {}, 0
    awaiting_usage = False
    # A resume counts as a wake only if no person takes the session up before the
    # next turn starts: resuming to type into it is not automated.
    pending_resume = False
    for e in entries:
        starter = turn_starter(e)
        if starter is not None:
            if pending_resume and starter != HUMAN:
                wakes[RESUME] = wakes.get(RESUME, 0) + 1
            pending_resume = False
            current = starter
            if starter != HUMAN:
                wakes[starter] = wakes.get(starter, 0) + 1
                awaiting_usage = True
            else:
                awaiting_usage = False
        elif _is_resume_hook(e):
            # A resume writes hook output before anyone types; until a turn starts,
            # that activity is the resume's, not a person's.
            current = RESUME
            pending_resume = True
        if awaiting_usage and e.get("type") == "assistant":
            usage = (e.get("message") or {}).get("usage") or {}
            if usage:
                tokens += (
                    usage.get("input_tokens", 0)
                    + usage.get("cache_read_input_tokens", 0)
                    + usage.get("cache_creation_input_tokens", 0)
                )
                awaiting_usage = False
        ts = e.get("timestamp")
        if ts and current not in (None, HUMAN):
            auto_ts.append(ts)
    if pending_resume:
        wakes[RESUME] = wakes.get(RESUME, 0) + 1
    return auto_ts, wakes, tokens
