# Local workspace — M4C

Install `.[dev,smoke]`, start `uvicorn lecture_copilot.main:app --reload`, and open
`http://127.0.0.1:8000/`. The same FastAPI application serves the workspace and APIs;
no Node build step or separate frontend server is required. Web assets are included
in the Python wheel.

## User flow

Enter a course name, choose or drop PDF/PPTX/DOCX/XLSX files and generate context.
The UI obtains current file limits and API URLs from `/ui/config`. It validates
file count, extension, empty files and size before sending; server validation is
still authoritative. Processing stages reflect actual parse/build requests, not
an estimated progress percentage.

Successful files produce a context pack; rejected files remain visible independently.
Results can be filtered by chapter, glossary, acronym, formula, phrase hint or
source file, searched and inspected through expandable original quotes. All
source locations are shown; XLSX page ordinals are labeled as worksheet ordinals.
Unknown positions remain "位置未提供". Candidate review flags and parser/conflict
warnings remain visible. Save the course to confirm or edit glossary/acronym entries.
Confirmed values display separately from the immutable original candidates and evidence.
History is expandable on each reviewed item.

Export downloads `course-context.json`: an unmodified pack before saving, or a
SavedCourse with original pack and review history after saving. Saved courses can be
reopened from the course list after refresh; unsaved work and unsubmitted edits are
cleared. There is no localStorage, cookies or external analytics. Changing the course name or file selection invalidates the
previous results and export, preventing stale course output from being reused.

"取消等待" aborts client requests and ignores late responses. It does not promise
to stop a converter already running on the server; that converter still completes
or reaches its server timeout. Generation guards prevent cancelled/older responses
from replacing a newer workspace. Saving/confirming may already have committed when
a request is cancelled; reopen the course to check. Network failures restore controls
for retry. Stale review versions return a visible conflict without overwriting data.

The interface is responsive and supports keyboard controls, visible focus, a skip
link, descriptive input/button labels, live status announcements and native details
elements. Result categories are ordinary pressed-state buttons, not an incomplete
ARIA tab widget. All uploaded names, quotes and results are rendered with textContent;
none are interpreted as HTML. The page uses a same-origin CSP with no inline scripts,
external fonts, remote scripts or frame embedding. System CJK fonts are used for
Chinese; minimal Linux installations may need a Chinese font package installed.

## Verification

Backend tests cover root/config/assets and response headers. Chromium tests exercise
real upload → parse → context results, partial failures, search, original quotes,
JSON download, HTML-like document text, course-name invalidation, invalid-file
preflight, mobile horizontal overflow, recoverable API failure and late-response
cancellation. A separate CI job runs the browser suite with pinned Playwright.

```bash
python -m pip install -e '.[dev,smoke,ui]'
python -m playwright install chromium
RUN_BROWSER_TESTS=1 python -m pytest tests/test_ui_browser.py -q
```

The workspace is a local development interface. Original-file viewing, OCR, low-latency streaming and translation remain
future milestones. It has not been published or given a public access URL.

See [saved-course storage and API details](course_storage.md).

## Querying a saved course

After saving/reopening, **查询课程依据** searches current confirmed glossary/acronyms
and explicit headings/formulas. Candidate matching is an explicit checkbox. This
is separate from the existing category substring filter, which also inspects
original quotes. Query results show matched words, status, current values and
expandable original quotes. Multiple-word queries can match only some words.
Changing query/options clears previous hits; review/save/load invalidates query
results and current phrase hints. Version conflicts prompt reopening the course;
late responses after cancellation are ignored.

**查看当前识别短语** shows reviewed labels/expansions and headings. Original
extraction phrases remain in the original result category and JSON pack. Course hints are not injected into audio recognition. See [the retrieval contract](retrieval_contract.md).

## Microphone capture

The recording panel works independently of course uploads. Start requests microphone
permission, stop finalizes local audio, and download exports the file or descriptive
metadata. A saved course is snapshotted at capture start. Completed audio must be
cleared before another recording. Refresh discards audio unless it was downloaded or explicitly saved as a classroom
archive attachment. See
[the audio capture guide](audio_capture.md) for limits and offline scoring.

With the local ASR model configured, **生成原始文字** explicitly uploads the completed
recording, displays raw text/timestamped segments and exports transcript JSON. Errors
and cancelled waits preserve the page audio. Changing language clears previous text.
This is batch transcription, with no automatic course-term correction or translation.
See [the transcription contract](transcription_contract.md).

