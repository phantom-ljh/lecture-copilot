# 无需真实课堂的本地持续翻译测试

`python -m lecture_copilot.classroom_benchmark` 使用已有本地录音调用正式 ASR 和翻译服务。
不会下载模型、创建课程存档或保存识别文字，报告仅保留耗时、数量和状态。
它适合在有本地模型的电脑上进行性能测试；不会测试浏览器、麦克风或翻译准确性。

## 输入与运行

使用有权处理的录音，先转换成单声道 16 kHz PCM16 WAV，最长一小时。
已符合格式的录音无需转换。下面的转换命令不覆盖已有文件：

```powershell
ffmpeg -nostdin -i .\sample.webm -map 0:a:0 -vn -ac 1 -ar 16000 -af "aresample=16000,atrim=end_sample=57600000" -c:a pcm_s16le -n benchmark.wav
```

在原项目目录，停止正在运行的软件后执行，避免争用 CPU。
复用 `.venv`、`local.json` 和已下载模型，先用较短的录音验证入口。

快速连续处理：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.classroom_benchmark --profile local.json --audio benchmark.wav --chunk-seconds 15 --output benchmark-fast.json
```

按原始音频时长投放，模拟持续到达：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.classroom_benchmark --profile local.json --audio benchmark.wav --chunk-seconds 15 --paced --output benchmark-paced.json
```

一小时录音在 `--paced` 模式至少运行一小时，再加最后一段处理时间。
每处理完一段显示进度。按 Ctrl+C 停止后，会尝试清理工作进程并保存已完成部分的统计。
输出文件必须是新文件，已有文件不覆盖；下次更换名称。可用记事本打开 JSON。
改为 `--chunk-seconds 10` 或 `--chunk-seconds 30` 可比较长课模式。两种测试总音频均最多一小时；默认只处理一次，主动添加 `--repeat` 才会循环。

## 阅读报告

| 字段 | 含义 |
| --- | --- |
| status | completed / failed / interrupted；完成不代表准确或实时达标 |
| completed_audio_seconds | 全部所需阶段处理完的音频长度，包括明确跳过翻译的片段 |
| all_chunks_translated | 每一段是否确实完成翻译；空音频、非英语、超限原文使其为否 |
| processing_over_audio_ratio | 已完成片段的总处理耗时 / 音频时长；大于 1 表示这次处理整体慢于输入 |
| chunks_slower_than_audio | 单段处理时间超过其音频长度的次数 |
| max_simulated_completion_delay_seconds | 按串行处理和定时到达计算的最大延迟 |
| max_observed_completion_delay_seconds | 仅 paced 模式：音频段应到达时刻至服务完成的最大实测等待 |
| cleanup_completed | 两个服务的清理是否正常返回 |
| chunks[].translation_decode_recovery_chunks | 成功翻译中使用分句恢复的子段数量；0 表示未恢复。失败、跳过或不提供该元数据的服务不填此字段 |

首条结果还要加上收集首段音频的 10、15 或 30 秒。较低的平均处理比不代表每段低延迟；
应同时看最大等待、失败、跳过片段以及识别/译文质量。报告不含浏览器保存、HTTP 调度、
字幕渲染和摘要开销，也未监测内存；不能代替整条课堂链路的一小时验收。

模型加载、首次调用和后续调用都计入各段处理耗时。工作进程是否复用遵循已有启动配置。
遇到失败或截断音频立即停止，不静默重试或调用其他服务。原始录音保留在用户本机。

## 当前验证

使用可控时钟和替身服务，测试一小时的 360 个 10 秒段、240 个 15 秒段与 120 个 30 秒段，
并验证短尾、迟到、空文本、翻译来源不符、失败、中断、输出防覆盖和清理失败时仍关闭另一个服务。
这些是确定性测试，不是原生模型性能数据。用户暂时无需提供真实课堂录音。

## 只有短录音时的循环压力测试

