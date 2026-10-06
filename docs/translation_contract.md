# Local English → simplified Chinese translation — M7A

## Setup

Prefer the anonymous, fixed-version installer in [local setup](local_setup.md).
The manual SDK example below uses the same public free model.

Install `.[translation]`. Download model files once, outside translation requests;
`huggingface-hub` is only needed for this setup command:

```bash
python -m pip install 'huggingface-hub>=1,<2'
python - <<'PY'
from huggingface_hub import snapshot_download
snapshot_download(
    'gaudi/opus-mt-en-zh-ctranslate2',
    revision='dcd22168f08b99dd34c62bc2195e31dc2f04e90b',
    local_dir='storage/models/opus-mt-en-zh',
    token=False, endpoint='https://huggingface.co',
    allow_patterns=['model.bin', 'config.json', 'shared_vocabulary.json',
                    'source.spm', 'target.spm', 'README.md'],
)
PY
```

Configure `LECTURE_COPILOT_TRANSLATION_MODEL_PATH` as the absolute model directory,
optionally in the ignored `.env`. Keep weights and user transcripts outside Git.
This converted model and its upstream Helsinki-NLP OPUS-MT model cards declare
Apache-2.0; retain the model card and review its license when redistributing weights.
The checked revision's model.bin SHA256 is
`f24c2bb82368f7de0196882de1d8b644d2aa54ae2439c3142f263de8a64ea2a9`.
Other directories are operator-configured compatible models, not downloaded or
verified against this revision automatically. `/ui/config` only checks file and
package presence; a corrupt or incompatible model still fails safely at load time.

Sources: [original model card](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh),
[converted files](https://huggingface.co/gaudi/opus-mt-en-zh-ctranslate2/tree/dcd22168f08b99dd34c62bc2195e31dc2f04e90b),
[CTranslate2 Marian guide](https://opennmt.net/CTranslate2/guides/marian.html),
[translator API](https://opennmt.net/CTranslate2/python/ctranslate2.Translator.html).

## API and evidence

`POST /api/v1/translation/translate` accepts JSON `{text, source_language: "en",
target_language: "zh-Hans"}`. Only this language pair is supported. Text is limited
to 6000 Unicode characters, must contain non-whitespace content and cannot contain
control characters except newline, carriage return and tab. Unknown fields and
invalid languages return 422. This is a parsed-text limit, not a transport body limit.

The response contains exact `source_text`, its UTF-8 SHA256, the separate Chinese
`translated_text`, ordered source/translation chunks, engine/version, model.bin
SHA256, combined source.spm/target.spm SHA256, and inference seconds. Chunk source
concatenation must reconstruct every input character, including whitespace;
nonempty translations are joined by newlines. There are no corrected transcript
fields or course-derived substitutions. The API translates supplied text; it does
not authenticate that text's origin in an audio recording or a saved course.

In the workspace, completed English ASR results can be translated by an explicit
button. M7B adds a separate opt-in for [automatic periodic translation](live_translation.md),
with serial scheduling and original/translated revision history.
A separate JSON download includes `schema_version: "1"`, the complete original
`source_transcript` (audio/ASR/course provenance unchanged), and `translation`.
The client checks exact source text, its hash, language pair and chunk reconstruction
before rendering. HTML-like content is displayed as text. Starting a new transcript,
changing recording language, clearing audio or leaving the page invalidates pending
translation. Cancellation/failed retries leave the original ASR result intact.
Downloads are page-local; navigation loses audio, transcripts and translations.

## Resource boundaries and failures

A replaceable `TranslationProvider` interface keeps translation separate from ASR.
The initial Marian adapter uses CTranslate2 CPU int8 with two threads and local
SentencePiece files. No input text or audio is sent to an external translation service.
Hub access is offline and telemetry is disabled in the isolated worker. Startup
loads no translation weights and model files are never fetched during requests.

By default, one lazy isolated translation process is reused for the application
lifespan, shared by manual, periodic-caption and durable classroom translation.
The first valid call loads weights and fingerprints once. Later calls reuse them;
startup/readiness remain lazy. Each job still uses temporary manifest/result files.
The timeout (default 60 seconds, `LECTURE_COPILOT_TRANSLATION_TIMEOUT_SECONDS` 10–180) covers
worker startup/load/inference after process creation; queue time is excluded.
A per-process limiter permits one translation worker at a time. Cancellation stops browser waiting; server jobs
may run until completion or timeout. Timeout, crash, invalid output and provider
failure retire/reap the subprocess; the next request can build a new worker.
All outcomes remove temporary files. ASR and translation have independent limits.
A service lock serializes direct callers as well as API requests. Lifespan shutdown
closes both services; callers skipping lifespan receive an explicit 503.
Set `LECTURE_COPILOT_TRANSLATION_REUSE_WORKER=false` for one-shot operation.
Restart after changing model files/configuration; loaded weights and fingerprints
remain the original loaded version. Only the provider is cached, not transcript
sessions, though native working buffers can remain in memory. Client cancellation
ends waiting rather than promising cancellation of server inference.
See [worker lifecycle and verification](warm_translation.md).

Inputs split on whitespace/sentence boundaries when possible, otherwise between
characters, into at most 64 chunks of at most 400 characters / 180 source tokens.
The `>>cmn_Hans<<` target token and `</s>` are supplied explicitly. Input truncation
is disabled. Decoding is bounded at 256 tokens per chunk; absence of the end token
rejects the entire result. Output is bounded at 256 KiB JSON, 30000 translated
characters, 2000 per chunk. Empty translations of nonempty source, missing chunks,
source mismatch and malformed results fail rather than returning partial success.
Long-text chunk boundaries can reduce translation context; translation remains
fallible and has no measured benchmark-quality claim.

Errors: 503 missing local files/packages; 504 worker timeout; 502 worker crash,
incomplete generation or invalid output. Successful, validation-error and handled
failure responses carry `Cache-Control: no-store`; validation errors omit private
input values. Nothing is stored in SQLite.
This remains a local single-user development service, without account isolation.

## Verification

Deterministic tests cover input/result validation, exact source reconstruction,
token/character/chunk bounds, Marian language prefix, incomplete generation, temporary
file cleanup, worker failure/timeout mappings and HTTP privacy/error responses.
Chromium covers explicit submission, safe display, provenance-preserving exports,
retry, source mismatch, cancellation and invalidation with late results.

For an optional real-model test:

```bash
RUN_TRANSLATION_MODEL_TESTS=1 \
TRANSLATION_TEST_MODEL_PATH=storage/models/opus-mt-en-zh \
python -m pytest tests/test_translation.py -q
```

A local smoke check translated a management-accounting definition, and a 5025-character
sample reconstructed all source text across 13 chunks. These are functional checks,
not representative translation-accuracy, accent or latency benchmarks.
A real Chromium microphone → tiny.en ASR → Marian → combined JSON smoke also
completed without page errors. In that synthetic sample, tiny.en misrecognized
“cost of an asset” as “past half an asset”; translation faithfully received that
uncorrected ASR text and inherited its error. Both versions remained available for
review. This explicitly demonstrates the need for audio/source verification.

M7C adds `numeric_review` metadata and source-preserving UI review prompts.
See [numeric and annotated quality checks](translation_quality.md) for policy and limits.
