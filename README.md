# Lecture Copilot

## 私人课堂首版交付

首版按浏览器连接服务端的私人工作区交付，提供可重建 wheel 发布包、配置生成器与 HTTPS 诊断命令；见 [首版安装说明](docs/pilot_release.md) 和 [五轮交付计划](docs/five_round_delivery_20261025.md)。当前尚未提供公网服务，多用户隔离、真实一小时验收和摘要质量门槛仍未完成。

## 联网客户端开发进度

第 3e 次优化修正真实课程大纲的目录误提取：121 个误判术语改为 120 个可追溯主题。另一节会计课完成 18 次模型调用（1 次超时），相关选词仍未改善识别，见 [课程资料与新对照](docs/round3e_course_material_quality_20261022.md)。

第 3d 次优化加入本堂课术语勾选、严格预算校验和不可变绑定，避免界面按课件顺序自动取前 16 词；见 [课堂术语范围](docs/round3d_scoped_hints_20261022.md)。本轮未测量准确率改善，提示仍为实验功能。

第 3c 轮完成正式 small 的 12 次会计片段推理：无提示参考 WER 7%，16 个通用术语提示为 12%，未晋升提示策略；对照工具现在保留拒绝/超时等失败分母，见 [正式模型提示实测](docs/round3c_formal_hints_20261021.md)。

第 3b 轮加入快速预览课程提示保护：对已出现质量退化的固定模型/短音频/零温度组合明确拒绝提示，保留音频和恢复通路；见 [保护范围与验证](docs/round3b_hint_quality_20261019.md)。未晋升新的识别配置。

第 3 轮已完成 24 个印度英语物理片段及 6 个会计片段的四组推理，加入逐段回执和可执行分组质量门槛。base.en 虽快约 65%，会计字幕 WER 却由 8.5% 升到 15.5%，未晋升默认配置；见 [口音与术语对照](docs/round3_asr_quality_20261019.md)。参考核验与产品验收仍未完成。

收尾第 2 轮已完成原生候选回放：同一 120 秒输入的平均双语帧到达间隔由 15.65 秒降至 5.22 秒，正式归档 WER 均为 7.50%。配置、完整对照和限制见 [识别与调度实测](docs/round2_asr_scheduling_20261019.md)；后续按 [7 轮收尾计划](docs/finalization_plan_20261019.md) 验收。

新下载 MIT 第 3 讲完成原生模型对照，新增默认关闭的英语预览模型独立配置；见 [新视频实测与加速配置](docs/new_lecture3_native_20261017.md)。

新增默认关闭的实验性临时双语字幕，每 3 秒尝试刷新，稳定字幕独立归档。
临时英文现在可先显示、中文随后补上；实现与开源参考见 [流式设计记录](docs/streaming_design_review.md)。
新增来源校验的增量预览上传，避免重复发送重叠音频；见 [协议与验证](docs/incremental_preview_audio.md)。
正式识别或翻译繁忙时，临时预览会暂缓并在后续窗口恢复；见 [并发实测与优先策略](docs/preview_formal_priority_20261017.md)。
短暂断线后先核查已保存字幕再恢复，中文预览中断时保留已核验英文；见 [网络波动恢复验证](docs/network_jitter_recovery_20261017.md)。
已修复多次独立断网耗尽整场恢复次数的问题；见 [连续使用中的重复断网测试](docs/repeated_network_outages_20261017.md)。
上传回执丢失时先核查已保存音频，完整性已连接真实存储后端验证；见 [音频上传恢复实测](docs/capture_upload_recovery_20261017.md)。
进度读取改为批量查询并压缩响应，保留来源校验。
开启方法、原生模型实测与待验证边界见 [临时字幕说明](docs/provisional_captions.md)。
见 [当前进度](docs/development_status_2026-10-10.md) 与 [合并查询验证](docs/combined_caption_progress.md)。

用户端无需安装模型：识别和翻译运行在 HTTPS 服务端，浏览器负责音频采集与字幕显示。
本轮已加入私人工作区登录与联网启动检查；部署和测试边界见 [联网说明](docs/network_browser_client.md)。
保留原有免费模型、字幕优先调度和两小时采集容量；尚未部署公共服务。

Context-first AI lecture assistant for multilingual, multi-discipline classes and meetings.

## Product principle

