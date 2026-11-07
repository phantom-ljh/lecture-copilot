# Roadmap

Current delivery work follows [the 7-round finalization plan](finalization_plan_20261019.md).
That plan defines the remaining real-time, quality, endurance, deployment and user
acceptance gates; historical implementation milestones below do not certify them.

## M0 — Bootstrap
Engineering skeleton, test baseline, project rules.

## M1 — Course Context Builder v0.1
Upload and parse course files; retain file/page/slide provenance; expose structured output.

- M1A complete: upload inspection, signatures, size limits, hash and provenance models.
- M1B complete: lazy Docling adapter, element normalization, multi-location provenance,
  structured tables and deterministic/core-contract tests.
- M1C complete: real-format synthetic smoke tests, bounded subprocess parsing API,
  per-file errors and explicit native PDF limitations.
- Context extraction and the upload workspace are tracked under M2.
  OCR/complex PDF layout and exact XLSX sheet/cell mapping remain pending.

## M2 — Context extraction
Topic map, glossary, acronyms, entities, formulas and course profile.

- M2A complete: stateless context build API, explicit heading map, source-grounded
  glossary/acronym candidates, existing formula elements, phrase hints and content
  fingerprint. Conflicts and parser limitations remain visible.
- M2B complete: local responsive upload/results workspace, source quote review,
  filtering/search, JSON export, current backend limits and cancellation/stale-result
  handling, with browser flow tests.
- M2C complete: local SQLite course storage, refresh/restart recovery, separate
  candidate confirmation/edit history, immutable original evidence and transactionally
  checked review versions.
- Semantic inference, entities and inferred profiles remain pending.

## M3 — Retrieval
ASR phrase index plus semantic retrieval index; context-pack versioning.

- M3A complete: snapshot-versioned lexical retrieval over effective confirmed entries
  and explicit headings/formulas, candidate opt-in, source evidence, current reviewed
  phrase hints and a workspace query panel.
- Semantic and full-document chunk retrieval remain pending.

## M4 — Live audio + benchmark harness
Microphone pipeline, VAD, recording stability, benchmark framework.

- M4A complete: local microphone capture/playback/download, course snapshot metadata,
  bounded recording and device lifecycle handling, plus offline WER/CER scoring.
- M4B complete: bounded audio decode/normalization, replaceable local faster-whisper
  adapter, raw transcript API, explicit UI uploads, source/model fingerprints and
  a successful real-model synthetic smoke test.
- M4C complete: explicit opt-in periodic cumulative PCM previews, sequential requests,
  complete-recording final transcription, untouched revision history and safe failure/cancellation.
- M4D complete: lazy model reuse in a serialized isolated process, bounded native
  timeout/crash recovery, application lifecycle cleanup and a one-shot escape hatch.
- M4E complete: bounded 30-second rolling PCM previews, explicit window offsets/coverage
  gaps, schema-2 raw history and pause-on-context-interruption fallback.
- M4F complete: one bounded word-alignment retry for native timestamp-duration
  overruns, retained rejected raw evidence and visible recovery disclosure. Other
  failure classes and the exact earlier short browser failure remain under investigation.
- M4G complete: optional original-audio attachments for completed classroom archives,
  source/hash validation, transactional quotas/deletion and verified replay after refresh.
- M4H complete: independent classroom PCM capture, 30-second durable WAV segments,
  two-hour sample ceiling, bounded worklet/upload buffering, flush/stop receipts,
  interrupted-prefix recovery and verified per-segment replay/download after refresh.
- M4I complete: explicit serial classroom ASR queue, immutable per-chunk/source/language
  evidence, persisted-prefix continuation, shared model capacity, bounded raw reading,
  sample-offset classroom timestamps and per-chunk audio seeking.
- M4J complete: bounded whole-class raw JSON/TXT exports from one validated read
  snapshot, explicit missing/empty chunks, original provenance and cancellation.
- M4K complete: persisted source-bound classroom English-to-Chinese translation,
  explicit resumable pending-only queue, numeric-review evidence and bilingual exports.
- M4L complete: durable source-verified classroom excerpts with serial UI resume,
  bounded per-chunk review, original-audio seeking and whole-class JSON/TXT exports.
- M4M complete: whole-class original-text literal retrieval, snapshot-pinned pages,
  time-range catch-up, independently checked sources and original-chunk playback.
- M4N complete: saved Chinese translation literal search and time-range catch-up,
  full original/translation source verification, snapshot-pinned pagination, explicit
  whole-audio-chunk alignment and bilingual page export without new model calls.
- M4O complete: bounded whole-class original excerpt overview with deterministic
  time-distributed surface-cue selection, missing/empty coverage, source-checked
  original playback, time-range review and private overview/source export.
