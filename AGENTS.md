# AGENTS.md

## Mission
Build a reliable context-first lecture copilot that works across disciplines and accents, with Indian English as a first-class benchmark target.

## Engineering rules
- Keep ingestion, context, retrieval, ASR, translation and summarization replaceable behind interfaces.
- Never let course context silently overwrite uncertain speech; preserve raw and corrected transcripts separately.
- Preserve document provenance: file, page/slide, section and element type.
- Prefer deterministic tests for parsing and data models before adding model-dependent tests.
- Do not couple the core domain model to one LLM, embedding model, vector DB or ASR provider.
- User-uploaded course material is private by default.
- Add benchmark evidence before claiming one ASR engine is better for an accent or subject.

## Branching
Use feature branches and pull requests. Keep main releasable.
