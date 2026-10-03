# Classroom archives — M7G

## User workflow

The **课堂存档 · 保存与继续** panel saves a complete-recording transcript, its current
optional Chinese translation, and its current optional excerpts/course references.
Saving is explicit. Provisional caption windows are never silently stitched into a
lecture or automatically archived. The capture summary shows which results exist;
the two checkboxes let the user leave translation or excerpts out of a new archive.
Final automatic translations can be included as well as manual translations.

A saved archive can be searched by title/course name, opened after refresh, exported
as a complete JSON record, renamed, or deleted after an in-app confirmation. Lists
show 20 entries per page. Search is a literal substring query (including `%` and
`_`); SQLite provides ASCII case-insensitivity, with other characters matched as
written. List queries read only summary columns, not every transcript payload.

**恢复到工作区** restores the original transcript and available saved translation/
excerpts. It is allowed only when the recorder is idle or in its error state.
The user must finish, download if needed, and clear an existing recording first.
Restoration makes the usual translation and excerpt controls available; saving
further results creates a new archive. Rename changes only the archive title.

Audio bytes, provisional caption history and provisional translation history are
not included in archive JSON. Original audio can now be explicitly saved as a
separate local attachment (M4G below), or downloaded separately. Restoring an archive
automatically loads a saved attachment and verifies its bytes; without an attachment,
the user can reattach the original file manually. Retranscription stays disabled. Source audio filename/size/SHA256, model metadata, captured
course version, original timestamps, and timestamp-recovery audit output remain in
the saved transcript. ASR errors, translation errors and incomplete excerpt coverage
remain possible; archive validation does not certify meaning or recording accuracy.

## API

All routes are under `/api/v1/sessions` (or the configured API prefix). Successes and
handled errors include `Cache-Control: no-store`; validation errors omit input data.

| Operation | Request | Result |
| --- | --- | --- |
| `POST /sessions` | `{session_id, title, bundle}` | Saved record, version 1; identical retry returns existing record |
| `GET /sessions` | `q`, `limit` 1–50, `offset` ≥0 | `{items, total, limit, offset}` with summary fields only |
| `GET /sessions/{id}` | UUID | Validated complete record |
| `PATCH /sessions/{id}` | `{title, expected_version}` | Updated title and incremented version |
| `DELETE /sessions/{id}` | `expected_version` | 204 on success |

A bundle has schema `1`, `source_transcript`, nullable `translation`, and nullable
`notes`. Saved records add `version`, `created_at`, and `updated_at`. Titles contain
1–200 characters and must not be blank or contain control characters. Original text
and result values are preserved; schema defaults may be materialized in JSON.
Only the title is editable in place.

The client retains the same creation UUID and snapshot after a lost save response.
A repeat of that exact creation returns the existing record, including any later
rename, rather than creating a duplicate. Reusing that UUID for another payload
returns 409. Deletion retains a UUID-only tombstone so delayed creation retries
cannot resurrect deleted content. Deleted text and evidence are removed from the
active database with SQLite `secure_delete`; this does not erase external exports,
backups, filesystem snapshots or currently displayed workspace text.

Rename/delete use optimistic versions; stale changes return 409. A cancelled or
timed-out request may already have committed. Save can be retried with its retained
UUID; rename/delete should be reconciled by refreshing and opening the record.
Late read responses and deadlines from cancelled operations cannot replace the
current archive or cancel a newer request.

## Provenance and persistence

The server independently checks:

- Transcript text reconstructs the original ordered segments, within existing ASR
  duration/count/text bounds and the complete-source 2 MiB UTF-8 limit.
- Translation source text/hash/chunks match the transcript; translation chunks and
  any numeric advisory reconstruct the saved output. Translation size is ≤256 KiB.
- Excerpts have exact original text, timestamps, indices, source identity, requested
  range, coverage counts and required warnings. Excerpt size is ≤2 MiB.
- On first save, course references are rebuilt from the captured current saved
  course and compared in full, including reviewed values, original quotes, source
  manifests and locations. Invented evidence is rejected. Missing/stale courses
  return 404/409; omitting excerpts allows saving the original transcript separately.

