# claude-ls

CLI viewer, search, and resume tool for Claude Code session logs.

`claude-ls` is a self-contained script with inline `uv` dependencies.

## Quick start

```sh
claude-ls last                   # last assistant response (auto-detects project)
claude-ls last --json             # same, as JSON (last_text + recent messages)
claude-ls last --cwd ~/p/foo      # resolve another directory's session, not the CWD
claude-ls list                   # recent sessions started in this dir (`here -n 5`)
claude-ls messages               # recent messages from the latest of them
claude-ls browse                 # interactive browser
```

`last --json` (optionally with `--cwd <path>`) is the scripting surface for fleet
tooling: hand it a directory, get back that session's resting state — `session_id`,
`project`, the real `cwd` and `git_branch` (read from the transcript), `mtime`, and
`last_text` plus a `messages` array. `messages` holds the recent messages of the
selected `--role` (default `assistant`), so it is assistant-only unless you pass
`--role all`; `last_text` is always the last assistant turn.

## Search

```sh
claude-ls search "query"         # find sessions containing text
claude-ls search "bug" -C        # show matching context
claude-ls search "bug" -r 1      # resume the 1st result (or -r <id-substring>)
claude-ls search "bug" --with-names       # add each session's name
claude-ls messages -c chess      # find sessions by project/session name
```

Results are numbered, so after a search you can up-arrow, append `-r <#>`, and
resume that row — or pass a session-id substring. It hands off to `claude -r`
with the same double-drive check as `resume`; add `-f`/`--force` to skip that
check and resume anyway.

`--with-names` puts each session's name, trimmed to 30 characters, between the
project and the snippet: its `/rename` title, else Claude Code's own title. It
reads the end of each shown transcript, so it is off by default and plain search
costs what it did.

Hits inside subagent transcripts fold into the session that spawned them, so one
session with twenty matching subagents is one row, not twenty-one. The row is
marked `⎇ +N subagents` when the session matched too, or `⎇ in N subagents` when
only its subagents did. `-r` resumes the session, by row number or by a folded
agent's id. `--subagents` lists each transcript as its own row instead, marked
`⎇ subagent of <id>`; `lineage agent-<id>` shows where one sits.

`resume` refuses when something is already driving the session: a live
`claude -r <id>` on that exact id, or a tmux pane whose working directory is the
resume target and whose process tree holds a running Claude. Matching is on cwd
and process, never on session name, so a `foo-chained` session next to `foo` no
longer blocks and an idle same-named session no longer looks busy. If nothing is
observably running but the transcript was written in the last few minutes, it
cautions and proceeds — a transcript is equally warm right after you quit.

## Other modes

- `info <id>` — the session card: project (the cwd the transcript recorded), when, duration, the model answering now (and the one the session started on, if it switched), compactions, where it sits among the sessions its pane was `/clear`ed through, work signals, first/last message, and ready-to-run follow-ups (`show` and `summary` are aliases)
- `sessions` / `get <id>` — inspect specific sessions
- `lineage <id>` — the session's family as a tree: its ancestors, then everything descended from it or them. Links are `/clear` (`↺ cleared`, including a root in another project folder or no longer on disk), handoffs (`✉ handoff`: the next session read the doc's `**Session ID:**` header, or Read a handoff file the earlier one wrote), and mentions (`↪ mentioned`: an interactive prompt like "last session was 1a2b3c4d" naming an earlier session). Each session shows its span, cwd @ branch, first prompt and compactions, with its subagents nested under it (8 per level; `--all-subagents`, `--no-subagents`). Each compaction sits among the subagents by time (`⟳ auto compaction 10-17 00:06 · 364k → 21k`), so you can see which context a subagent ran in; subagents past the cap fold where they ran (`… 10 more subagents`), between the compactions around them. `--compactions summary` gives the earlier layout instead: compaction times on the session's summary line, and one fold at the end. The walk goes up, then down, never back up, so a session that mentions two unrelated ones doesn't merge their families. A subagent seeds it too, by the `agent-<id>` that `search` lists or by its path: the tree is its session's, with the subagent marked `◀ seed` and never hidden by the cap. A continued session keeps copies of its predecessor's subagents under the same ids; the copy under the earliest session is the seed, and the others are named so a path can pick one. `--json` emits the nodes and edges (each compaction as `timestamp`, `trigger`, `tokens_before`, `tokens_after`); `--limit` caps it at 50 sessions. Compaction is an annotation, not a link: it never starts a new transcript.
- `get` vs `export` — `get` prints raw message text for piping (no header, no metadata); `export` renders a markdown document (frontmatter table, structure). Reach for `get` in a pipeline, `export` when a human or a doc will read it. `export` follows a session's slug-mates and its pane's `/clear` lineage, concatenating them oldest first with a boundary between files; `--no-follow` exports the one file. `--subagents` splices each subagent's transcript in, blockquoted, right after the call or skill launch that spawned it (nested subagents quote one level deeper; one with no launch record goes in by start time)