The intended product learns the course context before listening. Users upload lecture
slides, notes, tutorials, syllabi and related files to build a Course Context Pack.
The workspace extracts and reviews source-linked context. Experimental, explicitly
enabled confirmed-term hints now enter English recognition; translation remains
unprompted. Improvement in accuracy requires
representative benchmarks, not merely the presence of a context pack.

## Engineering baseline

The original Milestone 0 established:

- FastAPI backend skeleton
- Course domain model
- Health endpoint
- Modular boundaries for ingestion, context, retrieval, and ASR
- Tests and development conventions

Current providers remain replaceable; native engines are optional dependencies.

Current development includes M1C: upload inspection and a subprocess-isolated
`POST /api/v1/ingestion/parse` endpoint for PDF, PPTX, DOCX and XLSX. Generated files
of all four formats are verified end to end. PDFs currently use their native text
layer, with explicit warnings; scanned documents require future OCR support.

M2A adds `POST /api/v1/context/build`: a stateless rule-based builder that turns
parsed documents into a source-linked heading map, glossary/acronym candidates,
existing formula entries and ASR phrase hints. Candidates require review; semantic
inference is pending. See the
[context contract](docs/context_contract.md) for inputs, evidence and limitations.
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

## Run the current local product

The [classroom acceptance guide](docs/classroom_acceptance.md) describes real
Indian-English sampling and the read-only single-run ASR quality/service timing
report. It distinguishes measured call costs from simulated backlog; real native
quality and combined live-pipeline readiness remain pending.

The default product runs locally without paid APIs or subscriptions.
Use the [free model catalogue and installer](docs/free_models.md) and
the [local setup guide](docs/local_setup.md) for installation, model directories,
optional llama.cpp summary service and Windows/Linux commands. The workspace now has
the `python -m lecture_copilot` / `lecture-copilot` startup command: fixed loopback
serving, stable home-folder data defaults, explicit existing-directory selection and
required-feature checks. The explicit local profile creator saves model/data paths
for repeated `--profile` startup without resetting shell variables; see the setup guide.
Existing Uvicorn data users should select their original
absolute storage directory; no migration occurs. The workspace has
an explicit per-feature configuration check; `python -m lecture_copilot.doctor`
provides the same redacted report from the terminal. Checks do not load models or
certify accuracy. See [open-source reuse decisions](docs/open_source_reuse.md).

## Local development

首次 Windows 本机实测请看 [短流程指南](docs/windows_pilot.md)：安装免费本地模型，
显式试运行并检查麦克风。`python -m lecture_copilot.runtime_probe` 的报告区分
配置存在与调用完成；课堂识别/翻译质量和持续运行能力仍需要实测。

```bash
python -m pip install -e '.[dev]'
pytest
uvicorn lecture_copilot.main:app --reload
```

