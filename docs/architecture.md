# Architecture

## Layers

### 1. Ingestion
Converts source files into a normalized structured document while retaining provenance and layout metadata.

### 2. Context
Builds the Course Context Pack: course profile, topic map, glossary, acronyms, entities, formulas, and source map.

### 3. Retrieval
Maintains separate indexes for ASR context and semantic knowledge retrieval.

### 4. ASR
Pluggable live and accurate recognition engines. Raw output remains immutable; corrections are stored as derived annotations.

### 5. Intelligence
Translation, rolling summaries, topic tracking, uncertainty handling, and source alignment.

The current source-preserving notes adapter implements a replaceable `NotesExtractor`
interface. It selects complete native ASR segments; API/client provenance checks
reject altered quotes or metadata. It does not implement generative summarization
or use course context as a replacement for uncertain speech.

### 6. UI/API
Course creation, file upload, context build status, live session view, and review tools.

## Course Context Pack
A versioned artifact derived from course materials. Minimum fields:
- course profile
- document/source inventory
- page/slide map
- topic map
- glossary
- acronyms
- named entities
- formulas
- ASR phrase hints
- retrieval chunks with provenance

## Transcript data model principle
Store separately:
- raw_asr_text
- corrected_text
- correction_reason
- confidence
- source_context_used

The system must never erase the raw recognizer output.