- `here` (alias `find`) — sessions anchored to the current dir; from a git worktree it also surfaces ones started in the source repo (`--deep` also scans for sessions that did work here but launched elsewhere). A session that was `/clear`ed from another shows `↺ cleared from <id>` under its topic, as does `sessions`
- `pending` — sessions waiting on user input or a permission prompt; `pending --json` includes each session's real `cwd` and `git_branch` (read from the transcript), so callers can join a waiting session to a process by path, and the full `session_id` (the listing abbreviates it for display, the JSON does not — it is a join key)
- `activity` — recent session activity
- `agents` — Claude Code's agent list with start, idle, your last message, checkout and gist; search, sort and filter it (see [Agents](#agents-which-one-was-i-talking-to))
- `direct` — what you typed to each agent since a given time, and what it answered (see [Direct](#direct-what-did-i-say-to-the-others))
- `who` — the live fleet, grouped by repo: tmux pane, checkout @ branch, taken from where the session's edits land rather than where it launched (a session started in the main checkout and working in a worktree shows the worktree; two live sessions editing one checkout are marked `!`), busy/idle status, model, topic, last prompt, files touched. From inside a session, `who --me` shows that session and its repo-mates, resolved from `CLAUDE_CODE_SESSION_ID` (or the process ancestry). `who --json` is the form a hook consumes. Reads Claude Code's own `~/.claude/sessions/<pid>.json` registry, so nothing has to be posted and nothing goes stale. A pane that has been `/clear`ed shows `cleared from <id> · N sessions in this pane`
- `resume` — print the `cd` into a session's anchoring dir and the `claude -r` that resumes it, for your shell to run (`--exec` runs them itself, but under `uv` the `cd` can't move your shell). When the id you pass matches several sessions (e.g. a short partial id that's a substring of more than one), it lists the candidates by directory and mtime; choose one with `resume <id> --pick <n>`. When the id names a session that was `/clear`ed and its pane now runs a later session, `resume` refuses and points at the pane and the later id (`--attach` jumps there, `--force` resumes the old transcript anyway)

### `-n` means rows

`-n` is the count of *rows this command lists* — sessions, results, matches — on
`list`, `messages`, `sessions`, `search`, `browse`, `here` and `pending`. Commands that count
something else spell it out: `last --turns`, `get --tail`. `resume` prints by
default and takes `--exec` to run; `--dry-run`, once its print flag (and before
that `-n`, which read as a count and silently consumed nothing), is still accepted.

### `--sort` picks which timestamp

`sessions`, `here`, `list` and `messages --contains` order newest-first by the last message in
the transcript. They used to order by file mtime, which is not when the
conversation last moved: sidecar records get appended to finished transcripts, so
a file can be touched long after its final turn. Of the 12 most-recently-touched
transcripts in one real store, 8 had drifted from their last message and 4 by more
than a day (measured 2026-09-18) — enough to float a two-day-stale conversation to
the top of a listing that claims to be newest-first.

- `--sort active` (default) — the last message in the transcript
- `--sort touched` — file mtime, what every release before this one used
- `--sort created` — the first message

The time column follows the key, so the value you sorted on is the one you see.
`active` and `created` read the transcript — the last (or first) record that is a
turn someone took, which skips the sidecar records on the Claude side and the
`token_count` / `task_complete` lifecycle events a Codex rollout ends with.

Ranking the whole store stays cheap because a message can't predate the file
holding it: candidates are walked newest-mtime-first and the walk stops once the
next mtime can't beat the worst row already in the top N. Listing the 10 newest of
833 transcripts opened 28 of them (measured 2026-09-18).

The same order decides which session a command opens when you name none. `last`,
`get`, `export` and `browse` used to take whichever file was written to last, so
they could open a different session than the one at the top of `sessions`.

### What a row calls a session

The topic column is the first thing the human typed. Two things are not that, and
both used to win it:

- **The slug.** Claude Code names a session with a generated phrase
  (`moonlit-cooking-avalanche`), and the listing preferred it — 27 of 852 rows in a
  real store showed one while the prompt underneath it was available (2026-09-19).
  It is now the fallback for a session nobody typed into, which is what `who` has
  always done.
- **A placeholder.** A pasted image is written as `[Image: source: <path>]`, and a
  message that is nothing but one bracketed stand-in is not prose. It still counts
  as a turn; it just can't be the topic.

## Agents: which one was I talking to?

`claude-ls agents` is Claude Code's own `claude agents` list, finished background
agents included, with what that list leaves out: when each started, when its
transcript last moved, when **you** last sent it a message, the checkout it works
in, its topic, your last real ask (replies like "yes" or "3" are skipped), and for
background jobs the gist from their `state.json`. `agents --help` has the same guide
in short.

```
claude-ls agents --sort sent                 who was I just talking to?
claude-ls agents search billing              which agent was on the billing work?
claude-ls agents search 'acme#48' --deep     ...mentioned it anywhere at all
claude-ls agents --state blocked             who's waiting on me?
claude-ls agents -p webapp --sort start      this project's agents, newest first
claude-ls resume <id>                        then pick one back up
```

- **Sort** — `--sort active` (default: live agents first, then by the last message,
  the session's or a subagent's; not the transcript's last write, which keeps moving
  after a session goes quiet), `sent` (by your last message: the one to reach
  for after backgrounding an agent mid-conversation), `start` (newest first);
  `--reverse` flips any of them.
- **Filter** — `--state` takes working, blocked, done, stopped, or an interactive
  session's busy, idle, shell; repeat it or comma-separate. `-p/--project` matches
  the repo name or the directory. `--active` leaves out finished background agents.
- **Search** — `agents search <text>` matches the id prefix, repo, worktree,
  branch, name, topic, last ask, gist and directory, case-insensitively, and a `⌕`
  line says which field matched. `--deep` also searches each whole transcript
  (prompts, replies, tool output) in one `rg` pass and quotes the hit; expect more
  noise, since tool output counts. Search reads transcripts rather than
  `claude logs`, which is raw terminal repaint and exists only for live agents.
- **Output** — the list stops at one screenful (`… N more; --all shows them`);
  `--json` prints every agent. Filter, sort and output flags combine, and go before
  or after `search`.

### `agents check`: what needs tidying

`claude-ls agents check` looks at live sessions only and reports three kinds:

- **Twins:** two live sessions whose transcripts share message uuids. A fork or a
  second resume copies its history, uuids included, so both sessions can act on the
  same work. Each later session is named once, with the oldest in its group.
- **Stale names:** a session whose name carries an earlier date (`2026-11-25` or
  `11-25`) and that you messaged today. It carried yesterday's work into today
  under yesterday's name.
- **Idle ticket holders:** a session not working, with a ticket key (`ABC-123`) in
  its name, branch, worktree or topic, that you haven't messaged for
  `--idle-hours` (default 2). Idle is measured from your last message: a finished
  agent's transcript is still written long after its last turn. Branches and
  worktrees match in any case; a name or topic needs the key in uppercase, so
  `utf-8` or `gpt-4` in a prompt isn't taken for a ticket.

`-p` narrows to one project and `--json` prints the findings. Run it at the start
of the day and at check-ins.

## Direct: what did I say to the others?

When one session hands out work to others, it hears only what they report back. A
message you type straight to one of them changes the plan without the coordinator
knowing. `claude-ls direct` lists those messages, with each agent's answer:

```
claude-ls direct                           every agent, the last 12 hours
claude-ls direct --since 2h
claude-ls direct --since 2026-01-15T09:30 --json
claude-ls direct 1a2b3c4d billing --full   these agents only, text uncut
```

- **Color** — `--session-colors` heads each session with a bar in the color you gave
  it with `/color`, or one picked from its id. Without it every header is one color.
  Piped output is plain either way.
- **Answer** — `‹` is the agent's last prose before your next message, or before
  another session's message starts a new turn. It can still be a progress line while
  the agent works. When your first message in the
  list is a bare "yes" or "2", `?` shows what the agent had just said. `--json`
  carries that as `context` on every such message.
- **Mid-turn messages count.** One sent while the agent is working is stored as a
  `queued_command` attachment, not a user record.
- **`(launch)`** marks a background agent's first prompt. `claude --bg "..."` run by
  another agent is recorded exactly like one you typed, so treat it as unattributed.
  A prompt given to `claude --bg --resume` has the same problem and no mark.
- **Left out** — messages from other agents, `claude -p` prompts, slash commands, `!` commands, and the
  session running the command (`--include-self` adds it). Claude sessions only, not
  Codex.
- **Forks** — a forked session's transcript opens with a copy of its parent's, so a
  message found in both is listed once, under the parent. Which one is the parent
  comes from the hook log, then file creation time; on Linux without the hook log it
  is a guess.
- **Window** — `--since` takes `30m`, `12h`, `2d`, `today`, `yesterday`, a date or a
  local date and time. `-p` narrows by the directory the session worked in.

## Lineage across `/clear`

`/clear` keeps the process, the tmux pane, and the registry entry; it mints a new
session id and starts a new transcript, and the old one stays on disk. Every
record written after that carries `session_id`, the session the process was
first started as, beside `sessionId`, the current one. It is a root pointer: a
pane cleared three times has three transcripts all naming the first. `info`,
`here`, `sessions`, `who`, and `resume` read it, so a pane's history reads as one
stream rather than unrelated sessions, and `export` concatenates the chain into one
document.

Two facts shape how it is read. The pointer is taken from the transcript's head,
because a session later resumed with `claude -r` in a fresh process appends
records without the field. And retention deletes roots before their
descendants, so a chain is gathered by shared origin, never walked from its
root; the card says "root transcript gone" when that has happened. Transcripts
from builds that predate the field simply have no lineage.

## Who else is here: the SessionStart hook

Several sessions in one repo is normal (launch from the main checkout, spawn
worktrees), and the cost is rarely clobbering. It is confusion: a question meant
for one stream lands in another, and the two duplicate or derail, because a
session has no idea its siblings exist. `session_mates.py` fixes that at the
source. Registered for `SessionStart`, it runs `claude-ls who` for the session's
repo and prints the other live sessions into the new context: pane, status,
checkout @ branch, model, topic, last prompt, files touched, and one line asking
the session to say so before acting on a request that looks like another
stream's. A session with no repo-mates gets nothing, so the common case costs
zero tokens; a three-session repo cost about 190 tokens when measured on
2026-09-05.

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "startup|resume|clear|compact|fork",
        "hooks": [
          { "type": "command", "command": "/ABSOLUTE/PATH/TO/claude-ls/session_mates.py", "args": [], "timeout": 15 }
        ]
      }
    ]
  }
}
```

All five sources, because each hands the model a context that has never seen
the fleet; `fork` covers `/branch`, `/fork`, and `--fork-session`. The empty
`args` selects exec form, so an install path with spaces is passed to the hook
whole instead of being split by a shell. The hook finds `claude-ls` on PATH or
beside itself, always exits 0,
and sends any failure to stderr, which Claude Code does not add to context. The
block is a snapshot from session start; it says so, stamped with the time it ran,
and points at `claude-ls who` for the current view. `who`'s own text output opens
with the same stamp, because an agent that runs it reads the result back from
context long after it was true.

Run `--help` or `<command> --help` for full options.
