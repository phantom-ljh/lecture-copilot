# M7L — cited rolling Chinese summaries

This introduces generated study points, separate from the unchanged original-sentence
excerpt panels. It supports explicit catch-up over **closed/interrupted, saved classroom
transcripts**. Opt-in processing during microphone capture is described below. The default is disabled
until a local model endpoint is configured. Tests establish transport, source, persistence
and UI contracts, not native-model summarization quality or latency.

## Local setup

Run your own local chat model server on loopback with `/v1/chat/completions`, non-streaming
responses and JSON-schema support. The adapter follows the documented llama.cpp
[`json_object` plus `schema` interface](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md).
An example configuration for an already-running server:

```bash
export LECTURE_COPILOT_SUMMARY_ENDPOINT=http://127.0.0.1:8080/v1/chat/completions
export LECTURE_COPILOT_SUMMARY_MODEL_NAME=local-lecture-model
export LECTURE_COPILOT_SUMMARY_TIMEOUT_SECONDS=90
python -m uvicorn lecture_copilot.main:app --host 127.0.0.1 --port 8000
```

The model name must identify the route configured in that server; it is **not** a verified
model-file fingerprint. The app does not download weights or start the external server.
Use a model/template that supports Chinese instruction following and the JSON contract.
No API key is required or accepted by this adapter. Only HTTP loopback literals or
`localhost` (mapped directly to `127.0.0.1`) are accepted. Environment proxies, redirects,
external URLs and cloud fallback are not used. The server runs under the user's control;
the app cannot certify how that independently configured server processes its inputs.
`summary_available` means configuration is valid, not that the server is healthy.

## Generation and evidence

After generating classroom original text, explicitly choose “生成／继续滚动摘要”. Each
window covers four consecutive audio chunks (at most two minutes), plus an independent
short final window. For five chunks, the ends are `3,4`; for eight, `3,7`. These are
chronological window summaries, **not a cumulative whole-class summary**. Prior generated
summaries never become model input, which avoids recursive propagation of their errors.

The `cited-window-v1` input contains the capture ID, requested language, every source
receipt/audio hash, sample position, detected language, timestamp-recovery marker and
every nonblank native segment with an ID `sequence:segment_index`. Python whitespace
rules are shared with the browser, including NEL/separators and BOM-as-content. All source
chunks must be present. Windows with missing transcripts or more than 800 nonblank
segments, 24,000 text characters or 256 KiB input JSON are explicitly unavailable; nothing
is silently truncated. The model sees native transcript text, not translations or course
definitions. Historical ASR receipts still link to their exact course-hint recipes.

The prompt requests at most eight concise Simplified Chinese points, each at most 500
characters with one to four distinct supplied segment IDs. Temperature is zero and the
output token cap is 1,800. Truncated completions, tool calls, schema violations, invented
citation IDs and missing points for nonempty input are rejected. Whitespace-only windows
produce a deterministic empty receipt without contacting a model. The exact input and
chat payload hashes, configured model route, engine profile and measured request duration
are retained. No raw/corrected text is replaced by summary generation.

Citation checks prove that referenced text comes from the supplied native segments;
they **do not establish that generated claims follow from those quotes**. ASR may be wrong;
the model can omit knowledge points, mishandle negation/numbers, or generate unsupported
claims with valid citations. The interface keeps these limitations visible. Validate with
consented representative recordings and human-reviewed summaries before judging quality.

Opening a summary independently reloads each referenced window's raw receipts in the
browser and checks the full supplied segment list, source hashes and exact text/timestamps.
Quotes and generated text are rendered as text, never HTML. Citation buttons replay the
original chunk using native timestamps. Requests, quotation checking and model work can
fail without deleting source text; saved summaries remain inspectable without a model.

## API, persistence and bounds

- `GET /api/v1/captures/{id}/summaries?language=en`: source-validated status for each window,
  with `input_sha256` and completed `summary_sha256`.
- `POST /api/v1/captures/{id}/summaries/{end}`: JSON `language` and expected `input_sha256`.
- `GET /api/v1/captures/{id}/summaries/{end}?language=en`: saved generation plus complete input.
- `GET /api/v1/captures/{id}/summaries/export?language=en`: all saved summaries, exact inputs,
  explicit pending/missing/oversize windows and capture metadata; no new generation.

English, Chinese and automatic ASR collections use separate keys. A mismatched input
hash returns 409 before model work. Invalid generation returns 502; unavailable local
configuration 503; exceeded wall time 504. Private validation/model diagnostics are not
echoed in responses. All routes set `Cache-Control: no-store`.

Generation is serialized through a dedicated capacity limiter and an isolated Python
worker. A parent-enforced 10–300-second timeout kills a stuck request worker. This does
not guarantee cancellation of inference inside the independently running model server.
HTTP responses are bounded at 64 KiB, private worker output/stored receipts at 512 KiB,
summary storage at 64 MiB globally and whole-class export at 32 MiB. Input and result
temporary files are private and removed after the request.

