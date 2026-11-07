# Lecture Copilot 私人课堂试点交付包

2026-11-07 · 第 8 轮交付 · 服务端版本 0.1.0rc7

本包供管理员在 Linux 上部署一个私人课堂。学生用浏览器打开课堂，可上传课件、录制英语课堂、查看英文及中文、保存并重新打开记录。识别与翻译在服务器 CPU 上运行，浏览器无需安装模型或购买 API。当前无已部署的公网课堂地址。建议有人监督试用，重要数字、公式和术语应对照录音和课件复核。

## 管理员入口

解压后进入包含 pilot.py 的目录。准备 Python 3.12、FFmpeg、nginx、可访问依赖和模型的网络，以及实际指向服务器的域名及 TLS 证书。将命令中的示例域名替换为实际域名，选择有创建权限且尚不存在的部署目录。

~~~bash
python3.12 pilot.py verify
python3.12 -m venv ./setup-env
./setup-env/bin/python -m pip install ./lecture_copilot-0.1.0rc7-py3-none-any.whl
./setup-env/bin/python pilot.py prepare --directory /srv/lecture-pilot --origin https://classroom.example.com
~~~

此时只生成配置。继续在当前解压目录中执行下列命令，安装服务依赖及两个公开模型。安装中断时，从失败步骤恢复。已完成的模型目录由安装器保护。

~~~bash
python3.12 -m venv /srv/lecture-pilot/.venv
/srv/lecture-pilot/.venv/bin/python -m pip install './lecture_copilot-0.1.0rc7-py3-none-any.whl[asr,translation,models,ingestion]'
/srv/lecture-pilot/.venv/bin/lecture-copilot-models install asr --directory /srv/lecture-pilot/models/asr-small
/srv/lecture-pilot/.venv/bin/lecture-copilot-models install translation --directory /srv/lecture-pilot/models/opus-mt-en-zh
/srv/lecture-pilot/start-server.sh --check-only
/srv/lecture-pilot/start-server.sh
~~~

保持服务运行，在另一终端按生成的 OPERATIONS.md 配置证书及 nginx，运行其中的 HTTPS 检查，再通过域名访问。口令在部署目录的私有 .env 文件内。同一口令的用户共享全部课堂。首次课堂可上传一份课件，录制一两分钟，核对原文与翻译，停止录制后等待归档、导出字幕，刷新后重开。课件解析和全部模型同时运行的资源需求需在目标主机实测。摘要默认关闭。

## 验收记录

| 项目 | 第一场 | 第二场 |
| --- | ---: | ---: |
| 一小时内归档的录音块、英文、中文，各自数量 | 240 | 240 |
| 停录后排空任务 | 3.97 秒 | 4.00 秒 |
| 英文 / 中文预览内容变化间隔 P95 | 8.95 / 8.92 秒 | 9.02 / 9.00 秒 |
| 预览最长空档（两种语言取较大值） | 15.15 秒 | 15.07 秒 |
| 15 秒音频块结束至正式双语结果 P95 | 13.17 秒 | 13.52 秒 |
| 按分段比对官方英文字幕的词错误率 | 26.68% | 26.60% |

两场测试使用同一小时 MIT 物理课录音，以本机 HTTP 和真实 CPU 模型按原速回放。两次均通过重启重开及音频哈希校验。第二场另验证了重复上传只存一次，以及中场排空后重启。预览间隔按服务端响应内容变化统计；正式结果等待从每块末尾计时。分段词错误率受字幕时间边界影响。原始记录保存文本指纹，无法仅凭指纹重算整小时全局词错误率。

第 8 轮从原包取出相同 wheel，复测页面资源、存储、录音重开以及新入口的配置、重复运行保护和损坏包拒绝。测试环境复用了已有基础依赖。本轮没有重跑两小时推理。旧版已通过 1763 项核心测试，22 项跳过。包中 endurance-summary.json 是第 7 轮记录，round8-audit.json 是本轮按原始请求计算的正式结果等待时间。

**验收决定**：交付可安装的私人试点版。英文 / 中文预览更新 P95 目标分别为 3 / 5 秒，最长空档目标为 10 秒，目前均未达到。整段英文词错误率目标 ≤10%、分组 ≤15%、术语及语义质量 ≥95% 仍缺足够验证。物理和管理会计专业语义、印度英语、真实麦克风、目标服务器 HTTPS 及完整课堂流程仍待验收。当前条件不足以承诺商业课堂表现。

维护与回退见 candidate_rc7_known_issues.md；该文件记录打包时状态，耐久测试以本页及两场原始记录为准。现有安装升级需先停服并备份整个数据目录，试点配置入口仅创建新目录。

[分支上的原始测试记录](https://github.com/phantom-ljh/lecture-copilot/tree/7e1e388f581601c0bd9bd9ed1fc445ec7babe821/benchmarks/delivery-round7-20261104)

[下载完整试点包](https://chatgpt.com/library?file_id=libfile_f5c562d672348191b2d1a07ec9b37595&account_id=personal)

交付包 SHA-256: e6cd8753c0259e61347258c34578354be9a2eec0b28d64d1aeb741c0051a14e0
