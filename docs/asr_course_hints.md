# M6A: explicit local course-term decoding hints

## Fast-preview support boundary

The pinned `asr-preview-en-base` weights reject explicit course hints when zero-temperature decoding is enabled and audio is at most 15 seconds, in both text and timestamp modes. The worker returns a typed, redacted error; no hidden unhinted retry or successful receipt is produced. Unhinted requests can reuse the same warm process. See [evidence and recovery](round3b_hint_quality_20261019.md). Other profiles remain experimental. Whole-class bindings are immutable: change the server model or start a new unhinted capture rather than rewriting the saved recipe.

The product starts from reviewed course materials. This experiment connects those
materials to recognition without treating course text as speech or verified answers.
It does not establish improved Indian-English accuracy. Obtain licensed/consented
representative recordings and human-reviewed references before claiming improvement.

## User flow

Save a course and confirm/edit its glossary or acronym entries. In the short-recording
panel select English and explicitly enable “使用已确认的课件术语辅助英文识别”.
The option starts unchecked. It applies to manual recognition, periodic preview
recognition and the complete-recording final request. A course version captured at
recording start is required; later course edits produce HTTP 409 rather than silently
using a newer pack. Recognition may complete against its original pinned snapshot
if editing occurs during inference. Results retain that snapshot's version.

Users can switch the option after recording and explicitly recognize the same local
audio again. Download a baseline first if both results are needed; re-recognition
replaces the current displayed result. Live histories retain each original response.
Switching hint mode invalidates dependent displayed translation/excerpts through the
existing transcript lifecycle. The separate durable classroom chunk pipeline uses
the explicit binding below and does not inherit this short-recording option.

## M6B: durable whole-class binding

Open a saved course with confirmed labels and a stopped/interrupted, nonempty classroom
recording. Select English, then explicitly choose “将当前课程术语绑定本堂课英文识别”. The
server checks the current course version and persists the exact bounded recipe in the
capture database. Opening a course alone never binds it. A stale version returns 409;
no usable confirmed labels returns 422. The recording keeps the original recipe even
after course editing/deletion, page refresh or process restart. Every subsequent English
chunk uses that same recipe, including retry and timestamp recovery. Chinese and automatic
language requests remain unprompted. Translation/excerpts consume the saved native text.

`POST /api/v1/captures/{capture_id}/decoding-hints` accepts JSON `course_id` and
`course_version`. Captures and transcript indexes expose `decoding_hints`; indexes also
expose `decoding_locked`. The first English attempt freezes an unprompted choice if no
recipe was explicitly bound, even when inference fails. Legacy English receipts also
lock the unprompted choice. Binding and starting inference share a SQLite write lock,
so races select one choice for the entire class. Retrying the identical binding is
idempotent; changing a locked choice returns 409. To compare baseline and hinted class
recognition, create separate captures from the same original WAV chunks.

The private recipe row has a 16 KiB budget, a checksum and a capture foreign key. Reads
compare the choice with the first committed English receipt; missing/swapped/corrupt
recipes fail closed. New worker receipts must echo exactly the frozen recipe before
they can be saved. Capture deletion removes the recipe and prevents late workers from
recreating it. Per-chunk and whole-class JSON retain the recipe beside native results,
with existing source hashes and raw-text preservation. No course content is uploaded
to an external service, and these synthetic contract checks establish no accuracy gain.

## API and selection

`POST /api/v1/audio/transcribe` accepts multipart `use_course_hints` (default false).
True requires `language=en`, `course_id`, `course_version` and at least one usable
confirmed entry. Missing/unconfirmed hints or non-English mode return HTTP 422
before model work. Course version mismatches return HTTP 409.

The deterministic `confirmed-labels-v1` policy:

- Uses effective human-confirmed glossary/acronym **labels only** in stable original
  entry order; latest reviewed labels replace older labels.
- Excludes unconfirmed candidates, headings, formulas, definitions and acronym expansions.
- Collapses label whitespace, skips control/format characters and labels longer than
  120 characters, and deduplicates using Unicode NFKC/case folding.
- Selects at most 16 labels and a comma-separated prompt of at most 400 characters.
  Entries exceeding a limit are omitted explicitly; a later short label may still fit.
- Retains course ID/version/name/content fingerprint and each label's category/index.
  Those references identify original source evidence in the course pack and review history.