15 秒规范 WAV 可主动重复 240 次，按原始时长投放约一小时：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.classroom_benchmark --profile local.json --audio sample-15s.wav --repeat 240 --chunk-seconds 15 --paced --output benchmark-repeat-hour.json
```

`--repeat` 范围为 1–360，总音频不超过一小时；重复时原录音至少一秒。
如果输入为 20 秒，`--repeat 180` 才对应一小时。不要凭文件名判断长度。
跨重复边界的采样会按顺序接续，因此可能出现人为句子衔接；这种音频只适合压力测试。
报告保留 `source_audio_seconds`、`repeat_count` 和 `repeated_input`，
`representative_classroom_verified` 固定为否。重复一种声音不能证明跨学科、口音或
自然课堂准确率，也不验证麦克风和浏览器链路。

## 比较串行与有界并行

新增 `--overlap-translation`，让翻译上一段时识别下一段。默认仍串行。
使用同一音频、模型、分段和是否 paced 的设置，分别输出到不同新文件：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.classroom_benchmark --profile local.json --audio benchmark.wav --chunk-seconds 10 --paced --output benchmark-serial-10s.json
.\.venv\Scripts\python.exe -m lecture_copilot.classroom_benchmark --profile local.json --audio benchmark.wav --chunk-seconds 10 --paced --overlap-translation --output benchmark-overlap-10s.json
```

先用短音频检查，再决定是否延长；串行和并行分开运行，软件也先关闭。
本模式不增加收费依赖或改变模型，两个模型同时工作可能争用 CPU、内存，不能预设一定更快。
第一次调用含模型加载；建议重复比较并交替运行顺序，避免只比较一次冷启动。

| 字段 | 含义 |
| --- | --- |
| scheduling_policy | serial 或 bounded-two-stage-overlap；与网页持久化调度分别标记 |
| max_observed_asr_completion_delay_seconds | paced 模式：片段预定到达至英文识别完成的最大等待；两种模式均有 |
| max_observed_completion_delay_seconds | paced 模式：片段预定到达至所需阶段完成的最大等待 |
| chunks[].asr_completion_elapsed_seconds | 从回放开始至这一段英文识别完成的时间 |
| chunks[].completion_elapsed_seconds | 从回放开始至这一段完成的时间 |
| chunks[].translation_queue_wait_seconds | 仅并行：英文完成至翻译实际开始的等待，含前一段尚未完成的时间 |
| asr_completed_audio_seconds | 仅并行：成功识别的音频量，可能大于全部阶段完成量 |
| service_work_over_audio_ratio | 仅并行：两阶段调用耗时之和 / 已尝试片段的音频量；阶段可能重叠，不能当作吞吐比 |

快速并行回放仅给出实际总耗时与各段完成时间，不生成串行模拟延迟；
只有 paced 模式给出实际到达延迟。关注逐段等待是否增加，不只看最大值。
失败和主动停止时保留部分统计；没有完成翻译的后续原文不会计作整段完成。

每阶段最多一个调用，另保留一段待翻译原文；不会预先提交整堂课任务或保存原文。
上一段翻译失败时，正在执行的识别可能仍会完成，但不再启动新任务。
Ctrl+C 后需等正在执行的翻译调用结束或触发原有服务超时，再关闭服务和保存报告；
线程本身不能强制终止原生调用。生产识别/翻译服务的进程超时策略保持。

这套回放采用内存背压；网页模式可以从已保存回执继续识别更多后续英文，两者调度并不完全一样。
工具不包含音频保存、HTTP、摘要、麦克风或浏览器界面，也没有验证翻译质量，
因此即使完成一小时回放，也不能宣称一小时课堂端到端验收通过。

自动化覆盖慢翻译期间英文推进、来源拒绝、失败/中断后收尾、PCM 重复边界与短尾、
360 段等量回放和真实 spawn 翻译工作进程在线程中复用及关闭。替身推理不构成真实模型性能结果。

## 带官方字幕的连续视频回放

新参数 `--captions` 和 `--caption-source` 必须成对提供。来源清单沿用
[公开字幕语料](public_caption_corpus.md) 的 CaptionSource 格式，字幕 SHA256 必须匹配；
不匹配、字幕时间轴不足、重复输入或超长录音均拒绝。

```powershell
$env:ORT_DISABLE_TELEMETRY = '1'
.\.venv\Scripts\python.exe -m lecture_copilot.classroom_benchmark --profile local.json --audio hour.wav --chunk-seconds 15 --captions captions.vtt --caption-source .\benchmarks\public-caption-sources\mit-804-lecture1.json --output hour-caption-report.json
```

