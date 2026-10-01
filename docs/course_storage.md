# Saved courses and candidate review — M2C

The local workspace saves context packs explicitly; a successful extraction alone
is not a save. Choose **保存课程**, then reopen from **已保存课程** after a refresh
or service restart. The UI shows the latest 100 courses. The API supports pagination.
Original uploaded files are not retained; evidence quotes and locations are saved.

## API

- `POST /api/v1/courses`: submit a CourseContextPack; return a SavedCourse.
  A retry with the identical course ID and original pack returns the existing
  record, including its review history. A different pack with that ID returns 409.
- `GET /api/v1/courses?limit=100&offset=0`: summaries ordered by last update.
  Limit is 1–100; offset is nonnegative.
- `GET /api/v1/courses/{course_id}`: full saved record, or 404.
- `PATCH /api/v1/courses/{course_id}/reviews`: confirm a glossary/acronym candidate
  with `expected_version`, `category` (`glossary` or `acronyms`), `item_index`,
  `label` and `value`. Labels are 1–200 characters, values 1–2000; blank text and
  unknown fields (including attempted evidence changes) are rejected with 422.
  The index refers to the immutable original category array.

SavedCourse contains `original_pack`, `version`, timestamps and append-only
`history`. Version starts at 1 and increments on every confirmation. Each event
records its category/index, reviewed label/value, version and confirmation time.
The latest event for a category/index is its current confirmed value; earlier
values remain inspectable. SQLite write transactions atomically check the expected
version and append history. Stale writes return 409 and do not overwrite data.
Reopen the course to review the latest version before retrying; the UI does not
silently retry a conflicting edit.

Original evidence, candidate values, extraction flags, warnings, ASR hints and
content fingerprint never change on review. Human edits may differ from the quote;
they are visibly labeled as confirmed, with the original candidate and history
available. M3A retrieval and current phrase hints use the latest confirmed values separately
from original pack hints; see [the retrieval contract](retrieval_contract.md).
Saving/exporting a saved course includes the original pack and complete history.
Exporting an unsaved extraction retains the original CourseContextPack JSON shape.

## Local storage

Default database: `storage/courses.sqlite3` relative to the service's working
directory. Override with `LECTURE_COPILOT_COURSE_DATABASE_PATH`, preferably an
absolute path for a stable location. Keep the same path when restarting. The
storage directories are excluded from Git; no uploaded material belongs in commits.
New storage directories use mode 0700 and the database uses 0600 on POSIX. Course
responses request no browser caching. Each saved record, including its complete history, is limited to 8 MiB. Exceeding
the limit returns 422 and rolls back the write.

This is a local, single-user service; there is no account isolation, authentication,
encryption, delete UI or synchronization. Run it on loopback (`127.0.0.1`), as in
the startup instructions. Filesystem permissions are not an authentication system.
Back up the database with the service stopped (or SQLite's backup API), never by
copying an active database without coordinating writes. Public hosting requires a
separate authentication/authorization milestone.

## Verification

Tests cover restart/round-trip persistence, immutable originals and evidence,
complete review history, idempotent save retries, missing candidates, rejected
extra fields/blank values, pagination and simultaneous stale writes. Chromium
exercises real DOCX extraction, save, edit/confirm, refresh/reopen, original quotes,
review-aware JSON export and mobile width.
