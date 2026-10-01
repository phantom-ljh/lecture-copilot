# Product Specification v0

## User problem
During lectures or meetings, users may not be able or willing to follow every sentence. Generic transcription systems struggle when speech contains strong accents, specialist terminology, formulas, case names, accounting vocabulary, or references to slides such as “this equation”.

## Product thesis
Pre-load course materials, compile them into a structured Course Context Pack, then use that context to improve every downstream stage: ASR candidate selection, terminology correction, translation, topic tracking, rolling summaries, source alignment, and post-class notes.

## Supported domains
The architecture must remain domain-neutral. Initial acceptance testing will include at least:
- quantitative/scientific material
- accounting/business material

Law, finance, management and other lecture-heavy domains should not require architectural changes.

## Core user flow
1. Create course/workspace.
2. Upload PDF/PPTX/DOCX/XLSX and optional images.
3. Build Course Context Pack.
4. Review detected course structure and glossary.
5. Start a live session.
6. System transcribes, translates, tracks topic, summarizes, and links speech to source material.
7. User receives structured post-session notes with provenance.

## Non-goals for early milestones
- Perfect OCR for handwritten boards
- End-to-end mobile apps
- Professor-specific model fine-tuning
- Autonomous attendance or surveillance
