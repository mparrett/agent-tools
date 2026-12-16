"""The seam: the only module that knows how to reach claude-ls.

claude-ls is a module of the same agent-tools distribution, imported here, and
the primitives this package needs are re-exported under stable names. Several
are underscore-private in claude-ls; deleting or reshaping one there breaks
this package silently, which is why agent-tools' CLAUDE.md names this file as
a seam to grep before touching them.

Store locations are also resolved here so tests can point every reader at a
synthetic store with environment variables alone.
"""

from __future__ import annotations

import os
from pathlib import Path

import claude_ls as _cl

# Transcript reading
load_raw_entries = _cl.load_raw_entries
is_transcript_stub = _cl.is_transcript_stub
open_transcript = _cl.open_transcript
extract_session_metadata = _cl.extract_session_metadata
SessionMetadata = _cl.SessionMetadata
derive_work_signals = _cl.derive_work_signals
WorkSignals = _cl.WorkSignals
session_chain = _cl.session_chain
session_origin = _cl.session_origin
is_fork = _cl.is_fork
is_wrapper_text = _cl.is_wrapper_text
user_prompt_text = _cl.user_prompt_text
extract_text = _cl._extract_text
tail_entries = _cl._tail_entries
parse_ts = _cl._parse_ts
EDIT_TOOLS = _cl._EDIT_TOOLS
PR_URL_RE = _cl._PR_URL_RE

# Repos and workspaces
repo_root_for = _cl._repo_root_for
canonical_repo_root = _cl._canonical_repo_root
linked_worktree_main = _cl._git_linked_worktree_main

# Stores
list_projects = _cl.list_projects
list_sessions = _cl.list_sessions
file_is_codex = _cl._file_is_codex
entries_are_codex = _cl._entries_are_codex
codex_sessions_dir = _cl.codex_sessions_dir
iter_codex_session_refs = _cl.iter_codex_session_refs
codex_project_key = _cl.codex_project_key
codex_session_meta = _cl._codex_session_meta
live_registry = _cl._live_registry
sessions_registry_dir = _cl._sessions_registry_dir


def projects_dir() -> Path:
    """The Claude Code session store. WORKSTREAM_PROJECTS_DIR overrides it (tests);
    otherwise claude-ls's answer: $CLAUDE_PROJECTS_DIR, else
    $CLAUDE_CONFIG_DIR/projects, else ~/.claude/projects."""
    override = os.environ.get("WORKSTREAM_PROJECTS_DIR")
    return Path(override) if override else _cl.claude_projects_dir()


def hooklog_dir() -> Path:
    """Where hooklog writes; the same variable hooklog itself reads."""
    override = os.environ.get("CLAUDE_HOOK_LOG_DIR")
    return Path(override) if override else Path.home() / "logs" / "claude-hooks"


def weft_bin() -> str:
    return os.environ.get("WORKSTREAM_WEFT_BIN") or "weft"


# The caller session, for `match`/`attach` defaults.
me_session_id = _cl._me_session_id
