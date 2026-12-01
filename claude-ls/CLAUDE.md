# claude-ls

## Transcript formats

`claude-ls` reads two on-disk formats. Claude sessions live under
`~/.claude/projects`; OpenAI Codex CLI rollouts under `~/.codex/sessions`. A format
sniff (`_file_is_codex` / `_entries_are_codex`, exploiting disjoint type
vocabularies) dispatches four entry points to `_codex_*` counterparts that
normalize into the same types, so modes don't branch.

`sessions --codex` (or `CLAUDE_LS_CODEX=1`) lists rollouts alongside Claude
sessions, grouped by the cwd in their `session_meta` header — encoded to the same
slug the Claude store uses, so one repo worked in both agents is one project.
Subagent threads are excluded, as on the Claude side. Off by default: mixing two
agents' sessions isn't always wanted, and `resume` is Claude-only.

Resolution is *not* opt-in the way listing is: `summary`/`get`/`last -s` take a
rollout's id, because an id typed by hand is unambiguous intent. `resume` resolves
rollouts too, then refuses them by name — `claude -r` only speaks Claude's store.

`search --codex` scans rollouts too, opt-in on the same flag and env var as
listing. It hands `rg` the rollout store as one more directory, then does the
per-file work on the hits: a rollout records its project inside the file, so the
project key and the subagent flag each cost a bounded head-read, and the tuple
carries a synthetic project path holding the key.

Narrow first, then read: the first cut enumerated every rollout up front via
`iter_codex_session_refs`, which quietly inherited that function's `per_project=20`
listing cap and made **35% of a real store unsearchable**. A listing cap is
meaningless for a search, and no test saw it.

What that shape costs is a second caller asking "is this file a session, and whose
project is it?" — so both routes go through **`codex_project_key`**. Two copies of
that predicate would drift the day Codex adds a `thread_source` worth excluding:
listing would filter, search wouldn't, and nothing would fail.

## Archived transcripts (stubs)

The format is specified in `transcript-archive/FORMAT.md`, and the reading code
is `transcript-archive/transcript_stubs.py`, shared with claude-reel and
usage-viz and loaded by path from the same checkout; claude-ls's
`open_transcript`, `is_transcript_stub` and friends are aliases into it. This
section is how claude-ls applies it. A local tool may replace an old or large transcript with a small **stub** at the
same path. The stub keeps the original's head and latest metadata records, then a
record with a top-level `transcriptArchive` object pointing at a zstd copy of the
original, then an isMeta note. A resumed session appends below that. The archiver
stamps the marker and the note with the original's last-message time, so dating
and sort order need nothing from the readers.

Counting and content do. The rule:

- **Whole-file reads go through `open_transcript()`.** It yields the archive, then
  whatever the stub gained after the marker, dropping the marker and the note.
  That's the original plus anything appended since, so turns, tokens, PRs and
  work signals match the pre-archive file. claude-graph and workstream get this
  through their seams.
- **Head-only reads pass `through_archive=False`.** The stub's head is the
  original head, and opening the archive there would decompress once per listing
  row. The codex sniff, head facts, session header, slug and edited-paths probe
  all do this. A new head reader that forgets is still correct, just slow.
- **Seek-based reads use plain `open()`.** The tail scans and last-message time
  read the stub, which is what the archiver's restamp is for.

Stub detection tests the key in a leading record, not a substring or the file
size: a transcript can mention `transcriptArchive` in prose, and a resumed stub
grows. If the recorded archive path is gone, the lookup tries the mirror under
the archive dir, and picks among re-archives (`<sid>.<epoch>.jsonl.zst`) by the
recorded sha256. That hashes whole archives, which is why the lookup is cached
per (path, mtime, size).

Content search hands `rg` each project's archive folder with `--search-zip` and
maps a hit back to its stub. Archives get their own pass with `-c`, not the
store's `-l`: with `-l`, rg stops reading at the first match, the zstd process
feeding it dies of a broken pipe, and across several files rg drops most of
those hits while warning that they "could not be searched". `-c` reads each
stream to the end. `_settle_archive_errors` still turns any archive-only failure
(no `zstd` binary, a corrupt file) into a warning rather than a failed search.

Directories: `CLAUDE_PROJECTS_DIR`, then `$CLAUDE_CONFIG_DIR/projects`, then
`~/.claude/projects`, with `--base-dir` above all three. The archive dir follows
the same chain: `CLAUDE_TRANSCRIPT_ARCHIVE_DIR`, then
`$CLAUDE_CONFIG_DIR/transcript-archive`, then `~/.claude/transcript-archive`.
The archiving tool uses the same names.

Not covered yet: a session whose stub was deleted, leaving only the archive (and
its manifest entry), isn't listed; and Codex `.jsonl.zst` rollouts aren't
discovered, though `open_transcript` reads them.
