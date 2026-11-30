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

# Older transcripts carry no origin fields on these, but their text is unmistakable.
_TEXT_STARTERS = (
    ("Another Claude session sent a message", "peer"),
    ("<task-notification>", "task"),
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
    head = text.lstrip()
    # Ride-alongs first: in an older transcript, a meta row inside someone's turn may
    # carry starter-looking text without starting anything.
    if entry.get("isMeta") or head.startswith(_RIDE_ALONG_PREFIXES):
        return None
    for prefix, label in _TEXT_STARTERS:
        if head.startswith(prefix):
            return label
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
    """Walk a transcript's records in order. Returns (auto_runs, wakes, tokens): the
    timestamps inside automated turns, as one list per unbroken run (a run ends where
    a person starts a turn, so bursts built from it never span human work), the count
    of automated turns by label, and the context tokens the first API call of each one
    read."""
    current = None
    runs, run = [], []
    wakes, tokens = {}, 0
    awaiting_usage = False
    # A resume's own records wait here until the next turn says what they were: typed
    # into, they were a person's; followed by an automated turn, they belong to that
    # wake (counted once, as that turn); followed by nothing, the resume is the wake.
    resume_ts = None

    def close_run():
        nonlocal run
        if run:
            runs.append(run)
            run = []

    for e in entries:
        ts = e.get("timestamp")
        starter = turn_starter(e)
        if starter is not None:
            if starter == HUMAN:
                close_run()
                awaiting_usage = False
            else:
                run.extend(resume_ts or [])
                wakes[starter] = wakes.get(starter, 0) + 1
                awaiting_usage = True
            resume_ts = None
            current = starter
        elif _is_resume_hook(e):
            close_run()
            current = RESUME
            resume_ts = []
        if awaiting_usage and e.get("type") == "assistant":
            usage = (e.get("message") or {}).get("usage") or {}
            if usage:
                tokens += (
                    usage.get("input_tokens", 0)
                    + usage.get("cache_read_input_tokens", 0)
                    + usage.get("cache_creation_input_tokens", 0)
                )
                awaiting_usage = False
        if not ts:
            continue
        if current == RESUME:
            resume_ts.append(ts)
        elif current not in (None, HUMAN):
            run.append(ts)
    if resume_ts:
        run.extend(resume_ts)
        wakes[RESUME] = wakes.get(RESUME, 0) + 1
    close_run()
    return runs, wakes, tokens
