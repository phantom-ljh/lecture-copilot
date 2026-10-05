# Free local model catalogue — M10B

Reviewed 2026-10-05. All entries use public weights and local inference, without a
required paid API, subscription or account. License review applies to these exact
versions, not every model published by the same organization. Original sources and
course evidence stay separate from inference output. No native quality, accent
accuracy, memory fit or classroom throughput is asserted by this catalogue.

| Feature | Public model / exact revision | Weight license | Local runtime |
| --- | --- | --- | --- |
| Recognition | [Systran/faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120), `536b0662742c02347bc0e980a01041f333bce120` | MIT, declared in preserved README model card | Existing faster-whisper/CTranslate2 CPU int8 adapter; multilingual Whisper, FFmpeg |
| English → Chinese | [gaudi/opus-mt-en-zh-ctranslate2](https://huggingface.co/gaudi/opus-mt-en-zh-ctranslate2/tree/dcd22168f08b99dd34c62bc2195e31dc2f04e90b), `dcd22168f08b99dd34c62bc2195e31dc2f04e90b` | Apache-2.0, converted card and [upstream Helsinki-NLP](https://huggingface.co/Helsinki-NLP/opus-mt-en-zh) | Existing Marian CTranslate2/SentencePiece CPU int8 adapter |
| Optional Chinese summary | [Qwen/Qwen2.5-1.5B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/tree/91cad51170dc346986eccefdc2dd33a9da36ead9), `91cad51170dc346986eccefdc2dd33a9da36ead9`; `qwen2.5-1.5b-instruct-q4_k_m.gguf` | Apache-2.0; preserve README and LICENSE | Separately run MIT llama.cpp server; existing loopback adapter and citation checks |

Recognition weights are about 484 MB; the optional summary GGUF is about 1.12 GB,
plus tokenizers/cards, other models and packages. These are download sizes, not
runtime RAM measurements. Installation temporarily stages files on the same disk.
No GPU purchase is part of the setup. Hardware, internet access and electricity
remain resources of local use; no model provider charges are incurred by this path.

The optional SDK [download API](https://huggingface.co/docs/huggingface_hub/guides/download)
is reused instead of implementing another HTTP downloader. Its
[Apache-2.0 license](https://github.com/huggingface/huggingface_hub/blob/main/LICENSE)
and public anonymous file access were checked before adoption. Hosted inference,
PRO subscriptions and paid endpoints offered by upstream are not used.

See [installation commands and failure behavior](local_setup.md). `list --json` is
offline and does not import optional inference engines or the download SDK.
`install` accepts only the three reviewed entries, fixed file lists and revisions;
there is no arbitrary remote-code execution or model repository option. A successful
receipt means files were acquired and checked, not that inference/quality passed.
Model inference is still explicit through existing app controls. Small summary
weights may not produce acceptable lecture summaries; representative real-model
acceptance is still pending, and source/citation validation remains mandatory.