音频若从视频中途开始，追加 `--caption-offset 起点秒数`。转换时用明确的
采样数上限；部分 FFmpeg 构建的 `-t 3600` 会多输出几个采样，软件仍拒绝超过一小时。
命令不验证原视频到 WAV 的转换来源，操作者必须保留视频哈希和提取记录；
报告明确标记原视频哈希只是清单声明，并另记录实际回放 WAV 的哈希。

识别器只接收音频，不读取字幕或用字幕纠正原文。评分包装器在结果返回后按字幕
中点把字幕归入半开音频分段，使用原有规范化及编辑距离规则生成分段词错率。
这会受到字幕标签、删改、时间偏移及句子被切开的影响，不能等同于全文全局 WER
或人工核验准确率。结果保留每段边界跨越数量、成功/失败/未尝试状态，
失败片段不拿空文本伪造成功评分；平均分必须结合覆盖看。

JSON 不含字幕原文和识别内容，只有来源、哈希、词数、错误数与耗时。
评分开销包含在 ASR 等待内。英文字幕不提供中文参考，中文完成不代表含义准确。
快速模式完成一小时真实音频不等于一小时墙钟稳定性；通过后仍需 paced
服务回放和浏览器麦克风实测，按 [现场实测步骤](real_world_pilot.md) 逐步延长。

识别适配器在导入 faster-whisper/ONNX Runtime 之前设置
`ORT_DISABLE_TELEMETRY=1`，并关闭已导入运行库的遥测 API。此开关按官方
[隐私说明](https://github.com/microsoft/onnxruntime/blob/main/docs/Privacy.md)
阻止 1DS 上传器、事件和持久标识符创建；Windows 的旧 ETW 后端另用 API。
如果调用方先自行导入并启动 ONNX Runtime，软件不能撤回已经发生的初始化事件；
因此开发者回放命令也显式在进程启动前设置该变量。

## 原生模型与持久化 API 的短集成测试

开发者有本地素材和模型时可显式执行：

```powershell
$env:ORT_DISABLE_TELEMETRY = '1'
$env:RUN_NATIVE_CLASSROOM_TEST = '1'
$env:NATIVE_CLASSROOM_AUDIO = (Resolve-Path .\hour.wav).Path
$env:LECTURE_COPILOT_ASR_MODEL_PATH = (Resolve-Path .\storage\models\whisper-small).Path
$env:LECTURE_COPILOT_TRANSLATION_MODEL_PATH = (Resolve-Path .\storage\models\opus-mt-en-zh).Path
.\.venv\Scripts\python.exe -m pytest -q tests/test_native_classroom_capture.py
```

需要开发测试依赖。测试取前 30 秒，两段 15 秒音频，调用正式 ASR/翻译服务
和 FastAPI 处理函数，使用隔离的临时 SQLite，核查来源、保存、关闭、导出和
重新打开后的缓存回执；不会下载模型，不把原文/译文加入仓库。
它通过 TestClient 的进程内 HTTP 传输，不能证明浏览器、TCP 或麦克风行为，
也不证明原文/中文语义正确。默认普通回归跳过该项，必须主动设置环境变量。

## 定位原生识别尖峰

新产生的原生识别结果可包含 `decode_timing`：首次解码（含 VAD 和原生迭代）与时间戳恢复重试分别计时。旧保存结果缺少字段仍可读取；两个阶段耗时不能超过总推理时间，重试计时必须绑定保留的原始超界识别证据。串行及重叠回放只导出这些数值，不导出识别内容。

上一轮一小时录音仍是旧版本证据，不能把新增诊断当作重新测试。当前回放输入上限仍为一小时；本轮两小时扩展针对采集和持久化，尚无新的两小时真实模型成绩。

## 中断时保留统计

服务端长测可主动添加 `--checkpoint-dir 新目录`，逐段原子保存无文字统计，
并行模式也保存已完成英文、待翻译状态。输入音频哈希与正常结束的复核结果随文件记录。
详情见[检查点指南](replay_checkpoints.md)。检查点不是续跑状态，不改变用户端模型部署要求。
