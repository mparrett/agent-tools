# Archived transcripts: the stub and archive format

An optional convention for shrinking Claude Code transcripts without losing them.
An archiver moves a transcript's full content into a zstd archive and leaves a
small **stub** at the original path. Claude Code still finds the session there
(`/resume`, the session picker, its own cleanup), and readers that know this
format read the stub through to the archive, so counts and search come out as
they did before archiving.

Nothing here is required. A store with no stubs is an ordinary store, and a
reader that doesn't know the format sees a stub as a short, valid transcript.

Readers in this repo that follow it: `claude-ls` (and `claude-graph` and
`workstream` through it) and `claude-reel`, through one shared implementation,
`transcript-archive/transcript_stubs.py`. `usage-viz` takes a shortcut that
suits only an id-deduplicating tally: it reads every stub and every archive
under the archive dir, re-archives included, and counts each message id once.

## Directories

| What | Resolved from, first match wins |
|---|---|
| Transcript store | `$CLAUDE_PROJECTS_DIR`, `$CLAUDE_CONFIG_DIR/projects`, `~/.claude/projects` |
| Archive dir | `$CLAUDE_TRANSCRIPT_ARCHIVE_DIR`, `$CLAUDE_CONFIG_DIR/transcript-archive`, `~/.claude/transcript-archive` |

Archiver and readers resolve the same names in the same order. Keep the archive
dir outside the transcript store: Claude Code's cleanup only deletes under the
store, so the archive outlives it.

## Archive layout

The archive dir mirrors the store. A transcript at `<store>/<rel>.jsonl` is
archived to `<archive>/<rel>.jsonl.zst`:

```
<archive>/
  manifest.jsonl                               one record per archive or restore
  <project-key>/<sid>.jsonl.zst                a session
  <project-key>/<sid>/subagents/agent-<id>.jsonl.zst
  <project-key>/<sid>.<epoch>.jsonl.zst        a re-archive (see below)
  <project-key>/<sid>.stub-<epoch>.jsonl       a stub saved by a restore
```

- Each `.jsonl.zst` is the original transcript, byte for byte, as one zstd frame
  or several. Its sha256 is the uncompressed original's.
- **Re-archive:** a transcript archived, restored and archived again doesn't
  overwrite the first archive. The second goes to `<stem>.<epoch>.jsonl.zst`,
  `<epoch>` being integer Unix seconds at archive time.
- **Saved stub:** when a restore carries over records that a resumed session
  appended to the stub, the stub is first copied to `<stem>.stub-<epoch>.jsonl`.
  It isn't an archive.
- `manifest.jsonl` is append-only. An `archive` record carries `action`, `sid`
  (file stem), `transcript` (absolute path) and every `transcriptArchive` field
  below. A `restore` record carries `action`, `sid`, `transcript`,
  `restoredAt` and `carriedOver` (records appended since archiving). The latest
  record for a path is its state, which lets a restore work after Claude Code's
  cleanup has deleted the stub.

## The stub

A stub is a JSONL transcript at the original path, keeping the original mtime.
Its records, in order:

1. **Head:** the original's records without a `uuid` that come before the first
   prompt, such as `mode` and `file-history-snapshot`. Optional.
2. **First prompt:** the original's first user record that isn't `isMeta` and
   whose content is all text, with `parentUuid` set to null. Optional.
3. **Marker:** a `system` record that carries the archive details:

   ```json
   {"type":"system","subtype":"informational","level":"notice","isMeta":false,
    "uuid":"…","parentUuid":"<first prompt uuid or null>","sessionId":"…",
    "timestamp":"<lastMessageAt>","content":"Transcript archived …",
    "transcriptArchive":{…}}
   ```

4. **Note:** a `user` record with `isMeta: true`, child of the marker, telling a
   resumed session's model that its history was archived.
5. **Metadata:** the last record of each session-metadata type (`ai-title`,
   `custom-title`, `last-prompt`, `agent-name`, …) and the last `pr-link` per PR.
   `last-prompt.leafUuid` points at the note, so a resume lands at the stub's
   end.
6. **Appended:** whatever a session resumed after archiving writes.

The marker and note copy `sessionId`, `cwd`, `version`, `gitBranch`, `isSidechain`
and, in a subagent's stub, `agentId` from the first prompt. Both carry the
original's last-message time as `timestamp`, so a reader that dates a session by
its last record dates the stub correctly; the archive time is only inside
`transcriptArchive`.

Nothing in a stub fakes model output or a tool call: an orphan `tool_result` is
an API error on resume, and a fake assistant turn would show up in usage tallies.

### `transcriptArchive`

| Field | Type | Meaning |
|---|---|---|
| `path` | string | Absolute path of the archive, as written |
| `sha256` | hex string | sha256 of the uncompressed original |
| `origBytes` | int | Size of the original |
| `origLines` | int | Records (lines) in the original |
| `origMtime` | float | The original's mtime, Unix seconds |
| `archivedAt` | string | Archive time, ISO 8601 UTC, `…T12:34:56.789Z` |
| `archivedBytes` | int | Size of the archive |
| `firstMessageAt` | string | First user/assistant record's `timestamp`, not counting `isMeta`. Absent when there is none |
| `lastMessageAt` | string | Last such `timestamp`. Absent when there is none |

Readers ignore fields they don't know; new fields are added, never repurposed.

## Reading

**Detection.** A transcript is a stub when one of its records has a top-level
`transcriptArchive` object. The key appearing in some message's text doesn't
count. The marker is the first or second record carrying a `uuid` (after the
optional first prompt), so a reader can stop looking there, and an archiver keeps
it within the first 4 MiB. Don't use file size: a resumed stub grows.

**Finding the archive.** Use `transcriptArchive.path` if the file exists.
Otherwise look where the archive mirrors the stub: `<archive>/<rel>.jsonl.zst`
plus any `<stem>.<epoch>.jsonl.zst` beside it. With more than one candidate,
take the one whose content hashes to `sha256`; if none does, the exact mirror
path, else the newest. No candidate means the archive is missing: read the stub
alone, and say so once.

**Whole-file reads** (counting turns or tokens, search, export) read through:
the archive's lines, then the stub's lines after the marker, skipping the note
right after it. That is the original plus whatever was appended since, so totals
match the pre-archive file.

**Head and tail reads** stay on the stub. Its head is the original's head, and
its marker and note carry the original's last-message time, so titles, first
prompt and session dates need no decompression.

## Restoring

Restoring decompresses the archive, checks its sha256 and puts it back at the
path. Records appended to the stub since archiving are carried over after the
original, starting from the marker so their parent chain holds. The archive is
kept.