- M4P complete: original SRT/WebVTT exports from the validated raw snapshot,
  bounded cue conversion, explicit millisecond adjustments/omissions and matching
  full-source JSON audit without model calls.
- M4Q complete: serial source-verified whole-class PCM WAV assembly and continuous
  playback/download, matching chunk-to-output audit, bounded waiting/cancellation
  and preserved sample timing for original subtitles without resampling.
- Boundary re-decoding/semantic stitching,
  abstractive long-class notes and unsupported-language translation, real-device endurance, low-latency streaming and
  representative measured latency/accuracy remain pending.

## M5 — Indian-English ASR evaluation
- M5A complete: offline source-bound corpus/run contracts, fair shared-sample
  multi-engine WER/CER, grounded terminology recall, coverage/failure counts,
  grouped evidence and measured inference real-time factors with bounded CLI.
- M5B complete: explicit local PCM corpus collection, source/model fingerprints,
  durable validated receipts, interrupted-prefix resume, isolated inference and
  original evidence/run/report exports with bounded resources.
- M5B extension complete: read-only verified multi-collection comparison, common-sample
  scoring, retained failure/model/runtime evidence and private offline HTML/JSON exports.
- M5C pending: licensed public Indian-English and consented classroom data,
  human-reviewed references and representative measured engine comparisons.
  Synthetic contract fixtures are not accent accuracy or latency evidence.
- M5B readiness extension complete: single-run read-only evidence reporting,
  all-outcome measured service costs/percentiles, explicit failure costs and
  audited serial replay estimates reused by multi-run comparison. Real sampling,
  native measurements and combined live-pipeline/device acceptance remain pending.

## M6 — Dual-ASR + context correction
- M6A complete: explicit confirmed-label decoding hints for English short recordings
  and periodic captions; course/version/entry references, exact prompt fingerprints,
  bounded tokenizer checks, worker recipe validation and no cross-request hint reuse.
  Paired offline collection pins the same recipe and keeps unprompted baselines.
- M6B complete: explicit durable whole-class recipe binding, immutable English choice
  before inference, course-edit-independent resume, worker/receipt checks, concurrent
  bind/start isolation and historical baseline compatibility.
- Dual-engine provisional/background re-decode, guarded correction and measured accuracy
  improvements remain pending.

## M7 — Live intelligence
- M7A complete: explicit local English-to-simplified-Chinese translation of completed
  ASR text, bounded isolated inference, exact input/chunk fingerprints, separate
  source/translation exports and safe cancellation/invalidation.
- M7B complete: opt-in periodic Chinese translation, serial latest-pending scheduling,
  complete-transcript priority, source-bound bilingual histories and failure/cancel isolation.
- M7C complete: advisory numeric-value review, annotated source/target term and
  quantity presence checks, exact saved evidence and a reproducible local-model smoke corpus.
- M7D complete: source-preserving complete-recording excerpts, bounded time-range
  catch-up, exact timestamp/text verification, audio seek and source-bound JSON export.
- M7E complete: opt-in excerpt-to-course label links, captured-version validation,
  reviewed/original evidence and multi-location display/export without speech correction.
- M7F complete: bounded excerpt selection, request-local course ranking/evidence-size
  reuse, shared Python/browser whitespace fixtures and output-equivalent synthetic timings.
- M7G complete: explicit local classroom archives with source-bound transcript,
  translation/excerpts, search, restart/reopen, workspace restoration, export and
  versioned rename/delete; original audio and provisional histories remain separate.
- M7H complete: exported JSON archive import as a new copy, strict bounded parsing,
  source/evidence checks, safe retries and explicit course-link removal fallback.
- M7I complete: local original-audio reattachment, exact byte/hash verification,
  restored excerpt seeking and stale-selection cleanup; audio remains separately stored.
- M7J complete: local complete-transcript segment search, 50-row pagination,
  stable source indices and timestamp playback with stale-error isolation.
- M7K complete: playback-position highlighting, opt-in filtered page following,
  deterministic overlap/gap handling and indexed timestamp lookup.
- M7L complete: explicit generated Chinese window summaries over committed classroom text,
  replaceable loopback chat provider, bounded killable workers, exact source/citation
  validation, immutable durable receipts, pending-only resume, original replay and export.
  Synthetic contract/HTTP/UI checks establish no native-model quality improvements.
- M7M complete: explicit live capture plans, full committed-chunk ASR and four-chunk
  Chinese summary scheduling, fixed language/hint recipes, serial coalescing, independent
  audio saving, failure/retry/cancel isolation, closed tails and explicit restart.
  Native-model quality and sustained classroom throughput remain unmeasured.
