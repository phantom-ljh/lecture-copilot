# 公开课堂字幕测试语料

这条开发工具链把已核查来源的本地视频和英文 WebVTT 转成 ASR 评测清单。
它不需要付费 API、账号密钥或新增 Python 依赖；音频转换使用已有的 FFmpeg。
它不会训练模型，不会自动下载任意网站，也不会把素材随软件分发。

## 当前素材与使用范围

已于 2026-10-08 从 MIT OCW 官方课程页取得 Lecture 1: Algorithms and Computation
的视频下载链接及配套英文字幕。来源目录：
`benchmarks/public-caption-sources/mit-6006-lecture1.json`。

- 官方页：https://ocw.mit.edu/courses/6-006-introduction-to-algorithms-spring-2020/resources/lecture-1-algorithms-and-computation/
- 条款：https://ocw.mit.edu/pages/privacy-and-terms-of-use/
- 材料许可：CC BY-NC-SA 4.0，要求署名、非商业使用及适用的相同方式共享条件。
- 初次导入仅批准非商业本地评测；2026-10-08 后续核查 AI training 条款后，来源目录另批准本地非商业训练，历史报告保持原样。
- 获取时需核查具体素材的单独声明及下载站条款。软件免费并不自动解除材料许可限制。
- 音频、完整字幕和包含字幕原文的 corpus 留在本地；仓库只记录来源、校验值和导入证据。

不得把“字幕公开可见”当作无条件模型发布许可。当前来源的 AI training 条款、
官方字幕接受策略、独立训练片段及实际 CPU 训练见 [监督训练进度](supervised_caption_training.md)。
原有评测片段保留为 holdout，不能同时训练并用于证明训练有效。

## 本地复现（Windows PowerShell）

在项目根目录运行；已有虚拟环境与 FFmpeg 即可。下载链接来自来源目录，不抓取登录、
付费或受保护的资源。下载过程中网络失败应停止，不绕过访问限制。

```powershell
$source = Get-Content .\benchmarks\public-caption-sources\mit-6006-lecture1.json -Raw | ConvertFrom-Json
$folder = '.\storage\public-corpus\mit-6006-lecture1'
New-Item -ItemType Directory -Force $folder | Out-Null
# 如果文件已下载，直接跳过下载步骤，避免重新覆盖。
if (-not (Test-Path "$folder\video.mp4")) { Invoke-WebRequest -Uri $source.media_url -OutFile "$folder\video.mp4" }
if (-not (Test-Path "$folder\captions.vtt")) { Invoke-WebRequest -Uri $source.captions_url -OutFile "$folder\captions.vtt" }
.\.venv\Scripts\python.exe -m lecture_copilot.asr.caption_corpus --source .\benchmarks\public-caption-sources\mit-6006-lecture1.json --media "$folder\video.mp4" --captions "$folder\captions.vtt" --output-dir "$folder\evaluation" --start 120 --start 600 --start 1200
```

输出目录必须不存在。原文件校验不符时导入器停止；不要只改目录中的哈希让它通过，
先检查素材版本和许可。每个片段最多 30 秒，从指定时间之后的第一条完整字幕开始，
片段结束点也对齐完整字幕。指定时间不等于实际片段开始时间。

生成：

- `clip-001.wav` 等：mono 16 kHz PCM16。
- `corpus.json`：兼容现有 EvaluationCorpus，逐片段音频哈希与来源。
- `audio-files.json`：兼容现有 collect 的相对文件路径。
- `import-report.json`：源文件哈希、时间范围、转换步骤、许可与未核验标记。

导入器只接受无重叠、无富文本标记的 plain WebVTT；不支持的内容需明确检查和转换，
不会静默抹掉。说话人标签、音效标签和行分隔保留；因此字幕不是已核验的逐字参考。

## 接入识别评测

本地模型已安装时可运行（模型路径根据本机配置调整）：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.asr.collect "$folder\evaluation\corpus.json" "$folder\evaluation\audio-files.json" --audio-root "$folder\evaluation" --model .\storage\models\whisper-small --output-dir "$folder\asr-run" --run-id mit-lecture1-small --hardware-note "填写本机 CPU 与内存"
```

任何 WER/CER 数字在人工核对字幕之前都只是对公开字幕的暂定比较。直接评分会把
说话人/音效标签计入错误。人工核对须保留原始 corpus 和报告，在新文件记录逐项
修改及核对者，再比较相同参考上的模型结果。此工具不生成英中翻译参考，不能证明
翻译质量，也不能证明印度英语识别效果。

持续翻译吞吐另用 [本地基准工具](local_classroom_benchmark.md)。短片段重复一小时
只能检查排队和长时运行，不能冒充一小时自然课堂测试。

## 本轮验证

视频 107,367,665 字节、字幕 55,718 字节下载成功，实际提取三个片段，总音频
82.78 秒。完整视频字幕结束于约 45 分 33 秒，尚未完成一小时真实模型运行。
不含字幕原文的导入证据：`benchmarks/public-caption-sources/mit-6006-lecture1-import.json`。

84 个相关测试通过（含 FFmpeg 真正转换合成音频、collect 读取兼容、损坏/截断拒绝
及失败清理）。本环境未配置完整原生识别/翻译模型，本轮没有生成真实 WER、吞吐
结论或微调权重。

## 独立的一小时连续素材（2026-10-10）

新增 MIT OCW 8.04 Spring 2013 第一讲：Allan Adams 的 Introduction to Superposition。
官方视频约 76 分钟，配套字幕有 1708 条，末条结束于 4561.74 秒。
视频与字幕已实际下载，保留前 3600 秒连续 PCM，不重复短片段。
来源及许可清单：`benchmarks/public-caption-sources/mit-804-lecture1.json`；
实际字节数、哈希和精确采样截取记录：`mit-804-lecture1-acquisition.json`。

新素材仅用于本地非商业测试，未训练或激活新模型。官方字幕作为识别比较参考，
未声称助手亲自听取整讲。字幕不能验证中文翻译；现场麦克风和一小时墙钟运行
另行验收。带字幕回放命令与评分限制见 [持续回放指南](local_classroom_benchmark.md)。
