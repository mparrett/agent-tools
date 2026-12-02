---
name: find-session
description: >-
  Locate a past Claude Code session by ticket, PR, file, or topic — and report
  where the work actually happened. Use when the user says "find the convo where
  I worked on PROJ-1234", "which session touched <file/repo>", "I lost the chat
  about X", "where did I do the PR for <ticket>", or invokes /find-session. Also
  use when the user supplies a bare session id or UUID prefix — "tail session
  <uuid>", "resume <uuid>", "get context on <uuid>", "what was I doing in
  <uuid>" — since `claude-ls info`/`export`/`resume` already resolve a
  partial id, and when they ask which live agent is handling something. The
  payoff is the key gotcha: sessions are filed under the directory they were
  STARTED in, not where the edits/PR landed — so content search beats guessing
  the project folder. Returns the session file path, its date and starting dir,
  the real work location (repo/PR), and a ready-to-run resume command.
---

# find-session

Find the past Claude Code session where some work happened, given a ticket, PR number, filename, repo, or topic.

## The core gotcha (this is the whole point)

Sessions are stored under `~/.claude/projects/<slug-of-starting-cwd>/<session-id>.jsonl`, where the slug encodes the directory Claude was **launched from**. The work itself often touches a *different* repo. So a session that built a PR in `~/src/project-b/` can be filed under the `project-a` project because that's where the terminal happened to be.

**Therefore: search by content, not by which project folder you'd expect.** Don't conclude a session doesn't exist just because it's missing from the obvious project dir.

## Live agents first

If the question is about something running now or very recently ("which agent is handling X", "the one I was just talking to"), skip the transcript search:

- `claude agents`: Claude Code's own view of its interactive and background sessions. `claude agents --json` prints them for scripts; add `--all` to include finished background sessions.
- `claude-ls agents`: the same list with each agent's start, idle time, checkout, topic and last prompt. `claude-ls agents search <text>` filters it (`--deep` also searches whole transcripts), and `--sort sent` puts the agent you last messaged first.
- `claude-ls who`: live sessions grouped by repo, with pane, branch and files touched.

## Procedure

**If you were handed a session id or prefix, start at step 2.** `claude-ls info <prefix>` resolves a partial id directly, and step 1 is actively wrong here: a content search for a uuid matches every session that merely *mentions* the id — a scratchpad path, another session quoting it — so the session you were given is rarely the top hit.

1. **Search content across all projects.**
   ```bash
   claude-ls search 'PROJ-1234' -C
   ```
   Results are one line per session by default, five sessions at most. `-C` adds a `↳` work-line per session showing **where edits & PRs actually landed** (repo + edit count + PR refs), taken from the session's tool calls rather than its project folder; that line usually answers the question outright. Raise `-n` when the footer reports more sessions than were shown. Narrow with `--since yesterday` / `--until YYYY-MM-DD`, and `-o user` to match only text in user messages. `-p <project>` filters by the folder a session was *started* in, the same thing the gotcha above warns about, so use it only to exclude noise, never to find the target repo's work. `--with-names` shows each session's title.

   Hits inside subagent transcripts are folded into the session that spawned them (`⎇ +N subagents`, or `⎇ in N subagents` when only its subagents matched); `--subagents` lists them separately.

   Search a few terms if one is sparse: the ticket, the repo name, a distinctive file or function. Add a raw backstop if a search comes up empty (it catches hits `claude-ls` filters as noise):
   ```bash
   rg -l 'PROJ-1234' ~/.claude/projects 2>/dev/null
   ```

2. **Confirm the candidate.** The longest session with the most edits in the target repo is almost always the real work; brief mentions show no edits or only a stray PR ref. Get the full picture with:
   ```bash
   claude-ls info <session-id>
   ```
   `info` (alias `summary`) prints a **Worked in / PRs / Branches** block and, when they differ, an explicit `↳ launched from X, but edits landed in Y` line — the exact mismatch that usually hides a session from where you'd expect it. When the work continued across `/clear` or a handoff, `claude-ls lineage <session-id>` shows the chain of sessions.

3. **Report concisely:**
   - Session file path (full `.jsonl` path) and date
   - **Where the work actually happened** (repo / PR / branch) — call out a launched-from-vs-landed-in mismatch explicitly
   - Resume command:
     ```bash
     claude-ls resume <session-id-or-prefix>
     ```
     `resume` resolves a partial id and prints `cd <anchoring dir> && claude -r <id>` (following a removed worktree back to its main repo) for the user to run; `--exec` runs it instead. `claude-ls search <text> -r <#>` does the same for a numbered search result. It refuses when something is already driving the session (a live `claude -r` on that id, or a tmux pane in the target directory running Claude), so you don't double-drive it. `--force` overrides; `--attach` switches to the tmux session running Claude in that directory, when there is exactly one.
   - Note any other sessions that matched but are just passing references.

## Search gotchas

- **The calling session is left out.** Inside Claude Code, `search` skips the session named by `CLAUDE_CODE_SESSION_ID`, since the search command itself just put the query in its transcript. The footer says so; `--include-self` keeps it.
- **Injected context matches almost everything.** Skill names and descriptions, CLAUDE.md text and hook output are written into every transcript, as user-role text, so `-o user` doesn't remove them. Searching for a skill name or a CLAUDE.md phrase matches hundreds of sessions. Search for something only the work itself would contain: a ticket, a function name, an error string.
- **Absence isn't evidence.** Claude Code deletes transcripts older than `cleanupPeriodDays` (settings.json, default 30), and other machines' sessions aren't here.

## claude-ls cheat-sheet

`claude-ls` (at `~/bin/claude-ls`) browses `~/.claude/projects`:

- `search <text>`: sessions containing text. `-C` work-lines and snippets, `-n` count, `-p` project, `--since`/`--until DATE` (YYYY-MM-DD, `today`, `yesterday`, `Nd`), `-o/-x` role filters, `--with-names`, `-r <#>` resume a row, `--subagents`, `--include-self`, `--codex`
- `info <session-id>` (alias `summary`): first/last message, turns, duration, and the Worked-in / PRs / Branches block
- `lineage <session-id>`: ancestors and descendants across `/clear` and handoffs, with compactions and subagents
- `here` / `list`: sessions anchored to the current directory, including its worktrees; `-C DIR` for another directory
- `sessions`: recent sessions with IDs across all projects
- `who`, `agents`: live sessions (see above)
- `export <session-id|path>`: full session as markdown
- `resume <id-or-prefix>`: print the `cd` + `claude -r` commands; `--exec` runs them, `-a` attach, `-f` force, `--pick N` when the id is ambiguous

## Notes

- `rg -M 320 --max-columns-preview '<query>' ~/.claude` is the general raw-grep form across all of `~/.claude` when you want surrounding context, not just a file list.
