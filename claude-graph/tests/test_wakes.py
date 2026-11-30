"""The turn-starter classifier. Row shapes are the ones a real store carries; see
wakes.py for why ride-alongs must not start a turn."""

from claude_graph.wakes import HUMAN, classify, turn_starter


def user(text, **kw):
    return {"type": "user", "message": {"content": text}, **kw}


def tool_result():
    return {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}}


def assistant(ts, read=0):
    return {
        "type": "assistant",
        "timestamp": ts,
        "message": {"content": [], "usage": {"cache_read_input_tokens": read, "input_tokens": 5}},
    }


def test_typed_and_queued_prompts_are_human():
    assert turn_starter(user("hi", origin={"kind": "human"}, promptSource="typed")) == HUMAN
    assert turn_starter(user("hi", turnOrigin="human")) == HUMAN


def test_pulse_relay_counts_as_human():
    row = user("Ok", origin={"kind": "plugin", "name": "pulse", "asUser": True})
    assert turn_starter(row) == HUMAN


def test_automated_starters_take_their_label():
    assert turn_starter(user("<task-notification>", origin={"kind": "task-notification"})) == "task"
    assert turn_starter(user("/loop", isMeta=True, turnOrigin="scheduled")) == "scheduled"
    assert (
        turn_starter(user("msg", isMeta=True, origin={"kind": "peer"}, turnOrigin="peer")) == "peer"
    )
    assert turn_starter(user("x", turnOrigin="sdk", promptSource="sdk")) == "sdk"


def test_ride_alongs_and_tool_results_start_nothing():
    for text in (
        "<local-command-caveat>Caveat: …",
        "<artifact-content-authored-by-others/> The summarized …",
        "<bash-stdout>ok</bash-stdout>",
        "[Request interrupted by user]",
        "Base directory for this skill: /x",
        "This session is being continued from a previous conversation",
    ):
        assert turn_starter(user(text)) is None, text
    assert turn_starter(user("skill body", isMeta=True)) is None
    assert turn_starter(tool_result()) is None


def test_fieldless_prompt_is_left_unmarked():
    # Older transcripts carry no origin fields; a typed `/command` doesn't either.
    assert turn_starter(user("<command-message>review</command-message>")) == HUMAN


def test_a_wake_marks_its_whole_turn_and_counts_its_context():
    entries = [
        user("hi", origin={"kind": "human"}, timestamp="2026-11-28T09:00:00Z"),
        assistant("2026-11-28T09:00:05Z", read=100),
        user(
            "<task-notification>",
            origin={"kind": "task-notification"},
            timestamp="2026-11-28T10:00:00Z",
        ),
        user("<system-reminder>x</system-reminder>", isMeta=True, timestamp="2026-11-28T10:00:00Z"),
        assistant("2026-11-28T10:00:09Z", read=200_000),
        assistant("2026-11-28T10:00:20Z", read=200_000),
    ]
    auto_ts, wakes, tokens = classify(entries)
    assert wakes == {"task": 1}
    assert tokens == 200_005  # only the wake's first API call
    assert auto_ts == [
        "2026-11-28T10:00:00Z",
        "2026-11-28T10:00:00Z",
        "2026-11-28T10:00:09Z",
        "2026-11-28T10:00:20Z",
    ]


def resume(ts):
    return {
        "type": "attachment",
        "timestamp": ts,
        "attachment": {
            "type": "hook_success",
            "hookName": "SessionStart:resume",
            "hookEvent": "SessionStart",
        },
    }


def test_a_resume_nobody_types_into_is_a_wake():
    auto_ts, wakes, _ = classify([resume("2026-11-29T23:30:41Z")])
    assert wakes == {"resume": 1}
    assert auto_ts == ["2026-11-29T23:30:41Z"]


def test_resuming_to_type_is_not_a_wake():
    entries = [
        resume("2026-11-29T08:00:00Z"),
        user("hi", origin={"kind": "human"}, timestamp="2026-11-29T08:00:30Z"),
    ]
    _, wakes, _ = classify(entries)
    assert wakes == {}
