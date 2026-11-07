# 官方字幕监督、修订回灌与 CPU 训练

本轮按用户 2026-10-08 的指示，把 MIT 发布的英文字幕接受为训练参考，
记录为 `publisher-caption-accepted`。这是一项监督数据策略，不是我们已听过所有
音频的声明；不会改写原始材料的 `reference_reviewed=false`。

## 已完成与实测结果

- 从已下载课堂视频另取 3 个完整字幕片段：2 个训练、1 个开发。
- 保留上轮 3 个评测片段；训练/开发与这些片段之间至少留 30 秒。
- 已实际在 CPU 上用 Whisper tiny.en 完成两步 AdamW 参数更新。
  只更新最后一层解码器（2,365,824 个参数），编码器及其他解码器层冻结。
  更新前后层参数哈希不同，训练权重单独保存，没有激活到用户端。
- 开发片段 token loss 从 3.0922 降到 3.0580。
- 训练前后在保留的 82.78 秒音频上各实际识别一次；相对官方字幕的 WER 均为
  11 / 226 ≈ 4.87%，**没有观察到准确率改善**。
- 114 项相关测试通过；原生训练与真实素材转写另外完成。

这只证明小规模训练链路运行。开发/评测片段仍出自同一讲座，可能共享讲者、术语
和录音环境，不构成跨课堂独立验证；也无法排除预训练语料重合。
没有确认印度英语效果、英中翻译质量或一小时连续运行。英文字幕只提供 ASR
监督，不能直接教会中文翻译。

基线转写使用 Transformers 4.57.1、CPU 两线程、greedy、无 VAD，最多生成 128
个 token；测得的解码用时不包括模型加载和音频预处理，不是生产 faster-whisper
的 beam=5/VAD 服务吞吐。本轮生产适配器在当前容器发生原生 SIGBUS，三次基线
调用全部失败；保留失败回执，另用 PyTorch 做研究比较，没有修改应用的生产引擎。
PyTorch 比较产生了 generation config 与 attention mask 提示，结果限定为开发检查。

## 数据与模型许可

2026-10-08 核查 MIT 官方现行条款：
https://ocw.mit.edu/pages/privacy-and-terms-of-use/#permitted-use-of-ai-training

其 AI training 条款明确列出：除个别声明外允许 AI 训练；保留作者署名、非商业使用，
衍生模型/纳入训练材料的系统分发须遵循 CC BY-NC-SA 4.0 或兼容 CC 条款。
来源目录现在批准本地非商业训练。之前的 import 报告保留当时仅批准评测的历史。
不会把官方字幕的公开性当作无条件商业授权，不把原视频或完整字幕提交仓库。

训练基座：`openai/whisper-tiny.en`，固定 revision
`87c7102498dcde7456f24cfd30239ca606ed9063`；获取时模型卡标注 Apache-2.0，
原始 OpenAI Whisper 代码为 MIT。保留基座模型卡和来源，不把转换版模型卡的 MIT
标签当成所有模型文件的统一许可声明。

- Transformers 4.57.1：Apache-2.0，https://github.com/huggingface/transformers/blob/v4.57.1/LICENSE
- PyTorch 2.6.0：BSD 风格许可和组件声明，已核查安装包自带 LICENSE，
  https://github.com/pytorch/pytorch/blob/v2.6.0/LICENSE
- 训练只在本地 CPU 上进行；无付费服务、必购 GPU、账号密钥或托管训练需求。
- 输出包含 OCW 署名、修改说明和许可链接。权重目前仅为本地实验产物，未分发。

来源、校验值及不含音频/字幕原文的结果位于
`benchmarks/public-caption-sources/mit-6006-lecture1-training-evidence.json`。

## 字幕有争议时

`python -m lecture_copilot.asr.supervision triage` 接受同一音频来源的识别结果，标记
字幕/模型中的相邻重复、识别差异及失败。差异清单带片段哈希、来源时间范围、
官方参考和每个模型的输出；不会自动认定 MIT 或模型正确，也不会自动改字幕。

复核应回放该音频，并结合对应视频判断实际说出的词。看课件或另一模型输出只能
辅助，不能单独充当听取原音频的证据。本轮没有直接听取音频的接口，所以没有
伪造 `assistant-audio-review` 修订；3 个片段的差异仍待音频复核。

确认后用新 JSON 文件提交修订（以下是格式说明，不是真实修订）：

```json
{
  "schema_version": "1",
  "corpus_sha256": "原始 corpus 的 fingerprint",
  "revisions": [{
    "sample_id": "clip-001",
    "audio_sha256": "被回放音频的 SHA256",
    "original_reference_sha256": "原字幕 UTF-8 文本的 SHA256",
    "replacement": "实际核对后完整片段的逐字转写",
    "reviewer": "实际复核者",
    "method": "human-audio-review",
    "reviewed_at": "2026-10-08T15:00:00+08:00",
    "evidence_note": "回放范围、争议词、修改依据；听不清的内容不猜测"
  }]
}
```

