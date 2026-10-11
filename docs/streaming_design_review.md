# 实时字幕实现参考与两阶段预览

## 本轮接入的软件行为

临时字幕请求现在可使用 `stream=true`。服务端先返回 `transcript` 帧，
然后返回 `completed` 帧；中文翻译不再挡住英文显示。浏览器默认请求此协议，
仍接受旧服务器的完整 JSON 响应。帧使用 UTF-8 NDJSON，客户端累计解码预算
仍为 3 MiB，最多两帧，校验顺序、完整结束、音频哈希和翻译原文绑定。
翻译阶段不能改变第一帧的识别结果。每帧均通过校验后才用 textContent 显示。

两帧不是逐词识别：现有 ASR 仍处理 3/6/9 秒窗口，稳定课堂仍用原分段。
临时英文展示期间，页面显示“中文翻译中”。停止或正式字幕覆盖该范围后，
迟到的英文、中文和错误响应都不能恢复临时面板。

服务端保留一个不排队的临时处理名额，贯穿识别、发送与翻译。
传输断开时，活动推理线程仍完成/超时后再释放名额，避免把未结束的推理
当成已经取消而接纳重复任务。音频预算、5 秒接收期限、15 秒 ASR 和
10 秒翻译期限保留。响应禁止缓存，并设置 `X-Accel-Buffering: no`；
部署者仍需沿用 [代理关闭缓冲配置](network_browser_client.md)。

临时运行时新增一条内存翻译缓存：完全相同原文才命中，最多 64 KiB，
6 秒后不再使用，不因命中续期。缓存结果经过模型校验并返回独立副本；
原文变更或翻译失败不会返回不匹配的翻译。它不落盘，关闭运行时清空。
缓存过期数据在下次请求或关闭时释放，最多始终只有一条。

开启步骤见 [临时字幕说明](provisional_captions.md)。没有加入付费调用、
新模型下载、GPU 要求或客户端大模型。本轮也没有改变稳定识别默认值。

## 参考实现与许可审查

读取日期：2026-10-11。参考代码与本轮实现区分如下：

| 项目 | 已检查来源 | 结论 |
| --- | --- | --- |
| ÚFAL WhisperStreaming | 固定提交 `6da90b44b7e50d79695e68166d2a2c7609c75abb` 的 LICENSE 与 whisper_online.py | MIT；本轮阅读 HypothesisBuffer 和 OnlineASRProcessor，借鉴确认/临时结果分离及有限缓冲思路，没有复制该模块或接入其 API 后端 |
| ÚFAL SimulStreaming | 提交 `077ea37d5ab4ff98bc567e4507f140dc4e5d5ad6` 对应当前 README 与 LICENCE.txt | 当前文件为 MIT；README 推荐 GPU，大模型 CPU 实时性能不足，因此未接入其权重或运行栈 |
| Kyutai STT | 官方项目与模型卡 | 属于真正的流式模型候选；本轮未下载、未采用、未声称在当前 CPU 上达标，完整依赖与运行资源仍需评估 |
| OpenAI 实时语音服务 | 官方介绍与公开接口文档 | 公开接口设计可参考；本轮没有获得或复制 GPT 实时语音模型内部代码，也没有接入收费服务 |

WhisperStreaming 采用连续假设的共同前缀来确认输出，并依据已确认片段裁剪缓冲。
当前 ASR 结果只有片段时间戳，不能直接把片段拆词后假装拥有可靠词级时间戳。
所以本轮没有把 LocalAgreement 直接套到归档文本，也没有宣称已实现其完整算法。
下一步若接入词级增量确认，需保留原始假设、确认依据和音频范围，并做错误率对照。

来源链接：

- [WhisperStreaming 固定源码](https://github.com/ufal/whisper_streaming/blob/6da90b44b7e50d79695e68166d2a2c7609c75abb/whisper_online.py)
- [WhisperStreaming 许可](https://github.com/ufal/whisper_streaming/blob/6da90b44b7e50d79695e68166d2a2c7609c75abb/LICENSE)，另保留 [许可副本](upstream/whisper-streaming-LICENSE.txt)
- [SimulStreaming](https://github.com/ufal/SimulStreaming/tree/077ea37d5ab4ff98bc567e4507f140dc4e5d5ad6)
- [Kyutai 官方 STT](https://kyutai.org/stt/)
- [OpenAI 官方实时接口介绍](https://openai.com/index/introducing-the-realtime-api/)

MIT 许可不要求购买代码使用权，但不代表自动获得免费硬件托管。
稳定生产模型沿用此前已记录的免费权重和版本。

## 验证边界

本轮新增流式协议、缓存与断开连接测试，并运行已有回归。
原生模型数值记录见
[本机 HTTP 测试](../benchmarks/public-caption-sources/mit-804-lecture2-staged-preview-native.json)。
该测试使用真实 loopback TCP、HTTP 和现有识别/翻译权重，不包含真实 TLS、
认证、浏览器音频采集或远程网络。前一轮已独立验证认证与来源绑定，
两轮结果不能合并成一次真实 HTTPS 实测。

英文第一帧与完整双语帧的时间差，只表示免去的翻译等待。
中文仍需识别完成后才能翻译，采集窗口时间也仍存在。
因此不能从本轮两帧协议宣称达到亚秒对话、提高识别准确率或完成一小时
流式预览耐久测试。浏览器环境缺少 Chromium，该项继续保持未验证。

本轮命令行原生测试结果（同一请求的两阶段时间，采集时间额外计算）：

| 输入窗口 | 英文第一帧 | 双语完成帧 | 英文免去的等待 |
| --- | --- | --- | --- |
| 首次冷启动，3 秒 | 2.957 秒 | 3.561 秒 | 0.604 秒 |
| 6 秒 | 2.095 秒 | 2.222 秒 | 0.127 秒 |
| 9 秒 | 2.357 秒 | 2.509 秒 | 0.153 秒 |
| 后续 9 秒窗口 | 2.242 秒 | 2.364 秒 | 0.121 秒 |
| 完全重复上一窗口 | 2.174 秒 | 2.174 秒 | 小于 0.001 秒，命中翻译缓存 |

重复窗口仍重新识别，缓存只跳过翻译。该组数据只覆盖 12 秒媒体窗口，
不能估计所有课程、口音或长时负载。源码和模型许可检查没有代替准确率评测。

可复用的管理员测试命令：

```bash
python tools/benchmark_preview_stream.py \
  --audio /path/to/licensed-16khz-mono-pcm.wav \
  --asr-model /path/to/whisper-model \
  --translation-model /path/to/translation-model \
  --source-id approved-sample \
  --model-versions-reference acquisition.json \
  --output /path/to/new-report.json
```

该脚本使用开发依赖 httpx 和已安装的 uvicorn，绑定随机 loopback 端口，
只测试开头 12 秒，不下载模型或媒体，不覆盖报告。
报告仅含时长、哈希和结果状态，不包含字幕、音频或模型内容。
测试使用临时数据库路径，确认预览未创建归档，并在退出时停止测试服务器。
