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
    runs, wakes, tokens = classify(entries)
    assert wakes == {"task": 1}
    assert tokens == 200_005  # only the wake's first API call
    assert runs[0] == [
        "2026-11-28T10:00:00Z",
        "2026-11-28T10:00:00Z",
        "2026-11-28T10:00:09Z",
        "2026-11-28T10:00:20Z",
    ]
    assert len(runs) == 1


def test_human_turns_split_automated_runs():
    # /loop every 20 min with a person typing between: the automated timestamps are
    # never 30 min apart, so one list would make one burst over the human turns.
    loop = lambda ts: user("/loop", isMeta=True, turnOrigin="scheduled", timestamp=ts)  # noqa: E731
    human = lambda ts: user("hi", origin={"kind": "human"}, timestamp=ts)  # noqa: E731
    entries = [
        loop("2026-11-28T09:00:00Z"),
        human("2026-11-28T09:10:00Z"),
        loop("2026-11-28T09:20:00Z"),
        human("2026-11-28T09:30:00Z"),
        loop("2026-11-28T09:40:00Z"),
    ]
    runs, wakes, _ = classify(entries)
    assert wakes == {"scheduled": 3}
    assert runs == [["2026-11-28T09:00:00Z"], ["2026-11-28T09:20:00Z"], ["2026-11-28T09:40:00Z"]]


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
    runs, wakes, _ = classify([resume("2026-11-29T23:30:41Z")])
    assert wakes == {"resume": 1}
    assert runs == [["2026-11-29T23:30:41Z"]]


def test_resuming_to_type_is_not_a_wake():
    entries = [
        resume("2026-11-29T08:00:00Z"),
        user("hi", origin={"kind": "human"}, timestamp="2026-11-29T08:00:30Z"),
    ]
    runs, wakes, _ = classify(entries)
    assert wakes == {}
    assert runs == []  # the resume's own records were a person's, so no stripe


def test_a_resume_then_an_automated_turn_is_one_wake():
    entries = [
        resume("2026-11-29T08:00:00Z"),
        user(
            "<task-notification>",
            origin={"kind": "task-notification"},
            timestamp="2026-11-29T08:00:05Z",
        ),
    ]
    runs, wakes, _ = classify(entries)
    assert wakes == {"task": 1}
    assert runs == [["2026-11-29T08:00:00Z", "2026-11-29T08:00:05Z"]]


def test_fieldless_peer_and_task_rows_are_recognised_by_their_text():
    # Transcripts older than the origin fields still say what these are.
    peer = user("Another Claude session sent a message: <cross-session-message …")
    assert turn_starter(peer) == "peer"
    assert turn_starter(user("<task-notification> <task-id>b1</task-id>")) == "task"


def test_a_meta_row_inside_a_turn_starts_nothing_even_with_starter_text():
    assert turn_starter(user("<task-notification> <task-id>b1</task-id>", isMeta=True)) is None