Results use the capture's private SQLite database, checksum and foreign-key cascade.
Reads reconstruct input from immutable native receipts and check the full stored source
and citations. Index/export reject corrupt or orphaned saved evidence. New commits repeat
source checks under a write transaction. The first committed result is retained if two
workers race; refresh/restart resumes only pending windows. Deleting a capture deletes
its summaries, and a late worker cannot recreate it. Cancel stops browser waiting and
later windows; the current server request may finish and save, so refresh to verify progress.

Cumulative summaries, course-linked summary claims, verified
local-model quality, professor personalization and representative endurance measurements
remain pending.

## Opt-in processing during capture

Before recording, explicitly enable automatic recognition. Chinese summaries and
[Chinese translation](classroom_translation.md#m7n--opt-in-translation-during-whole-class-recording)
are separate options. Recognition requires local ASR; each selected option additionally
requires its own provider. When a summary endpoint is configured, the summary checkbox
starts selected for compatibility with the earlier workflow; otherwise it stays disabled
and unchecked. Uncheck it to run recognition or translation without a summary provider. The selected language and optional confirmed English
course hints are durably fixed before microphone access. Only committed full 480,000-sample
chunks are recognized while open; full four-chunk windows are summarized as their native
receipts become available. Closing admits the short audio tail and final partial window.
The same saved summaries remain available for citation replay and export after closing.

`POST /api/v1/captures/{id}/live-plan` takes `language`, strict Boolean `summarize_chinese`
(default `true` for API/legacy compatibility), `translate_chinese` (default `false`),
`use_course_hints`, and, when
explicitly using hints, the current `course_id` and `course_version`. Binding requires an
open capture with no saved transcript; identical plans are idempotent, changed plans
conflict. Unbound open captures still reject inference. Stored plan and recipe checksums
are validated on every read; language and recipe cannot drift during restart or course edits.

The browser serializes ASR and summary work and coalesces growing metadata instead of
queuing audio copies. Audio capture/upload runs independently. Recognition or evidence-validation failures pause
automatic processing; translation/summary generation service failures pause their stage. Retry reloads committed progress and skips saved results. Cancel
stops browser waiting and subsequent jobs, though a server job may still commit. Refresh
never starts model work automatically: reopen the capture and explicitly resume processing.
An interrupted open capture can resume only full chunks until explicitly closed.

This is batch processing during recording, not measured low-latency streaming. Synthetic
scheduler, backend and browser checks establish source/lifecycle contracts only, without
claims about Indian-English recognition, semantic summary quality or sustained throughput.


## M7O — selected providers and latest native text

Automatic model work now uses only the providers explicitly selected in the immutable
capture plan. Recognition-only and recognition-plus-translation plans send no summary
status, generation or source-check requests. With summaries disabled, an open summary
index has no eligible windows and summary generation/commit is rejected. Closed manual
summaries remain available using saved text. Existing three/four-field checksummed plans
keep summaries enabled without rewriting their stored bytes. Resume honors that saved
plan, regardless of the option checkboxes currently selected for a new recording.

The live view also displays the newest source-validated native transcript, independently
of translation or summary availability. New ASR receipts are checked before display;
resume independently reloads the most recent eligible saved receipt and checks its exact
sequence, audio metadata and expected result hash before starting further work. Empty
results are preserved as empty and clearly described, without inserting invented speech.
Raw text is rendered as text and remains separate from generated text. During capture,
only full chunks are eligible; after closing, the short tail can become the latest receipt.
Showing a newest chunk does not concatenate historical chunks or establish speech accuracy.

Live translation/summary generation HTTP 502/503/504 pauses only the failing stage.
Recognition and the other selected stage continue, with no automatic retry loop.
The live status names the paused stage; explicit retry reloads saved progress before
requesting pending work, including a server result committed after a timeout.
ASR, read/transport, response-format and source-validation failures still pause the
whole model pipeline. Cancelling stops future jobs; audio saving stays independent.

## M7Q — live saved-history review

A separate read-only history panel can be used while recording continues. Explicit
refresh lists acknowledged saved raw chunks with optional completed translations, or
completed summary windows. Select a time range and open it; previous/next navigate
only that saved list. New capture commits and model outputs do not replace the
selected content. Refresh discovers newer results and retains the selection when
still present. The latest-output panels continue separately.

Every opened receipt is checked against the frozen capture/index snapshot. Bilingual
review checks exact native text and UTF-8 source hash; summary review independently
reads each source transcript and verifies every source segment and citation. Reads
are bounded and abortable, use no-store, and never POST or start model inference.
Failed checks clear the review output without cancelling the recognition pipeline.
Changing mode, cancellation, switching captures or page exit invalidates late reads.
No full-history cache accumulates; at most 240 metadata entries and one selected
validated result with up to four checked original receipts are retained. Saved history can be reopened without configured
models. Playback remains a stopped-recording action to avoid microphone feedback.

This shows saved batch results, not a cumulative model summary or guaranteed accurate
catch-up. Pending translations, unsupported/empty text and missing saved summaries
are shown or omitted explicitly rather than fabricated.

## M7R — source playback from history

The selected saved raw receipt now exposes its original segment times in classroom
coordinates, retaining zero-based source IDs and verbatim text. A collapsed view
renders at most 50 segment rows per page; it does not fetch more receipts or infer
anything. Empty recognition still offers whole-chunk playback. Translation remains
aligned to the whole audio chunk; no sentence alignment is invented.

After recording has stopped/saved and model/workspace processing is idle, raw
segments and cited summary sentences can request playback through the existing
classroom player. The request retains capture ID, chunk sequence, local source
start time and expected audio SHA256. The player checks size/hash before providing
an audio URL, never autoplays and rejects wrong-capture/hash targets. Read failures
leave source text intact. Raw native/recovered timestamps can be inaccurate; a start
beyond saved audio is shown as unavailable, never clamped or reassigned. A restored
summary works without configured models because its exact source receipts are read
and checked before any citation buttons are rendered.

Live capture growth does not replace selected content or segment page. Stopping
updates playback availability; reads, recording, microphone use and other processing
disable it. Mode/capture changes, cancellation and page exit invalidate old buttons.
This milestone establishes deterministic projection and synthetic browser/audio
contracts, not real-model timing accuracy or classroom quality.

## M7S — local history time and segment filters

After refreshing saved history, an explicit classroom-time filter narrows the
original/bilingual chunk or summary-window list. The range must fit the frozen
refreshed capture snapshot. Boundaries use the existing half-open overlap rule;
intersecting chunks/windows remain complete, including citations outside the chosen
range. Filtering never implies that a summary describes only the selected seconds.
New capture growth preserves the current range/results; refresh is required to
include newly saved time. Invalid ranges hide old results and disable navigation
until corrected/cleared or a new explicit refresh supplies the required scope.

Inside one checked original receipt, the collapsed segment view supports a bounded
120-codepoint literal keyword query (ASCII case insensitive, Chinese unchanged),
combined with classroom-time overlap. Reuse the existing search normalization and
boundary functions. At most 50 matching rows render per page, with original segment
indices, exact text and unchanged playback targets. Cross-boundary sentences remain
whole. Editing keywords clears stale matching rows; submitting or clearing keywords
reprojects only the loaded receipt, without requests, model inference, persistence
changes or translation rewriting. Unmatched/overlong queries are explicit; this is
not a whole-lecture semantic search or a translation sentence alignment.

Mode changes retain the applied range, capture changes reset it, and excluded/invalid
selections clear their output. Original complete text and separate saved translation
remain available when a selected chunk contains no matching segments. Deterministic
and synthetic browser checks establish filtering/source contracts, not native ASR
quality or timestamp accuracy. No external package or paid component is added.

## M7T — local study exports from reviewed history

The selected checked original/bilingual chunk or independent summary window can be
exported as UTF-8 TXT or a `classroom_review_bundle` JSON, including while capture
continues. Whole-content exports preserve the complete selected chunk/window even
when a viewing time filter overlaps only part of it. JSON retains the frozen capture
snapshot, expected index entry, exact original receipts, optional separately saved
translation with whole-chunk alignment, and summary/citations. Checked summary
source receipts are retained/reused from the existing source validation; exporting
performs no extra HTTP reads or model inference. At most one selected value with
up to four bounded original receipts is retained, rather than accumulating history.

Segment-match exports contain **all** matches over the selected original receipt,
not just the 50 currently rendered rows. They preserve normalized literal criteria,
classroom times, original IDs and unchanged text. JSON carries complete original and
optional whole-chunk translation evidence; matched TXT is an excerpt with provenance
and explicitly provides no sentence-aligned translation. Whole TXT retains full raw
text, saved translation/numeric review or summary plus exact cited quotes and full
window originals. An open capture snapshot is labelled open, never presented as a
complete classroom. Empty original/summary results remain explicit.

The exporter rechecks receipt/source, translation and citation contracts locally,
clones its input, caps each generated file at 16 MiB, and never emits a partial file.
Dirty/unmatched/invalid segment searches disable matched downloads; complete checked
content can still be downloaded. Source/mode/range changes and page exit invalidate
pending exports; late files cannot publish against a new selection. Download URLs
are revoked after initiating the download. Audio bytes are not included; existing
verified audio download remains separate. The bundle is a new review format, not a
session-archive import format. No native quality/timestamp claim, cloud storage,
new dependency or paid service is introduced.
