"""The seam.

claude-graph builds on claude-ls's transcript→work-signal parsing rather than
reimplementing it (a second copy is exactly the divergence we keep fixing). claude-ls
is a module of the same agent-tools distribution, so it is imported here, and the
primitives claude-graph needs are re-exported under stable names.

This is the ONLY file that knows how to reach claude-ls. If the parsing layer is ever
extracted into a shared core, only this module changes.
"""

from pathlib import Path

import claude_ls as _cl

# Re-exported primitives (names mirror claude-ls). The leading-underscore claude-ls
# names are internal there but are our public surface here.
WorkSignals = _cl.WorkSignals
derive_work_signals = _cl.derive_work_signals
canonical_repo_root = _cl._canonical_repo_root
repo_root_for = _cl._repo_root_for
list_projects = _cl.list_projects
list_sessions = _cl.list_sessions
extract_session_metadata = _cl.extract_session_metadata
parse_activity_window = _cl.parse_activity_window
# The wrapper-tag vocabulary lives in claude-ls so there's one copy to keep true.
is_wrapper_text = _cl.is_wrapper_text


def projects_dir() -> Path:
    """The Claude Code session store — claude-ls's default base: $CLAUDE_PROJECTS_DIR,
    else $CLAUDE_CONFIG_DIR/projects, else `~/.claude/projects`."""
    return _cl.claude_projects_dir()


def iter_session_files():
    """Every top-level session transcript across all projects (newest-first per
    project). Subagent transcripts live in subdirs and are excluded."""
    for project in list_projects(str(projects_dir())):
        yield from list_sessions(project)