- M7N complete: additional immutable English-to-Chinese opt-in for full committed
  classroom chunks, shared serial recognition/translation/summary scheduling, exact
  raw-source verification, bilingual display with numeric review, explicit skips,
  cache-only restoration and closed-tail bilingual exports. Legacy plans stay disabled.
  Synthetic checks do not establish translation quality or native-model latency.
- M7O complete: separately selected live summary/translation providers, ASR-only
  processing without chat-model configuration, checksummed legacy-plan compatibility,
  saved-plan resume and source-validated latest native text including empty/closed tails.
  Disabled live summaries remain available for explicit closed manual processing.
- M7P complete: live translation/summary generation service errors pause only that
  stage; recognition and the other selected stage continue. Explicit retry rereads
  immutable saved receipts, including late commits. Source/format/read failures and
  ASR failures still stop the model pipeline; recording remains independent.
- M7Q complete: read-only live history navigation for saved raw/bilingual chunks and
  cited summary windows, fixed selected content while capture grows, independent
  cancellation and source checks, model-free reopening and mobile bounded rendering.
  Refresh explicitly discovers new results; missing work is never generated by review.
- M7R complete: source-linked replay from saved live-history originals and summary
  citations after recording ends, bounded 50-row native segment pages, exact chunk/hash
  targets, timestamp overshoot handling and model-free reopening. Shared audio checks
  retain corruption/stale-target isolation; real ASR timestamp accuracy remains unmeasured.
- M7S complete: read-only live-history time filters over frozen saved metadata,
  complete overlapping chunks/windows, bounded literal original-segment keyword
  search and 50-row match pages. Reused normalization/overlap rules preserve original
  IDs, source text, playback targets and independent bilingual/summary evidence.
- M7T complete: local selected-content and all-match TXT/JSON study exports with
  frozen snapshot state, exact receipts, separate whole-chunk translations and
  complete summary citation/original evidence. Reused checked source reads, bounded
  file generation and selection cancellation preserve live recording independence.
- Current-topic detection, cumulative summaries and
  catch-up across provisional or unrecognized audio remain pending.

## M8 — Multimodal alignment
Current slide/screen understanding, equation/diagram references, source-linked notes.

## M9 — Personalization
Professor profiles, learned correction dictionaries and evidence-based fine-tuning only when justified.

## M10 — Local product delivery
- M10A complete: explicit per-feature dependency/configuration presence checks in
  the workspace and offline doctor CLI, redacted structured reports, selected-feature
  exit status, shared ASR requirements and minimal-engine import behavior. Reviewed
  open-source reuse inventory and optional llama.cpp server setup are documented.
  Native package loading, model compatibility, real-device throughput and quality
  acceptance remain separate pending validations.

- M10B complete: free-product admission policy and reviewed MIT/Apache-2.0 public
  weight catalogue; explicit anonymous fixed-version acquisition through the upstream
  Hub SDK, bounded-memory hashing/provenance, no-overwrite publication and failure
  cleanup. No paid API, account credential or cloud fallback is required. Runtime
  routes remain local and never acquire weights. Native lecture quality/latency and
  installation on representative user hardware remain pending acceptance.

- M10C complete: one-command local launcher reusing Uvicorn and setup checks,
  fixed loopback socket reservation, stable default database locations, explicit
  existing-data selection and configured-path preservation, optional required-feature
  gating and read-only checks. A real subprocess verifies course/audio reopening
  across working directories and graceful Linux shutdown. No new dependencies,
  automatic migration/downloads or native-model quality claims. Windows/macOS
  installation and representative device acceptance remain pending.

- M10D implemented: clean-wheel core-runtime CI on Ubuntu/Windows/macOS, installed
  command/source-import checks, packaged asset serving, Unicode/space paths and
  course/original-PCM recovery after restart with completed lifecycle shutdown.
  Native optional packages, microphone and representative user-device acceptance
  remain separate pending work; no model quality/throughput claim follows.

- M10E implemented: explicit bounded local runtime profiles and an exclusive new-file
  creator, stable relative-path resolution, model-setting overrides/explicit disables,
  data-directory precedence and reused loopback-only summary validation. Installed-wheel
  smoke covers profile-driven restart/data recovery. No credentials, automatic profile
  discovery/model downloads or paid fallback; native/device quality acceptance remains pending.

- M10F implemented: explicit selected-service runtime probes reusing isolated ASR,
  translation and loopback summary workers, bounded user PCM input, independent failure/
  timeout statuses and redacted counts/timings. Profile-aware offline doctor and installed
  core checks distinguish presence from actual calls. A Chinese Windows pilot guide
  makes the first user-device test concrete; native/microphone/classroom quality acceptance
  is still pending and no synthetic check certifies it.