For real parsing and generated-format tests, install `.[dev,smoke]` instead.
Open `http://127.0.0.1:8000/` for the local course workspace: upload files, build
context, search candidates, inspect original quotes and export JSON. Results are
saved explicitly to local SQLite storage and can be reopened after refresh.
Glossary/acronym confirmations and edits retain original evidence and revision history.
See [the saved-course contract](docs/course_storage.md). See [the workspace guide](docs/workspace_ui.md).
M3A adds course-scoped lexical search and current reviewed phrase hints, exposed
in the saved-course workspace. See [the retrieval contract](docs/retrieval_contract.md).
M4A adds local microphone recording/playback/download and an offline transcript
WER/CER scoring CLI. Audio stays in the page until explicit upload.
See [the audio capture guide](docs/audio_capture.md).
M4B connects explicit recording uploads to bounded FFmpeg normalization and a local
faster-whisper adapter. It returns raw text/segments with source and model fingerprints.
A real local-model smoke test passes. M4C adds explicit opt-in periodic cumulative
WAV previews, sequential request scheduling, complete-recording final transcription
and raw revision exports. See [periodic captions](docs/live_captions.md).
M4D reuses a lazy isolated model process between requests, with timeout/crash
recovery and lifespan cleanup. See [the worker guide](docs/warm_worker.md).
M4E bounds previews to the newest 30 seconds, records sample ranges/coverage gaps
and exports schema-2 raw history. This limits repeated audio work as a recording grows.
M7A adds explicit offline English-to-simplified-Chinese translation of completed
transcripts, separate original/translated output and provenance-preserving JSON
exports. See [translation setup and boundaries](docs/translation_contract.md).
M7B adds opt-in automatic translation of periodic English captions, latest-source
scheduling, final-transcript priority and combined raw/translated history. See
[automatic translation](docs/live_translation.md).
M7C adds advisory numeric review to both translation panels and an offline annotated
term/quantity presence harness with preserved real-model smoke evidence. See
[quality checks and limitations](docs/translation_quality.md).
M7D adds complete-recording excerpts and time-range catch-up, quoting original ASR
segments with verified source indices/timestamps, original-audio seek and combined
source/excerpt exports. It supplies no generated course facts and does not certify
ASR accuracy or important-point coverage. See [the excerpt contract](docs/notes_contract.md).
M7E optionally links excerpts to confirmed course labels and extracted headings/formulas,
with saved source quotes/locations and captured course-version checks. These are literal
label matches, not semantic verification or automatic transcript correction.
M7F reduces repeated excerpt-selection and course-linking work, with deterministic
output comparisons, shared browser/server Unicode matching fixtures and
[reproducible synthetic timings](benchmarks/notes_efficiency.json).
M7G adds explicit local classroom archives: save completed transcripts with optional
translation/excerpts, search/reopen after refresh, restore into the workspace, export,
rename and delete with version checks. Optional original-audio attachments can
be explicitly saved to the local service; JSON backups still need separate audio.
See [archive behavior and storage limits](docs/session_archives.md).
M7H adds bounded JSON archive import as a new copy, with strict field/source checks,
safe retries and explicit removal of unavailable historical course references.
M7I adds local original-audio reattachment with exact size/SHA-256 verification,
restoring playback and excerpt seeking without uploading or changing saved text.
M7J adds local literal search over completed transcript segments, bounded pagination
and timestamp playback without changing full-text exports or saved results.
M7K adds playback-position highlighting and optional page following, with explicit
gap/overlap behavior that preserves original ASR timestamps.
M4G adds explicitly saved, byte-verified original-audio attachments for completed
archives, automatic verified playback after refresh and transactional quota/deletion.
M4H adds a separate opt-in classroom recorder with independent 30-second PCM WAV
segments, a two-hour sample ceiling, sequential durable uploads, bounded backpressure,
partial-tail preservation and verified segment playback/recovery after refresh.
See [classroom capture behavior and limits](docs/classroom_capture.md).
M4I adds explicit serial recognition of closed classroom captures, immutable source-bound
per-chunk raw results, restart/refresh recovery, missing-only continuation and bounded
reading with classroom sample-offset timestamps and original-audio seek. See
[the classroom transcription contract](docs/classroom_transcription.md).
M4K adds source-bound per-chunk English-to-Chinese translation, explicit resume and
bilingual JSON/TXT exports. See [the classroom translation contract](docs/classroom_translation.md).
M4L adds durable per-chunk original excerpts and whole-class JSON/TXT review exports
through the API and classroom page, including source verification, resumable progress,
per-chunk original-audio seeking and bounded downloads. See
[the classroom notes contract](docs/classroom_notes.md). M4M adds whole-class literal
original-text search, snapshot-pinned pagination, time-range catch-up, audio seeking
and source-verified current-page JSON; see [the search contract](docs/classroom_search.md). Boundary re-decoding/semantic stitching,
real-device endurance, low-latency streaming, guarded correction and rolling summaries
remain pending.
See [the transcription contract](docs/transcription_contract.md) for model setup.
API documentation remains at `http://127.0.0.1:8000/docs`.