Before starting, **开启周期字幕** opts into automatic audio uploads and provisional
text from the latest window of at most 30 seconds while recording. The panel
shows sample offsets and marks preview coverage gaps; raw windows remain separate
in history without inferred stitching. Stopping triggers full-recording ASR, displayed
separately from provisional text. Raw preview/final history can be downloaded.
Cancelling captions leaves microphone recording active until stopped; failures
preserve playback/download and manual retry. See [periodic captions](live_captions.md)
for ordering, privacy and performance limits.

## Complete-recording excerpts and catch-up

After a manual/final full transcription, **课堂原文摘录 · 按时间补听** selects up to
3/6/12 original segments. Choose **我错过了某个时段** to supply start/end seconds.
Overlapping boundary segments retain their full original text and timestamps with
a notice. **定位回放** seeks the page's original recording; **下载摘录与原文 JSON**
retains the complete ASR source, course snapshot and any timestamp-recovery audit.
The panel verifies every quote before display. It does not paraphrase or infer
course knowledge, and selected excerpts can still contain ASR mistakes or omit
important statements. Range/source changes and cancellation discard stale results.
See [the source-preserving excerpt contract](notes_contract.md).


## Complete-transcript navigation — M7J

**查找原文 · 定位回听** searches the completed transcript's individual original
segments locally. Search trims surrounding query whitespace, uses JavaScript
lowercase matching, and treats the remaining input as one literal substring.
It does not use regex, semantic matching, Unicode normalization, or cross-segment
matching. The query field is limited to 200 characters. Empty search shows all
segments, including their original order and 1-based source indices.

The list renders at most 50 segment rows per page. A lowercase search index is
built once per completed-transcript snapshot; paging renders only the requested
slice. Filtering resets to page one. No original text, timestamps, translation,
excerpts, saved archive, or complete JSON export is changed by navigation. The
full raw-text block remains available above the filtered list. These bounds reduce
segment DOM creation; they are not a measured latency benchmark.

Timestamp buttons support keyboard activation and seek the current audio before
requesting playback. Browser playback denial leaves a manual-player instruction;
missing/unready audio and seek failures have explicit messages. Restored archives
require verified original audio, loaded automatically from a saved attachment
or manually reattached. Time targets are clamped to the
browser's reported duration; original timestamps and ASR uncertainty remain intact.
New transcripts and workspace clear reset search, paging, and playback messages.
Late playback failures cannot overwrite state after a new seek, transcript change,
or audio replacement. No network request or model inference is needed for search.


## Playback position and optional page following — M7K

The transcript list highlights the original segment whose ASR interval contains
the player's current time, with `aria-current="time"` on its timestamp button.
The selection uses half-open intervals `[start, end)`; zero-duration segments remain
searchable but have no active playback interval. If intervals overlap, the segment
with the latest start wins, with the later original index breaking equal-start ties.
When that segment ends, an earlier interval still covering the time resumes. Gaps
are explicitly described as missing transcript coverage, not silence or absent speech.
This is ASR timestamp correspondence, not verified word-level audio alignment.

**跟随回放自动翻页** is off by default and requires ready, playable audio.
When enabled, it moves only between the 50-row pages containing the current segment
within the existing search results. Excluded segments are reported without changing
the query. It does not scroll the document or move keyboard focus. Manual previous/
next paging switches following off. A pending automatic page change also switches
following off if a segment button has keyboard focus, preserving that focus.
Audio replacement, loss of ready playback,
workspace clear and transcript replacement also reset following.

Interval lookup is built once per transcript snapshot from at most 5,000 segments.
A boundary sweep produces disjoint covered spans, and each player update uses binary
search plus cached filtered positions. Only page changes rebuild segment rows;
ordinary time updates change the current row/message. Original text, timestamps and
saved archive contents remain untouched. This is a bounded rendering approach,
not a measured accuracy or latency claim.


## Persist original audio with completed archives — M4G

Save the completed transcript first, then explicitly choose **保存原音频到此存档**
to persist its exact matching recording or page-local attachment. The upload is
independent of archive JSON save; the audio panel explains file/global limits and
backup behavior. A restored archive automatically checks for and verifies its saved
original audio. Manual attachment still works for archives without stored audio.
Failed reads preserve the restored text and offer state checking/read retry.
Deleting an archive also deletes its server-side audio; a loaded page-local copy
remains until clearing the workspace. See [the attachment contract](session_archives.md).