Course references become an immutable historical snapshot after that successful
write. Later course edits do not relink or invalidate an existing archive or an
identical creation retry. This is point-in-time verification of the loaded saved
course, not an atomic lock spanning future course edits.

SQLite stores records at `storage/sessions.sqlite3`, configurable with
`LECTURE_COPILOT_SESSION_DATABASE_PATH`. The database is mode 0600; newly created
parent directories are mode 0700. This shares the existing local, single-user
service boundary and adds no external storage service or authentication system.
Storage is capped transactionally at 1000 live records and 128 MiB of serialized
live record content. The total bundle limit is 6 MiB. These byte limits apply after
JSON parsing and exclude database indexes, tombstones and SQLite allocation overhead.

Each serialized record has a SHA256 checksum verified before loading or modifying
it, followed by complete model/source validation. Corruption returns a sanitized
500; storage failures return 503; quota failures return 413. Checksums detect
accidental corruption, not malicious modification by someone with database access.
No model inference occurs during saving, loading, renaming or deleting.

## Verification

Core tests cover round-trip/restart persistence, exact source/result preservation,
invalid Unicode, wrong-source translation, invented excerpt text/course evidence,
stale courses, saved historical references, safe retries after rename, deletion
resurrection prevention, literal search/pagination, quota rollback, corruption,
private error responses, concurrent creation and concurrent version updates.

Chromium uses synthetic ASR/translation data with the real archive API to cover
save → refresh → reopen → restore → continue excerpts → export, translation restore
without inference, rename/delete conflicts, protecting current audio, safe HTML and
mobile wrapping, lost-save retries, cancelled late reads, timer ownership, and
rejection of tampered loaded text/segments/excerpts. Existing recording, translation
and excerpt browser flows remain in CI.

## Import exported archives — M7H

Expand **导入已导出的课堂存档 JSON**, select a file, inspect its title/version/date,
and click **导入为新存档**. File selection performs a local preliminary check; upload
and persistent storage happen only after clicking import. The accepted format is
the complete `SavedSession` JSON from **导出完整存档 JSON**, including its `bundle`.
Standalone transcript, excerpt and bilingual-history exports are different formats.

An import creates a new UUID, version 1 and current creation/update timestamps. The
source archive's identity, rename history/version and archive timestamps are shown
from the selected file but are not transplanted onto the new record. Keep the original
file if that metadata matters. Its title and original transcript/translation/excerpt
content are retained. Existing local records are never overwritten, so an explicitly
imported backup can restore content whose original archive was deleted.

The same import attempt retains its new UUID across network failure or timeout.
Retry returns the already committed copy. Choosing a file again or changing the
course-link removal option starts a new copy/attempt; imports across reloads are not
globally deduplicated. A delayed retry of a deleted imported copy still returns 409.

`POST /sessions/import` accepts multipart fields `file`, `session_id` (the new UUID),
and optional `omit_course_links` (`"true"` or `"false"`, default false). File reads and
JSON decoding are capped at 12 MiB, accommodating indented exports within existing
bundle/domain budgets. Multipart upload parsing/spooling occurs before that file
read; this is not a transport-body limit. Files must be valid UTF-8 (optional BOM),
with no duplicate JSON members, nonfinite constants, unknown fields at any model
level, or unsupported schema versions. Invalid, overdeep or mismatched content
returns a sanitized 422; overlarge files return 413. Temporary uploads are closed.
Archive timestamps must carry an offset and be chronologically ordered.

Imports repeat the usual source, translation, excerpt, quota and course-evidence
checks. If a referenced course is missing or has changed, the user can explicitly
select **导入时移除课件关联，保留原文、译文和摘录**. Only `notes.course_links` is then
removed; the original transcript's course binding and all original speech remain.
There is no silent fallback or automatic relinking to a newer course. Malformed
archive structures and unknown fields are rejected even with removal selected.
Previously committed identical import retries remain valid after later course edits.

