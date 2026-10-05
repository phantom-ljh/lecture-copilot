# Open-source reuse decisions

Reviewed upstream GitHub sources on 2026-10-05. Prefer maintained dependencies and
public adapter interfaces; copy source only when necessary, preserving upstream
copyright/license, exact source revision and modification history. Current engine
implementations already run through dependencies or a separate server. This
milestone adds no newly vendored upstream implementation and no new dependency.

| Component | Reuse in this project | Upstream license/source | Boundary |
| --- | --- | --- | --- |
| Docling Slim | Existing document converter and structured document API | [MIT](https://github.com/docling-project/docling/blob/main/LICENSE); [minimal extras](https://github.com/docling-project/docling/blob/main/docling/.agents/skills/docling/references/slim-packaging.md) | Opt-in native-text/Office conversion; preserve page/slide sources; OCR pending |
| faster-whisper | Existing local WhisperModel adapter | [MIT](https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE); [public examples](https://github.com/SYSTRAN/faster-whisper/blob/master/README.md) | Local weights, isolated workers, original text kept independently of course hints |
| CTranslate2 | Existing local Marian inference engine | [MIT](https://github.com/OpenNMT/CTranslate2/blob/master/LICENSE) | Explicit English-to-Chinese adapter; source text/hash and separate receipts |
| SentencePiece | Existing translation tokenizer | [Apache-2.0](https://github.com/google/sentencepiece/blob/master/LICENSE) | Exact source preservation and tokenizer fingerprints |
| llama.cpp | Optional separately run local summary server, setup guide added | [MIT](https://github.com/ggml-org/llama.cpp/blob/master/LICENSE); [server API](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) | Existing loopback chat adapter; bounded JSON and independent source/citation validation; native integration unmeasured |

Installed distributions retain their own licenses. Model weights, converted model
artifacts, FFmpeg builds and transitive packages have separate license obligations;
this table is the engine-reuse decision record, not a complete redistribution SBOM.
Project optional dependency ranges remain in `pyproject.toml`. Public examples
inform integration; no third-party UI, persistence format or generated transcript
is treated as trusted course evidence.

For future reuse, retain the project's replaceable provider boundaries and contracts:
raw recognition must stay separate from corrections, sources must remain traceable,
and classroom materials must stay private. Real accent accuracy, translation quality
and sustained classroom speed require measured representative evidence regardless
of which open-source engine supplies inference.
