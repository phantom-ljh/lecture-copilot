# 新公开视频测试与分句翻译恢复

使用 [MIT 8.04 第二讲](https://ocw.mit.edu/courses/8-04-quantum-physics-i-spring-2013/resources/lecture-2/)
及官方英文字幕，署名 Allan Adams / MIT OpenCourseWare，按 CC-BY-NC-SA-4.0 做非商业评估。
模型继续在服务端运行，用户不需要部署大模型。没有训练、付费推理或真实课堂音频上传。

## 发现与修复

新视频约 80 分钟，已下载完整视频和字幕；连续取前 60 分钟音频，没有重复短片段。
预处理必须先重采样再按 57,600,000 个采样截取：
`aresample=16000,atrim=end_sample=57600000`。采样检查确认 3600 秒。

初次回放完成 12 段后，第 13 段识别成功但翻译失败：模型达到 256 个输出词元，
没有结束符，并重复生成相同内容。旧实现正确拒绝未完成输出，但这种失败会阻断后续字幕。

现在只在缺少结束符时尝试一次标点分句恢复，最多 8 个子句、每个最多 180 个输入词元，
整次结果仍最多 64 段。保留原输入的每个字符、标点和空白，使用同一模型、束宽 2、
相同 256 输出词元上限。子句再次失败即失败，不递归重试、不接收残缺输出，不增加总服务超时。
结果保存原文哈希；恢复分段携带明确标志。字幕、阅读、存档及文字/JSON 导出保留提示：
“译文已分句恢复，请核对术语和句意。”普通输出不受分句恢复影响，合法重复不被过滤。

诊断字段在未恢复时不序列化，保证旧保存结果和既有质量证据的序列化兼容性。
恢复只提高可继续处理的覆盖率，不等于专业词汇或中文语义已经准确。
该具体片段在子句复现中保留了 CERN、LHC、电子及中微子；术语出现不是语义正确率。

## 配对实验结果

实验仅比较现有温度回退与固定温度 0，不更改默认 ASR。
使用同一 small 权重、beam=5、VAD、时间戳恢复和 CPU int8；预热排除、轮换顺序，
共 14 个分散 15 秒片段，583 个参考词，双方覆盖一致，无失败样本排除。

| 指标 | 默认回退 | 温度 0 实验 |
| --- | ---: | ---: |
| 合计服务等待 | 73.453 秒 | 64.543 秒 |
| p95 / 最大等待 | 22.010 秒 | 12.792 秒 |
| 超过 15 秒的片段 | 1 | 0 |
| 分段官方字幕 WER | 23.499% | 23.499% |

13 对原文哈希相同。此单次小样本的合计等待少约 12.1%，没有证明识别正确率提高。
默认解码可使用高温采样，重复运行也可能不同。实验与完整回放及短回归检查共享开发容器，
不是独占硬件测量；不能据此证明网络端到端提速或消除幻觉。
原子结构片段的初次原文包含官方字幕没有的观看结束语，保留为疑似幻觉发现，不自动删改。

## 完整回放状态与验证边界

修复后回放越过原失败段，最后可读日志确认 134/240 段，即 33.5 分钟音频。
随后执行环境连接丢失，无法读取完整回放的最终结果。不能标记新视频一小时完成、
真实墙钟耐久、公网、浏览器或麦克风验收通过。独立原生恢复测试也在失联时无法确认最终状态。

修复阶段完整回归 944 通过、20 跳过、2 个既有警告，约 90.64 秒；
随后新增的配对与延迟统计检查 17 通过。Ruff、差异和修改过的界面 JS 语法检查通过。
执行连接中断后，经 GitHub API 恢复保存代码；CI 需要再核对提交的最终字节。
未合并 main；未改变 ASR 默认模型、准确率参数、采样间隔或联网轻客户端架构。

已完成结果的[精简记录](../benchmarks/public-caption-sources/mit-804-lecture2-progress-and-paired-summary.json)
来自已返回的工具输出。完整原始报告与媒体/字幕哈希清单位于暂时无法读取的工作目录，
不在精简记录中杜撰。恢复后先取回/重跑报告，再决定是否采用候选策略。

## 复现入口

下载以上页面公开提供的视频与 VTT，计算媒体和字幕 SHA256，
按 `CaptionSource` 创建来源清单；字幕不作为识别提示。使用现有服务端模型配置：

```bash
ORT_DISABLE_TELEMETRY=1 python -m lecture_copilot.classroom_benchmark \
  --profile server-profile.json --audio lecture2-full-hour.wav \
  --captions lecture2.vtt --caption-source lecture2-source.json \
  --output repaired-hour.json --chunk-seconds 15

ORT_DISABLE_TELEMETRY=1 python tools/benchmark_asr_temperature.py \
  --audio lecture2-full-hour.wav --captions lecture2.vtt \
  --caption-source lecture2-source.json --model /server/models/asr \
  --output paired-temperature.json

python -m lecture_copilot.replay_metrics repaired-hour.json --output latency-summary.json
```

延迟统计区分处理耗时、音频最后采样到完成、音频最早采样到完成以及连续译文刷新间隔。
最快处理也无法消除分段累计等待。快速串行回放使用模拟到达时间；
需要 `--paced`、真实 HTTP 和浏览器显示时间后才能报告实际端到端延迟。
下一次优先恢复新视频完整报告，补充多次配对、其他学科/口音和中文人工复核；
不能把选择性片段分数当作整课准确率。

## 提交后 CI 状态

[CI 第 166 次](https://github.com/phantom-ljh/lecture-copilot/actions/runs/38066908540)
返回 failure，多个任务无执行步骤，示例任务日志读取返回 404 BlobNotFound。
当前连接未提供明确失败原因，不把它归因为代码、计费或网络中的某一种。
已核对远端 18 个文件内容与恢复保存内容一致，但 CI 没有通过。
PR 已返回草稿；需要执行环境和 CI 恢复后补齐验证，禁止以此前本地检查代替最终 CI。
