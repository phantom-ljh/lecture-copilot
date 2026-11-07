# AGENTS.md

## Mission
Build a reliable context-first lecture copilot that works across disciplines and accents, with Indian English as a first-class benchmark target.

## Engineering rules
- The product must be free to use: no required paid API, subscription, cloud service,
  license key or purchased GPU. Default client is a browser connecting to an HTTPS service; inference runs on the server,
  and users must not be required to install large models on their computers.
- Before adopting upstream code or weights, check both software and model licenses,
  public acquisition and runtime requirements. Record sources and pinned model versions.
  Never silently fall back to paid services when downloads or server inference fail.
- Keep ingestion, context, retrieval, ASR, translation and summarization replaceable behind interfaces.
- Never let course context silently overwrite uncertain speech; preserve raw and corrected transcripts separately.
- Preserve document provenance: file, page/slide, section and element type.
- Prefer deterministic tests for parsing and data models before adding model-dependent tests.
- Do not couple the core domain model to one LLM, embedding model, vector DB or ASR provider.
- User-uploaded course material is private by default.
- Add benchmark evidence before claiming one ASR engine is better for an accent or subject.

## Branching
Use feature branches and pull requests. Keep main releasable.