The resulting `decoding_hints` contains `policy`, `course`, `phrases`,
`prompt_sha256` and `omitted_count`. `prompt_sha256` hashes the exact UTF-8
comma-separated labels passed to the provider (excluding its native leading space).
This records decoding input, not evidence that every term was spoken or recognized.
The JSON recipe can be downloaded separately using “下载识别术语配置”.
Imported recipe files are explicit caller inputs, not authenticated confirmation certificates.

The faster-whisper adapter maps this provider-neutral recipe to `hotwords`, which
applies at each internal decoding window even with `condition_on_previous_text=False`.
It checks the local tokenizer's actual token count (including the leading space) and
rejects inputs that would reach the native half-context truncation boundary. It does
not silently trim a selected recipe. Timestamp-alignment retries receive the same
recipe. Ordinary requests omit hotwords entirely. The engine remains local-only;
this change adds no external speech, course or transcript upload.

## Evidence and compatibility

Raw segment text remains unchanged after decoding, `raw_text` is the exact segment
concatenation and `corrected_text` remains null. Hints can bias native recognition;
“raw” means native output, not a verbatim certification. Workers must echo precisely
the requested recipe; omitted, unexpected or changed recipes fail closed. Warm
workers reuse model weights, and never reuse another request's hint recipe.

Older results without `decoding_hints` read as null; saved original checksums are
still verified against stored bytes. Existing archive import may remove an unavailable
course link, but keeps the historical decoding recipe as evidence of model input.
Restoring an archive does not trigger recognition. Original audio, bilingual exports
and raw histories retain their established source checks and bounds.

## Paired evaluation

Run the existing collector twice on exactly the same corpus/audio mapping/local model,
using distinct run IDs and output directories. Add the downloaded recipe only to the
hinted run:

```bash
python -m lecture_copilot.asr.collect corpus.json audio-files.json \
  --audio-root private-audio --model local-model --output-dir baseline \
  --run-id baseline --hardware-note 'same CPU and runtime'
python -m lecture_copilot.asr.collect corpus.json audio-files.json \
  --audio-root private-audio --model local-model --output-dir hinted \
  --run-id hinted --hardware-note 'same CPU and runtime' \
  --decoding-hints asr-decoding-hints.json
python -m lecture_copilot.asr.compare corpus.json audio-files.json \
  baseline hinted --audio-root private-audio --output-dir comparison
```

Collection plans pin the entire recipe, independent of the free-form configuration
note. Completed receipts must match it; changing/removing the recipe blocks resume.
The comparison report retains baseline/hinted plans, shared-success WER/CER/term
retention, excluded/failure coverage and runtime evidence. No model winner is inferred.
Use course-specific corpora; one recipe is applied to every sample in its collection.
Never derive prompts from held-out reference transcripts: that would contaminate evaluation.


## 本堂课明确选词（2026-10-22）

课堂“更多选项”现在列出当前课程的已确认术语/缩写，默认不勾选。
开启课堂术语提示或绑定已保存课堂前，必须选择本节课相关词。
课程版本变化、切换或清空课程会清空选择；同一版本的界面刷新事件保留选择。
既有课堂绑定不可改动，恢复继续使用持久化配方。短录音工具仍保留原有独立开关。

`POST /api/v1/captures/{id}/live-plan` 和 `POST .../decoding-hints` 新增可选字段：

```json
{"hint_items": [{"category": "glossary", "item_index": 3}]}
```

引用随 `course_id`、`course_version` 一起提交，服务端从已确认的当前版本读取文字，
不接受调用者输入提示文字。范围为 1–16 个不同引用；同义规范化标签重复、未确认/越界引用、
不可用字符、单词条超过 120 字符或合计超过 400 字符均返回 422，整个请求不绑定。
按原始课程条目顺序生成配方，未选词不算 `omitted_count`；明确选词不静默截断。
未传该字段的旧客户端仍沿用已确认前 16 词策略，需原有显式 opt-in；`[]` 不代表回退。
实时计划在关闭提示时携带 `hint_items` 也返回 422。

配方仍保留课程版本、指纹、类别、条目索引和提示 SHA，原始课件来源可据此追溯。
此功能仅控制提示范围，并未证明 WER 改善；此前通用词表回退结果仍适用。