The browser checks returned content against the selected file before opening the
new copy (allowing schema defaults and the explicitly chosen link removal). Neither
shape validation nor source consistency establishes file authorship, authentic ASR
output or factual accuracy; imported archives remain user-supplied material.


## Verified audio reattachment — M7I

After restoring an archive, **重新关联原音频** accepts the separately downloaded
original file. The browser checks its exact byte length (maximum 16 MiB) and
SHA-256 against the saved transcript before replacing the playback source.
Renaming is allowed; editing or transcoding changes the bytes and is rejected.
The hash identifies the bytes described by the archive, not the authenticity of
an imported archive or the accuracy of its transcript.

Matching audio enables playback and existing excerpt seek controls. Selecting the
file remains local to the page: selection alone does not upload, mutate the archive,
or transcribe audio. Without the separate explicit M4G save action, reloading
requires selecting the file again. Browser codec
support is still required; a matching but undecodable file produces an explicit
playback error and remains downloadable.

A failed selection leaves the previously verified playback source intact. New
selections, clearing the workspace and page exit invalidate pending verification;
stale results cannot reattach audio. Replaced/cleared object URLs are revoked.
Clearing the workspace discards both restored text and the temporary attachment.


## Durable original-audio attachments — M4G

After saving/opening a classroom archive, **保存原音频到此存档** explicitly uploads
its matching current recording or verified page-local attachment to the local
service. Selection, transcription and ordinary JSON save do not automatically save
audio. The server checks exact original size and SHA-256 against the immutable
transcript, and selects WAV/WebM/Ogg/MP4 media type from container headers rather
than trusting the upload name/type. Renamed originals are accepted. This does not
re-run ASR, verify imported authorship, or certify browser decoder support.

Audio is stored as a private BLOB in an additive `session_audio` table in the same
SQLite database. Each archive has at most one immutable original attachment.
Maximum file size is 16 MiB; total live attachment data is 512 MiB, independently
of the existing 128 MiB text quota. Quota accounting uses actual BLOB lengths inside
an immediate transaction. Different archive copies require separate explicit
attachment saves and count separately; there is no cross-archive deduplication.

| Operation | Contract |
| --- | --- |
| `GET /sessions/{id}/audio/info` | `{session_id, source, stored, media_type}`; verifies record and attachment metadata, not the full byte hash |
| `POST /sessions/{id}/audio` | Multipart `file` and positive `expected_version`; reads at most 16 MiB + 1 and closes the upload; verifies bytes before commit |
| `GET /sessions/{id}/audio` | Full bounded bytes; validates checksum/container before response; known audio media type, safe generated download filename, `nosniff` and `no-store` |

Multipart parsing/spooling precedes the bounded file read; this is not a transport
body limit. A new attachment requires the current archive version. Identical
committed retries return the existing attachment, even after later title changes
or at capacity. Altered bytes are rejected, and corrupt attachments are never
silently repaired/replaced. Adding audio does not change the archive JSON/version.

**恢复到工作区** restores text first, then reads saved audio if present. The browser
checks returned metadata, bounds streamed bytes to the expected original size,
and verifies SHA-256 before assigning a playback object URL. **检查音频状态** and
**读取已保存音频** support retry/reconciliation. Audio-read failure leaves restored
text usable. Cancel, clear, newer file selection and changed workspace ownership
prevent delayed reads or hash results from attaching audio. A cancelled upload may
already have committed; retry the same bytes or check attachment status.

Deleting the archive removes its attachment in the same SQLite transaction through
a foreign-key cascade, releasing live quota. A racing or delayed upload cannot
resurrect the deleted archive. There is no separate attachment deletion action.
SQLite may retain allocated database space for reuse; quota measures live data,
not physical file size. Already loaded browser copies remain until workspace clear
or page close. JSON exports/imports still contain no audio: preserve/download the
original file separately for portable backup. Imported copies do not inherit local
attachments automatically. Existing schema-1 exports remain compatible.

This milestone persists completed, explicitly saved clips; recording and complete
ASR still have a 5-minute limit. Continuous full-lecture capture, unsaved recording
recovery and long-session stitching remain future work.
