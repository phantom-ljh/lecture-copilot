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
cleared before another recording. Refresh discards undownloaded audio. See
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