助手确实听取音频后才可用 `assistant-audio-review`；它不冒充人工核对。
修订必须绑定原 corpus、音频和原字幕哈希。导出时保留 `original_reference`、
替换版本、复核方式和依据。计划里的 `disputed_ids` 若没有对应音频复核记录，
导出和训练入口都会拒绝。修改或核对失败不覆盖已有数据；另存新版本再训练。

## 开发者本地复现

先用 [公开字幕导入器](public_caption_corpus.md) 获取源视频和字幕。
按新来源目录再导入 `--start 300 --start 900 --start 1500`，输出到新的
`storage/public-corpus/mit-6006-lecture1/training-candidates`。
从目录导入报告读取 `corpus_sha256`，建立 `SupervisionPlan`：

- `reference_policy`: `publisher-caption-accepted`；`usage`: `noncommercial-local-training`。
- `decision_note`: 官方字幕接受策略、许可与日期。
- `train_ids`: `clip-001`、`clip-002`；`development_ids`: `clip-003`。
- `heldout_media_sha256`、`heldout_ranges`: 上轮 evaluation/import-report.json 的源哈希和 ranges。
- `separation_seconds`: 30；`disputed_ids`: 需要音频复核的片段 ID，当前为空。

在项目根目录（PowerShell）：

```powershell
$folder = '.\storage\public-corpus\mit-6006-lecture1'
.\.venv\Scripts\python.exe -m lecture_copilot.asr.supervision export --corpus "$folder\training-candidates\corpus.json" --audio-files "$folder\training-candidates\audio-files.json" --import-report "$folder\training-candidates\import-report.json" --plan "$folder\supervision-plan.json" --audio-root "$folder\training-candidates" --output "$folder\supervised-v1"
# 如有已核对修订，上述命令追加 --reviews 新修订文件.json，且换一个新的输出目录。
```

训练是开发者工具，不要求普通用户安装。请建立独立虚拟环境，避免训练用
Hugging Face Hub <1 与应用模型下载工具的 Hub >=1 依赖冲突。
使用 Python 3.12；不要在正在运行课堂应用的虚拟环境里安装训练依赖：

```powershell
py -3.12 -m venv .venv-training
.\.venv-training\Scripts\python.exe -m pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu
.\.venv-training\Scripts\python.exe -m pip install -r requirements-training.txt
.\.venv-training\Scripts\python.exe -m pip install -e .
```

通过 `huggingface_hub.snapshot_download` 匿名获取上述固定 revision，
只选 safetensors、模型/生成/预处理配置、tokenizer 文件和 README；不要获取
pickle 权重或 TensorFlow/Flax 权重。训练命令只加载已下载的本地文件，不自动联网。
可以使用如下 Python 脚本获取到新的本地目录：

```python
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id="openai/whisper-tiny.en",
    revision="87c7102498dcde7456f24cfd30239ca606ed9063",
    local_dir="storage/models/whisper-tiny.en-training",
    allow_patterns=["README.md", "model.safetensors", "config.json", "generation_config.json",
                    "preprocessor_config.json", "tokenizer.json", "tokenizer_config.json",
                    "special_tokens_map.json", "added_tokens.json", "merges.txt", "vocab.json",
                    "normalizer.json"],
    token=False, max_workers=2,
)
```

```powershell
.\.venv-training\Scripts\python.exe -m lecture_copilot.asr.train_whisper --dataset "$folder\supervised-v1\dataset.json" --base-model .\storage\models\whisper-tiny.en-training --output-dir "$folder\training-smoke-v1" --steps 2 --max-seconds 180
```

输出新模型及不含字幕的 `training-report.json`。输入哈希/切分/修订失配、音频损坏、
标签超长、非有限损失或参数未更新都会失败；不会默默截断标签。
`--max-seconds` 在 optimizer step 之间检查，**不是整条命令的硬超时**；不包括加载、
开发损失与保存。步骤上限 100，默认 2；先做烟雾测试，不对长训练效果作保证。

下一步需要独立讲座与更大训练集，做相同解码配置的训练前后 WER、速度和长时内存
比较。通过后才考虑转换 CTranslate2 和选择性接入用户端；本轮不改变既有课堂流程。

本轮额外检查了视频 1210 秒的实际画面：板书可支持第三个评测片段中的 K 和归纳
假设语境，但不能确认实际说出的填充词；因此仅记录视觉辅助证据，未据此改字幕。