M6B adds explicit [durable course-term binding](docs/asr_course_hints.md#m6b-durable-whole-class-binding)
for whole-class English recognition. Confirmed labels and course version are frozen before
inference and survive editing, restart and partial-queue resume. Starting English without
binding freezes the baseline. Raw results and JSON exports preserve the exact recipe;
representative Indian-English accuracy measurements remain pending.

Whole-class raw transcript exports are available in the classroom transcription panel
as JSON evidence or UTF-8 TXT, with explicit missing/empty chunks and interrupted state.
They contain saved text only, without new model calls; see [the contract](docs/classroom_transcription.md).


The M5A [multi-run ASR evaluation contract](docs/asr_evaluation.md) now adds
source-bound corpus/run comparisons, shared-success WER/CER, term retention,
failure coverage and grouped inference timing. The included
[synthetic fixture](benchmarks/asr_evaluation/report.json) tests the contract only;
representative Indian-English model evaluation remains pending.

M5B adds the [explicit local ASR corpus collector](docs/asr_collection.md), with
verified PCM inputs, pinned local model/configuration, committed-prefix resume and
private original evidence exports. The [verified comparison command](docs/asr_comparison.md)
checks multiple collection receipts and exports a standalone HTML report with
shared-sample scores, full failure coverage and model/runtime provenance. Real Indian-English corpus measurements remain
pending; synthetic worker tests are not native-model performance evidence.

The classroom search panel now also searches [saved Chinese translations](docs/classroom_bilingual_search.md),
with corresponding original speech text, audio-chunk replay, full coverage states
and source-bound bilingual page export. Translation results are timed by audio
chunk; translated sentences do not yet have aligned timestamps.

Choose [whole-class original excerpt overview](docs/classroom_overview.md) to review
up to 24 unchanged original sentences distributed across the saved audio timeline,
with full sources, coverage/omission counts and original-chunk replay. Selection
uses explicit surface heuristics; it does not generate a rewritten class summary.

M6A adds [explicit confirmed-course ASR hints](docs/asr_course_hints.md) to short
recordings and periodic captions, preserving the exact local decoding recipe in raw
results and paired offline collection plans. Defaults stay unprompted; dual-engine
routing and measured accent improvements remain pending.

M7L adds [generated Chinese rolling summaries](docs/classroom_summaries.md) over
closed classroom transcripts, in independent four-chunk windows. Each point cites
verified native segments with original-audio replay. An explicitly configured loopback
chat model supplies generation; saved evidence, refresh/resume and JSON exports work
without a model. Citation validation does not certify the generated claims.
Cumulative class summaries and native-model quality evaluation
remain pending.

M7M adds opt-in recognition and Chinese summaries during whole-class recording: fixed
language/course-hint plans, committed full-chunk ASR, four-chunk summary windows, serial
metadata-coalescing scheduling, model-failure isolation from audio saving, closed-tail
completion and explicit pending-only restart. See [setup and live contracts](docs/classroom_summaries.md#opt-in-processing-during-capture).
Synthetic verification does not establish native-model accuracy or sustained latency.

M7N adds [opt-in Chinese translation during whole-class recording](docs/classroom_translation.md#m7n--opt-in-translation-during-whole-class-recording).
The immutable capture plan, serial model pipeline, source-verified bilingual display,
explicit eligibility counts and cached restart reuse existing separate raw/translation
receipts. Old live plans keep translation off; semantic quality and throughput need real-model evaluation.

M7O makes live summaries optional and adds a source-validated latest native transcript
view. Recognition needs only local ASR; translation additionally needs its own provider,
and selected summaries need the loopback chat provider. Immutable saved options govern
resume, while legacy plans retain their previous summary choice without byte rewrites.
See [selected providers and native text](docs/classroom_summaries.md#m7o--selected-providers-and-latest-native-text).

During automatic classroom recording, the saved-history panel lets you revisit
original/bilingual chunks and cited summary windows without stopping the microphone.
Refresh discovers saved results; choosing earlier content stays fixed while new
results arrive. Review verifies source receipts, reads only saved evidence and works
without configured models after reopening. See [classroom summaries](docs/classroom_summaries.md).

Saved live history also exposes paginated original segment times and direct replay
from raw sentences or summary citations after recording stops. Replay reuses the
verified local audio player; no model is needed to review saved results. See
[history playback](docs/classroom_summaries.md#m7r--source-playback-from-history).

History can be narrowed by classroom time, and the selected original audio chunk
can be searched by literal keyword without model calls. Matching sentences retain
their original IDs and full text; summary windows crossing the range remain complete.
See [local history filters](docs/classroom_summaries.md#m7s--local-history-time-and-segment-filters).

Reviewed live-history content can be downloaded as readable TXT or source-bearing
JSON, including whole bilingual chunks, cited summary windows and all matched
original sentences across pages. Exports reuse checked local receipts without
HTTP/model calls; open recording snapshots are explicitly labelled. See
[study exports](docs/classroom_summaries.md#m7t--local-study-exports-from-reviewed-history).

For licensed public-caption development data, the
[local corpus importer](docs/public_caption_corpus.md) converts reviewed-source
media and plain WebVTT into source-bound ASR evaluation samples. Subtitle references
remain unreviewed, with explicit license/provenance and evaluation-only status;
importing data does not train a model or verify classroom endurance.

[Publisher-caption supervision](docs/supervised_caption_training.md) accepts official
captions through an explicit policy, preserves audio-bound review revisions and
protects held-out time ranges. An optional CPU last-decoder-layer Whisper trainer
has completed a two-step native smoke run. The same-lecture held-out WER did not
improve; no trained model is activated in the classroom application.

[Experimental bounded overlap](docs/classroom_parallel_processing.md) lets new
English recognition proceed while Chinese translation waits, including when the
next audio arrives after translation has started. Each stage owns at most one job;
source validation, cancellation and saved-result recovery remain enforced. CPU
contention and real long-session latency need measurement before default adoption.

The classroom recorder now offers opt-in 10-second segments for one hour (360 chunks),
while keeping the 15-second default and 30-second long-class option. Capture, recovery,
indexes and whole-audio assembly support the expanded count with existing byte/duration
quotas. This reduces segment collection wait; native throughput, accuracy and actual
one-hour classroom endurance still require verification. See
[the current pilot guide](docs/classroom_pilot_quickstart.md).

Local audio replay also supports `--overlap-translation` to compare bounded two-stage
processing against the default serial benchmark. Both paced modes report ASR and
final completion waits; overlap reports queue wait separately. This is a local
service test, distinct from the browser's durable-receipt pipeline. See the
[comparison guide](docs/local_classroom_benchmark.md).

Replay can compare recognition against hash-bound official WebVTT captions,
without feeding references to ASR or exporting transcript text. Segmented error
counts and boundary limitations remain separate from throughput. An independent
MIT 8.04 video provides continuous one-hour audio; source receipts are in
`benchmarks/public-caption-sources/mit-804-lecture1*.json`. Native recognition
disables ONNX telemetry before runtime import. See the [replay guide](docs/local_classroom_benchmark.md)
and [video-to-microphone pilot steps](docs/real_world_pilot.md).

The second MIT video now has a completed 240-chunk native hour replay, bounded
translation recovery receipts and two repeated ASR policy comparisons. See
[measured results and their limits](docs/public_video_native_validation.md).

Canonical capture PCM now passes strict length/format checks and copies without launching FFmpeg; other audio retains normal decoding. A bounded local paired alignment experiment records performance and caption quality together and leaves the default policy unchanged. See [comparison evidence and reproduction](docs/short_asr_alignment_comparison.md).

Long server replay runs optionally accept `--checkpoint-dir NEW_DIRECTORY` to retain
atomic, text-free progress snapshots if the process stops. Snapshots bind the WAV
hash and distinguish pending, partial and finalized measurements. They do not
resume inference or establish classroom endurance. See
[checkpoint usage and evidence limits](docs/replay_checkpoints.md).

The [English candidate code audit and encoder-reuse measurements](docs/encoder_reuse_native_20261017.md)
document licensed upstream reuse for timestamp-alignment retries, same-weight
native comparisons, caption error rates and the limits of the observed speedup.

An [opt-in short English text-decoding pilot](docs/short_text_decode_native_20261017.md)
compares recognition errors and processing time together, including a previously
timed-out preview and the cost of explicit word alignment.

[Native VAD retention diagnostics](docs/vad_retention_native_20261018.md)
record the amount of audio retained and preserve a rejected low-threshold pilot,
including sparse-caption regressions and the unchanged production policy.

[Optional preview startup preloading](docs/preview_startup_warmup_native_20261018.md)
moves model initialization before readiness and measures first captions separately
from server startup and subsequent requests, with matching ASR/MT output hashes.

忙碌后保留最新音频并限次恢复的实验选项默认关闭；见
[字幕忙碌恢复、受控对比及验证边界](docs/preview_busy_recovery_20261018.md)。

新增默认关闭的服务端增量 ASR 实验接口与 CPU 在线模型适配器，支持会话隔离、
音频包去重、断流检测和端点刷新；尚未切换课堂 UI。
见 [开源语音识别调研、实现与验证](docs/open_source_asr_20261018.md)。

新增声学计算预热、短英语正式转写选项与共享 ASR 通道，用原生 MIT 回放验证
错误率、超时和积压；新模式仍需显式启用，未全局替换默认解码。
见 [本轮问题定位、修复与实测边界](docs/native_asr_tuning_20261018.md)。

新增独立预览模型与解码策略配对工具，以及同正式配置的 300 秒双语链路复测；
保留较小模型退化、独立片段未加速和完整字幕刷新结果，默认配置不变。
见 [预览模型与刷新间隔复测](docs/preview_cadence_20261018.md)。
