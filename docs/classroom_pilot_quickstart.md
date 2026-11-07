# 课堂测试版：更新并做第一次 5–10 分钟试用

测试分支 `feat/durable-replay-checkpoints` 包含 Windows 中文路径修复、短录音字幕恢复、
本地翻译进程复用、课堂积压提示、有限自动恢复和分类界面。它尚未合入 main，也尚未通过 Windows 原生模型、
浏览器和真实课堂验收。先用已获准录制的短课段试用，不直接依赖它完成整堂课。
默认产品是联网浏览器客户端，推理使用服务端免费模型，用户无需安装模型。
使用方式见[联网客户端指南](network_browser_client.md)。以下 Windows 安装步骤仅适用于
已有本地服务的维护者；尚未发布可供用户访问的公网地址。

## 旧 Windows 本地服务的更新方式（仅维护者使用）

1. 在运行软件的 PowerShell 按 Ctrl+C 停止服务。
2. 登录有仓库权限的 GitHub，在分支 `feat/durable-replay-checkpoints` 页面选择
   Code → Download ZIP，解压到一个**新的目录**。不要覆盖旧项目。
3. 在原来的项目目录运行下面命令；第二行选择新目录中的 `pyproject.toml`，
   不要选择旧目录的文件。安装失败时停止，不继续启动。

```powershell
Set-Location "$env:USERPROFILE\Downloads\lecture-copilot-main\lecture-copilot-main"
Add-Type -AssemblyName System.Windows.Forms
$picker = New-Object System.Windows.Forms.OpenFileDialog
$picker.Title = '选择新解压测试版的 pyproject.toml'
$picker.Filter = '项目配置 (pyproject.toml)|pyproject.toml'
if ($picker.ShowDialog() -ne 'OK') { throw '已取消更新' }
$source = Split-Path -Parent $picker.FileName
if ((Resolve-Path $source).Path -eq (Get-Location).Path) { throw '请选择新解压的测试版，不是旧项目' }
.\.venv\Scripts\python.exe -m pip install --no-deps --force-reinstall $source
if ($LASTEXITCODE -ne 0) { throw '更新失败，请保留错误信息' }
.\.venv\Scripts\python.exe -c "from importlib.resources import files; s=files('lecture_copilot').joinpath('web/classroom-live-client.js').read_text(encoding='utf-8'); assert 'class TimingLog' in s, '安装的不是本轮测试版'; print('CLASSROOM_PILOT_READY')"
if ($LASTEXITCODE -ne 0) { throw '测试版校验失败' }
.\.venv\Scripts\python.exe -m lecture_copilot --profile local.json --require asr --require translation
```

这只替换虚拟环境中的应用包，复用依赖；不覆盖原来的源码、模型、`local.json` 或课堂数据。
构建工具若本机未缓存，pip 可能需要联网获取。若需要回退：停止服务，在原目录运行
`.\.venv\Scripts\python.exe -m pip install --no-deps --force-reinstall .`。

## 页面上的第一次测试

打开 http://127.0.0.1:8000/ 并强制刷新（Ctrl+F5）。
在“课堂翻译”分类，选择录制模式，录制前勾选“录音期间自动识别已保存音频”，语言选英语，
勾选自动英译中，取消自动摘要。点击“开始整堂课录制（自动保存）”。
本轮不要同时开启另一处短录音字幕、手动识别或其他模型任务，以免争用 CPU。

可选“快速字幕”每 10 秒保存一段，最长两小时（720 段）；默认“字幕优先”每 15 秒保存一段，最长两小时（480 段）；“长课录制”每 30 秒保存一段，最长两小时。
首段字幕需要等待保存加模型处理；
它适合测试持续保存和积压，不是逐词实时字幕。短录音字幕入口是另一个最多五分钟的预览模式。

先录 5–10 分钟，记录：

| 时间点 | 原文/中文是否继续出现 | 待识别段数/秒数 | 已识别待翻译段数/秒数 | 错误或暂停 |
| --- | --- | --- | --- | --- |
| 第 1 分钟 | | | | |
| 第 3 分钟 | | | | |
| 第 5 分钟 | | | | |
| 停止并保存后 | | | | |

积压显示的是待处理音频时长，不是字幕墙钟延迟；不含尚未保存的尾部。
“待翻译”只计已有原文、尚未完成翻译或判定为不适用的片段，尚未识别的音频另计。
停止后等待积压处理完，记录耗时；持续增长则暂不延长到整堂课。
若失败，保留状态文字和终端错误；使用页面重试，勿反复重启或删除数据。

对照录音检查三句包含专业词、数字、否定的原文和译文。记录错误发生时间及具体差异；
先反馈上述表格、电脑 CPU/内存、停止后处理耗时。不必上传整堂音频或课程私人资料。
仅在短测中字幕持续更新、积压可消化、录音可回放后，下一轮才延长到 20–30 分钟。

可在课堂页面展开“处理速度与测试报告”，下载不含课堂文字或录音的 JSON，帮助定位耗时和积压；见[测速含义](classroom_timing.md)。

暂时不能上课堂时，也可用已有录音进行[本地持续翻译测试](local_classroom_benchmark.md)。

新分支增加可选“实验：翻译时继续识别下一段英文”。选择自动识别和中文翻译后，
可以在录音前选择它；恢复旧录音前也可选择。该模式默认关闭，可能增加 CPU 争用，
本机效果需比较。界面与后台来源校验不变，英语原文可先于较早段落的中文更新。
首条字幕仍需 10/15/30 秒保存等待；并行模式不是逐词流式翻译。
