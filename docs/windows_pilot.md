# 第一次 Windows 本机实测

已有模型和虚拟环境、准备测试最新课堂分支：先看[测试版更新与 5–10 分钟课堂试用](classroom_pilot_quickstart.md)。

现在需要在你的实际电脑上验证原生依赖、模型加载和麦克风。自动测试已经覆盖
三个系统的核心安装包启动与数据恢复；它不能代替这一步。先做识别和翻译，摘要可后加。
全程使用免费本地 CPU 模型；不需要付费 API、账号或购买 GPU。

## 1. 准备项目与环境

从 GitHub 仓库选择 **Code → Download ZIP**，解压到一个固定目录，在该目录打开
PowerShell（目录里应能看到 `pyproject.toml`）。已保存的数据和模型不要删除。
需要 Python 3.11–3.13（建议 3.12）和 PATH 中的 FFmpeg；先确认：

```powershell
py -3.12 --version
ffmpeg -version
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install ".[asr,translation,models]"
```

无需激活脚本或调整 PowerShell 执行策略。遇到安装错误先停止，把错误信息发回来；
不要反复重装或改用付费接口。首次安装依赖/公开权重需要联网，后续推理在本机进行。
下载量和 CPU 推理速度取决于模型与电脑；存在的模型无需重新下载。

## 2. 下载模型并保存配置

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.free_models install asr --directory storage/models/whisper-small
.\.venv\Scripts\python.exe -m lecture_copilot.free_models install translation --directory storage/models/opus-mt-en-zh
.\.venv\Scripts\python.exe -m lecture_copilot.profile --output local.json --asr-model storage/models/whisper-small --translation-model storage/models/opus-mt-en-zh
.\.venv\Scripts\python.exe -m lecture_copilot.doctor --profile local.json --require asr --require translation
```

安装器使用已审核的固定版本免费公开模型；不覆盖已有目标。已有模型请直接在
配置创建命令里使用原目录。已有 `local.json` 也不覆盖，直接复用或选择新配置文件名。
配置检查通过只表示依赖/文件存在，尚未证明模型能加载。配置里保存了本机路径，请勿公开。
数据默认保存在用户主目录的 `LectureCopilot`；已有课程请指定原来的数据目录，见
[启动配置说明](local_setup.md)，不要因更换目录误以为数据丢失。

## 3. 试运行模型，随后测试麦克风

先运行一次翻译：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.runtime_probe --profile local.json --feature translation
.\.venv\Scripts\python.exe -m lecture_copilot --profile local.json --require asr --require translation
```

浏览器打开 `http://127.0.0.1:8000/`。允许麦克风，录制并回放约 10–20 秒英语，
例如先读下面这段，再尝试一句你的课程术语：

> Revenue increased from one hundred to one hundred and twenty dollars.
> No increase in costs was reported.

明确执行识别和英译中文，检查原文、数字、否定和专业词。使用工作区的录音下载功能，
把原始文件保存到项目目录。浏览器通常输出 WebM/Opus，也可能输出 Ogg/M4A，
不要只修改扩展名伪装成 WAV。在另一个 PowerShell 窗口把实际输入路径填入下面命令，
显式转换最多前 30 秒，再试运行：

```powershell
ffmpeg -nostdin -i .\sample.webm -map 0:a:0 -vn -ac 1 -ar 16000 -t 30 -c:a pcm_s16le -n sample.wav
.\.venv\Scripts\python.exe -m lecture_copilot.runtime_probe --profile local.json --feature asr --audio sample.wav
```

短音频命令仅接受 0–30 秒、16 kHz 单声道 PCM16 WAV，最多 1 MiB。转换命令的
`-n` 不覆盖已有 WAV，原录音保持不变；转换报错时先停止，不要运行下一条命令。
不要上传无权使用的课堂录音。试运行报告不包含原文/译文/模型路径；原音频仍留在本地。
`completed` 只代表本次调用完成，不能证明听写正确，也不能证明长时间课堂稳定。
首次加载可能较慢，超时会停止工作进程；Ctrl+C 可中断。退出码含义见安装说明。

## 4. 把结果发回来

若旧安装在包含中文的路径下报 SentencePiece `source.spm: No such file or directory`，
但 Python 可以读取同一文件，请更新软件后重试。当前适配器使用 Python 读取每个
最多 8 MiB 的非空分词模型字节，再交给 SentencePiece；指纹由同一份已加载字节计算。
三系统 CI 已配置真实 SentencePiece 和合成分词模型的中文/空格路径加载检查，
该检查不验证原生 CTranslate2、实际翻译质量或课堂性能。

请提供：CPU 型号、内存、Windows 版本、两次试运行输出、麦克风录音是否能回放，
以及数字/否定/专业词有哪些明显错误。可以只描述问题，不发送私人音频和课程原文。
若命令失败，发错误信息即可，先不继续后续步骤。

这次是安装与短流程试用。之后才安排有许可的真实印度英语/跨专业样本、长时间录音，
以及翻译与摘要一起启用的延迟、内存、恢复和人工质量验收，见
[课堂验收说明](classroom_acceptance.md)。摘要使用独立的本机 llama.cpp 服务，
当前首次试用不要求安装它，也不会自动访问其他服务。


## 5. 更新后的翻译复用和字幕速度复测

更新软件并重启服务后，现有模型和 `local.json` 可以继续使用，不需要重新下载模型。
先运行下面这条短输入命令，连续调用同一个翻译服务三次：

```powershell
.\.venv\Scripts\python.exe -m lecture_copilot.runtime_probe --profile local.json --feature translation --translation-runs 3
```

查看 `repeated_calls` 中每次的 `service_seconds` 和 `worker_reused`。默认复用开启时，
首次调用通常包含模型加载，后两次应报告 `worker_reused: true`；耗时必须实测，
不保证后两次一定更快。最多允许 5 次，任一调用失败立即停止，最后关闭服务。
报告使用内置短句，不包含课程原文、译文或模型路径；不证明实时延迟、准确率或长课堂稳定性。
单次试运行仍使用一次性服务，因此不用于判断复用效果。

在普通录音区开启周期字幕和自动中文，连续说 60 秒，记录第一条英文/中文出现时间，
后续更新间隔和页面的「请求等待」时间。新字幕采用最多 12 秒窗口、每 4 秒检查，
4 秒是调度间隔，不是中文出现时间保证。若字幕暂停，保存原始音频，并下载字幕原始历史
或双语历史；其中 `failures` 记录 HTTP 状态和失败采样区间。可以只发状态提示和耗时，
无需发送私人音频。普通录音仍有 5 分钟上限；长课堂用独立的持久课堂录音区，
先进行短流程验证，再逐步增加时长，不应把普通录音的预览窗口拼接成完整课堂记录。
