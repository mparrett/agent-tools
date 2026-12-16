# transcript-archive

Shrink Claude Code's transcript store without losing anything. Each archived
transcript is zstd-compressed into an archive dir, checked against its sha256,
and replaced by a small **stub** at the same path, so Claude Code's `/resume`
and session picker still find it. `restore` puts the original back byte for
byte.

Two reasons to run it:

- **Size.** Tools that read whole transcripts (title lookups, search, usage
  tallies) slow down badly once transcripts reach a hundred MB or more.
- **Claude Code's cleanup.** Claude Code deletes transcripts older than
  `cleanupPeriodDays` (30 days by default). The archive dir is outside its
  reach, so archiving ahead of the cleanup keeps every session.

The stub and archive format is in [FORMAT.md](FORMAT.md). `claude-ls`
(with `claude-graph` and `workstream`), `claude-reel` and `usage-viz` read stubs
through to their archives, so their counts and search match the pre-archive
store. Other tools see a stub as a short, valid transcript.

## Requirements

Python 3.11+ (stdlib only) and the `zstd` command-line tool
(`brew install zstd`, `apt install zstd`). It installs with the other tools,
together with `transcript_stubs`, the reading module it shares with them.

## Usage

```sh
transcript-archive                      # dry run: transcripts over 100M, idle 7+ days
transcript-archive --older-than         # dry run, age mode: see below
transcript-archive --older-than --apply # archive them
transcript-archive list                 # what is archived, from the manifest
transcript-archive restore <sid>        # put a session (and its subagents) back
transcript-archive restamp [--apply]    # date stubs from older versions by their last message
```

Without `--apply` nothing is written. Session id prefixes as arguments limit a
run to those sessions; put them before `--older-than`, which otherwise takes the
next word as its value.

**Size mode** (the default) archives transcripts over `--min-size` (100M)
untouched for `--idle-days` (7).

**Age mode** (`--older-than [auto|DAYS]`) archives every transcript not modified
in DAYS, any size. With no value, or `auto`, DAYS comes from Claude Code's
`cleanupPeriodDays`, the shortest of `settings.json`, `settings.local.json` and
the managed settings: 15 days or 20% ahead of it, whichever is more, and never
under half of it. A change to the setting then needs no change to the schedule.

Either way it skips a session that a running process names on its command line
(`claude --resume <sid>`), and stubs from earlier runs.

Subagent transcripts (`<project>/<sid>/subagents/agent-*.jsonl`) are archived
the same way, under their session's folder.

## Directories

| What | From |
|---|---|
| Transcripts | `--projects-dir`, `$CLAUDE_PROJECTS_DIR`, `$CLAUDE_CONFIG_DIR/projects`, `~/.claude/projects` |
| Archive | `--archive-dir`, `$CLAUDE_TRANSCRIPT_ARCHIVE_DIR`, `$CLAUDE_CONFIG_DIR/transcript-archive`, `~/.claude/transcript-archive` |
| Settings | `$CLAUDE_CONFIG_DIR`, `~/.claude` |

## Running it daily

On macOS, [examples/transcript-archive.plist](examples/transcript-archive.plist)
is a LaunchAgent template: fill in the two placeholders and load it as its
header comment says. With cron:

```cron
15 3 * * * PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin /path/to/agent-tools/bin/transcript-archive --older-than --apply >> "$HOME/.cache/transcript-archive.log" 2>&1
```

Back up the archive dir with whatever you already use. After archiving, it is
the only full copy of those transcripts.
