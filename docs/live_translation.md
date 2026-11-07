# Automatic periodic Chinese translation — M7B

## Workspace flow

Configure the local ASR and translation models using the existing
[ASR](transcription_contract.md) and [translation](translation_contract.md) guides.
Before recording, enable periodic captions, then opt into automatic Chinese
translation. The second checkbox defaults off and is disabled without captions,
translation readiness, or while capturing/finishing a recording. English ASR
previews remain usable without translation. Automatic language detection is allowed;
only results detected as English are submitted to translation.

Each displayed English preview offers its immutable revision to an independent
translation scheduler. The paired Chinese panel labels the captured-PCM window range
and includes expandable exact English source text. New source revisions keep the most recently completed Chinese output visible with its
original window label and exact English source. A completed older preview is displayed
even when newer work is pending, preventing continuous slow translation from starving
the display. It is never relabeled as the newest English window. No course correction is performed.
Overlapping windows and skipped translations must not be concatenated into a
complete lecture transcript. They are provisional, fallible window results.

After recording stops, queued previews are discarded and the paired display is
cleared. The complete-recording ASR revision receives the next translation slot
after any current translation finishes. Its display explicitly says complete recording;
it retains a separate exact English source and the raw ASR panel remains unchanged.
If complete ASR fails, automatic translation waiting is cancelled; original audio
and manual transcription remain available. Full ASR can still exceed the translation
limit of 6000 characters, in which case automatic translation explicitly skips it.

## Scheduling, failures and lifecycle

The scheduler has at most one translation request in flight and one pending source
per recording. New previews replace that pending source rather than issuing or
aborting more requests. Replaced sources have an explicit `superseded` history entry.
Stopping recording gives complete ASR priority and records `recording-ended` skips.
A failed translation pauses automatic translation for the rest of that recording,
including its final revision, to prevent repeated failing requests. English captions,
recording and final raw ASR continue. Completed raw text can be translated manually.
Empty, non-English and oversized sources are explicit skips without submission.

At most 80 offered revisions are tracked (79 ASR preview opportunities plus final).
Client waiting uses the configured translation timeout plus ten seconds; native
server work remains governed by the existing isolated-worker deadline. Source-hash,
language and chunk checks are shared between manual and automatic translation.
Client response validation checks abort state even if a provider ignores AbortSignal.
Only current-session callbacks can change controls or show results.

The dedicated stop-translation button leaves English captions running. Stopping all
captions also stops translation; clearing audio, starting another recording, manually
regenerating ASR, changing language and page navigation invalidate waiting translations.
Failed final ASR records `final-asr-failed` as its stop reason. Cancellation stops
local waiting; the server may continue bounded work already submitted. Thus a newly
started recording or immediate manual retry can still wait behind an earlier
cancelled server job. The one-in-flight bound is a client scheduling bound within
a recording, not server cancellation or cross-tab account isolation.

Automatic translation disables the manual translation button while an automatic
request is running. It does not block ASR, microphone capture, playback or audio
exports. A completed final translation does not replace the separately available
manual full-transcript translation export.

## Export contract

`bilingual-caption-history.json` contains:

- `schema_version: "1"` for the combined export.
- `caption_history`: the unchanged schema-2 raw ASR history, recording language,
  course snapshot, window offsets, coverage gaps and every successful raw revision.
- `translation_history`: schema-1 `periodic-caption-translation` history, cancellation
  flag/stop reason and offered entries, capped at 80.

Each translation entry references `source_revision_sequence` in the accompanying
raw history and records its `kind`, `status` (`pending`, `running`, `succeeded`,
`skipped`, `failed`, `cancelled`), machine-readable `reason`, completion timestamp,
and complete translation API result when successful. Its exact source/hash,
Chinese text/chunks and model/tokenizer fingerprints remain available. The raw
revision retains audio hash, ASR model fingerprint, timestamps and course binding.
A download during processing is a snapshot and may contain pending/running entries.
Skipped/cancelled/failed entries have no invented Chinese text. Raw ASR revision
history is not modified or deduplicated. Successfully translated obsolete windows
remain historical evidence. A raw preview completed after stop may never be offered
to translation and therefore has no translation entry; the raw revision still exists.

All audio and histories remain page-local and are lost on navigation unless
explicitly downloaded. Translation uses the configured local service only.
There is no database persistence, subtitle stitching or semantic summary in M7B.

## Verification

Twelve model-free Node checks cover serial work/latest pending replacement, completed-source display during slow updates, source snapshot independence, final priority, skip/budget bounds,
cancellation, timeout/failure pause, source hash/language/chunk reconstruction,
ignored abort responses and same-origin configuration. They run from the standard
pytest suite; no translation dependency or model download is needed in CI.
Six Chromium cases verify explicit opt-in, controlled PCM → ASR → translation
scheduling, joint history evidence, mobile wrapping, automatic failure/manual retry,
late responses across new recordings and failed-final-ASR fallback. Existing raw
caption and manual translation browser tests remain in place.

A real Chromium fake microphone fed continuous synthetic accounting speech through
local tiny.en and Marian: four provisional windows and the 34.92-second complete
recording were translated and exported, with matching source/model fingerprints and
no page errors. These are functional checks, not latency or accuracy benchmarks.
The smoke retained raw misrecognitions (for example “variable costs” became “Very
level costs”), and Chinese output omitted a monetary amount. Source/hash consistency
does not guarantee correct meaning or complete translation. A shorter cut-off speech
smoke did not complete its final pipeline; the explicit final-failure fallback remains
necessary and is covered by a deterministic browser case. Model comparison and
terminology/numeric preservation evaluation remain future work.
