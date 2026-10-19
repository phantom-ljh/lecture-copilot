# M6A: explicit local course-term decoding hints

## Fast-preview support boundary

The pinned `asr-preview-en-base` weights reject explicit course hints when zero-temperature decoding is enabled and audio is at most 15 seconds, in both text and timestamp modes. The worker returns a typed, redacted error; no hidden unhinted retry or successful receipt is produced. Unhinted requests can reuse the same warm process. See [evidence and recovery](round3b_hint_quality_20261019.md). Other profiles remain experimental. Whole-class bindings are immutable: change the server model or start a new unhinted capture rather than rewriting the saved recipe.

The product starts from reviewed course materials. This experiment connects those
materials to recognition without treating course text as speech or verified answers.
It does not establish improved Indian-English accuracy. Obtain licensed/consented
representative recordings and human-reviewed references before claiming improvement.

## User flow

Save a course and confirm/edit its glossary or acronym entries. In the short-recording
panel select English and explicitly enable “使用已确认的课件术语辅助英文识别”.
The option starts unchecked. It applies to manual recognition, periodic preview
recognition and the complete-recording final request. A course version captured at
recording start is required; later course edits produce HTTP 409 rather than silently
using a newer pack. Recognition may complete against its original pinned snapshot
if editing occurs during inference. Results retain that snapshot's version.

Users can switch the option after recording and explicitly recognize the same local
audio again. Download a baseline first if both results are needed; re-recognition
replaces the current displayed result. Live histories retain each original response.
Switching hint mode invalidates dependent displayed translation/excerpts through the
existing transcript lifecycle. The separate durable classroom chunk pipeline uses
the explicit binding below and does not inherit this short-recording option.

## M6B: durable whole-class binding

Open a saved course with confirmed labels and a stopped/interrupted, nonempty classroom
recording. Select English, then explicitly choose “将当前课程术语绑定本堂课英文识别”. The
server checks the current course version and persists the exact bounded recipe in the
capture database. Opening a course alone never binds it. A stale version returns 409;
no usable confirmed labels returns 422. The recording keeps the original recipe even
after course editing/deletion, page refresh or process restart. Every subsequent English
chunk uses that same recipe, including retry and timestamp recovery. Chinese and automatic
language requests remain unprompted. Translation/excerpts consume the saved native text.

`POST /api/v1/captures/{capture_id}/decoding-hints` accepts JSON `course_id` and
`course_version`. Captures and transcript indexes expose `decoding_hints`; indexes also
expose `decoding_locked`. The first English attempt freezes an unprompted choice if no
recipe was explicitly bound, even when inference fails. Legacy English receipts also
lock the unprompted choice. Binding and starting inference share a SQLite write lock,
so races select one choice for the entire class. Retrying the identical binding is
idempotent; changing a locked choice returns 409. To compare baseline and hinted class
recognition, create separate captures from the same original WAV chunks.

The private recipe row has a 16 KiB budget, a checksum and a capture foreign key. Reads
compare the choice with the first committed English receipt; missing/swapped/corrupt
recipes fail closed. New worker receipts must echo exactly the frozen recipe before
they can be saved. Capture deletion removes the recipe and prevents late workers from
recreating it. Per-chunk and whole-class JSON retain the recipe beside native results,
with existing source hashes and raw-text preservation. No course content is uploaded
to an external service, and these synthetic contract checks establish no accuracy gain.

## API and selection

`POST /api/v1/audio/transcribe` accepts multipart `use_course_hints` (default false).
True requires `language=en`, `course_id`, `course_version` and at least one usable
confirmed entry. Missing/unconfirmed hints or non-English mode return HTTP 422
before model work. Course version mismatches return HTTP 409.

The deterministic `confirmed-labels-v1` policy:

- Uses effective human-confirmed glossary/acronym **labels only** in stable original
  entry order; latest reviewed labels replace older labels.
- Excludes unconfirmed candidates, headings, formulas, definitions and acronym expansions.
- Collapses label whitespace, skips control/format characters and labels longer than
  120 characters, and deduplicates using Unicode NFKC/case folding.
- Selects at most 16 labels and a comma-separated prompt of at most 400 characters.
  Entries exceeding a limit are omitted explicitly; a later short label may still fit.
- Retains course ID/version/name/content fingerprint and each label's category/index.
  Those references identify original source evidence in the course pack and review history.

The resulting `decoding_hints` contains `policy`, `course`, `phrases`,
`prompt_sha256` and `omitted_count`. `prompt_sha256` hashes the exact UTF-8
comma-separated labels passed to the provider (excluding its native leading space).
This records decoding input, not evidence that every term was spoken or recognized.
The JSON recipe can be downloaded separately using “下载识别术语配置”.
Imported recipe files are explicit caller inputs, not authenticated confirmation certificates.

The faster-whisper adapter maps this provider-neutral recipe to `hotwords`, which
applies at each internal decoding window even with `condition_on_previous_text=False`.
It checks the local tokenizer's actual token count (including the leading space) and
rejects inputs that would reach the native half-context truncation boundary. It does
not silently trim a selected recipe. Timestamp-alignment retries receive the same
recipe. Ordinary requests omit hotwords entirely. The engine remains local-only;
this change adds no external speech, course or transcript upload.

## Evidence and compatibility

Raw segment text remains unchanged after decoding, `raw_text` is the exact segment
concatenation and `corrected_text` remains null. Hints can bias native recognition;
“raw” means native output, not a verbatim certification. Workers must echo precisely
the requested recipe; omitted, unexpected or changed recipes fail closed. Warm
workers reuse model weights, and never reuse another request's hint recipe.

Older results without `decoding_hints` read as null; saved original checksums are
still verified against stored bytes. Existing archive import may remove an unavailable
course link, but keeps the historical decoding recipe as evidence of model input.
Restoring an archive does not trigger recognition. Original audio, bilingual exports
and raw histories retain their established source checks and bounds.

## Paired evaluation

Run the existing collector twice on exactly the same corpus/audio mapping/local model,
using distinct run IDs and output directories. Add the downloaded recipe only to the
hinted run:

```bash
python -m lecture_copilot.asr.collect corpus.json audio-files.json \
  --audio-root private-audio --model local-model --output-dir baseline \
  --run-id baseline --hardware-note 'same CPU and runtime'
python -m lecture_copilot.asr.collect corpus.json audio-files.json \
  --audio-root private-audio --model local-model --output-dir hinted \
  --run-id hinted --hardware-note 'same CPU and runtime' \
  --decoding-hints asr-decoding-hints.json
python -m lecture_copilot.asr.compare corpus.json audio-files.json \
  baseline hinted --audio-root private-audio --output-dir comparison
```

Collection plans pin the entire recipe, independent of the free-form configuration
note. Completed receipts must match it; changing/removing the recipe blocks resume.
The comparison report retains baseline/hinted plans, shared-success WER/CER/term
retention, excluded/failure coverage and runtime evidence. No model winner is inferred.
Use course-specific corpora; one recipe is applied to every sample in its collection.
Never derive prompts from held-out reference transcripts: that would contaminate evaluation.
