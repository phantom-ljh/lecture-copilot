# Roadmap

## M0 — Bootstrap
Engineering skeleton, test baseline, project rules.

## M1 — Course Context Builder v0.1
Upload and parse course files; retain file/page/slide provenance; expose structured output.

- M1A complete: upload inspection, signatures, size limits, hash and provenance models.
- M1B complete: lazy Docling adapter, element normalization, multi-location provenance,
  structured tables and deterministic/core-contract tests.
- M1C complete: real-format synthetic smoke tests, bounded subprocess parsing API,
  per-file errors and explicit native PDF limitations.
- Next: context extraction from parsed course material and a usable upload interface.
  OCR/complex PDF layout and exact XLSX sheet/cell mapping remain pending.

## M2 — Context extraction
Topic map, glossary, acronyms, entities, formulas and course profile.

- M2A complete: stateless context build API, explicit heading map, source-grounded
  glossary/acronym candidates, existing formula elements, phrase hints and content
  fingerprint. Conflicts and parser limitations remain visible.
- Next: upload/context review UI and persistent course workspaces. Semantic topic
  inference, entities and inferred profiles remain pending.

## M3 — Retrieval
ASR phrase index plus semantic retrieval index; context-pack versioning.

## M4 — Live audio + benchmark harness
Microphone pipeline, VAD, recording stability, benchmark framework.

## M5 — Indian-English ASR evaluation
Evaluate multiple engines on public Indian-English data and real consenting samples; compare WER, terminology accuracy, latency and robustness.

## M6 — Dual-ASR + context correction
Fast provisional transcript plus accurate background re-decode and guarded correction.

## M7 — Live intelligence
Chinese translation, current-topic detection, rolling summaries and “what did I miss?” queries.

## M8 — Multimodal alignment
Current slide/screen understanding, equation/diagram references, source-linked notes.

## M9 — Personalization
Professor profiles, learned correction dictionaries and evidence-based fine-tuning only when justified.
