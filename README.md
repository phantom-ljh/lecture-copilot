# Lecture Copilot

Context-first AI lecture assistant for multilingual, multi-discipline classes and meetings.

## Product principle

The system learns the course context before listening. Users upload lecture slides, notes, tutorials, syllabi, and related files. The resulting Course Context Pack improves transcription, terminology handling, translation, topic tracking, and summarization.

## Initial scope

Milestone 0 establishes the engineering baseline only:

- FastAPI backend skeleton
- Course domain model
- Health endpoint
- Modular boundaries for ingestion, context, retrieval, and ASR
- Tests and development conventions

No ASR model is coupled to the core package yet.

Current development has reached M1B: upload inspection and a Docling parsing adapter
with normalized document output. The adapter is verified against Docling's core
document model; full-engine file conversion and a parse HTTP endpoint are pending.
See [the ingestion contract](docs/ingestion_contract.md) for supported mappings and limitations.

## Planned milestones

1. Course Context Builder v0.1
2. Document ingestion and page/slide-preserving parsing
3. Glossary, acronym, entity, formula and topic-map extraction
4. Retrieval index and Course Context Pack
5. Live microphone capture + ASR benchmark
6. Indian-English robustness benchmark and dual-ASR routing
7. Context-aware transcript correction
8. Live translation and rolling summaries
9. Slide/screen alignment and multimodal lecture understanding
10. Professor-specific adaptation

## Local development

```bash
python -m pip install -e '.[dev]'
pytest
uvicorn lecture_copilot.main:app --reload
```
