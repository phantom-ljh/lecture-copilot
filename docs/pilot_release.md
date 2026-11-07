# Lecture Copilot 私人课堂首版发布包

这是可安装的服务器候选包，不是已经上线或最终验收的商业服务。
浏览器用户不安装模型；模型运行在管理员的 Linux 服务器上。

## 安装与生成配置

解压发布包，在服务器 Python 3.12 环境安装其中的 wheel（下列文件名以包内实际文件为准）：

```bash
python3.12 -m venv /tmp/lecture-setup
/tmp/lecture-setup/bin/pip install ./lecture_copilot-0.1.0rc7-py3-none-any.whl
/tmp/lecture-setup/bin/lecture-copilot-deploy --directory /srv/lecture-copilot-pilot --origin https://classroom.example.com
```

将示例域名换为自己的域名；目录必须不存在且运行用户有创建权限。
生成器只创建配置，不安装软件、不下载模型、不修改 nginx，也不发布服务。
然后按生成目录内的 `OPERATIONS.md` 安装服务器依赖、固定版本模型并启动。
现有课堂数据不要移入新目录后直接覆盖；升级前停止服务并保留完整备份。

包内 `manifest.json` 标记来源提交及各文件 SHA-256。包内不含访问密码、音频、
课件或模型权重；密码在服务器上随机生成，仅写入私有 `.env`。
依赖采用项目现有版本范围，尚非完整离线锁定分发；安装需要网络。
该轮没有增加或复制第三方生产代码，既有模型许可证和固定来源见 `free_models.md`。

## 首次试用

1. 通过 HTTPS 打开工作区，以管理员提供的口令登录。
2. 开启课堂自动识别与中文翻译，允许麦克风，先录制 1–2 分钟英文。
3. 检查保存的原文及对应中文；专业术语和数字仍须人工核查。
4. 停止后等待处理结束，导出字幕，刷新页面后重新打开课堂检查。
5. 如翻译繁忙，原文识别继续；有限次数自动恢复后仍失败时使用手动重试。

同一口令的所有使用者共享全部工作区数据，不能当成隔离的多用户产品使用。
首版模板暂不开启摘要或实验预览；它们的验收安排见五轮交付计划。
最终交付还须真实浏览器、目标服务器和两次一小时测试，不能用测试通过数量替代。

## 维护

前台启动适合受监督的首轮试用；终端关闭会停止服务。常驻服务、证书续期和
服务器重启恢复须由管理员在目标环境配置并验收。不要暴露后端 HTTP 8000 端口。
停止应用后备份整个 data 目录；只恢复到相同版本的空工作区。访问口令轮换后
重启服务使已有登录失效。勿把 `.env` 随诊断日志发送。

## 从源码重建

在源码根目录运行 `python scripts/build_pilot_release.py --source-base-commit <40位基础提交SHA>`，输出 `dist/lecture-copilot-0.1.0rc7-server.zip`。
生成器白名单收集 wheel 与操作文档，不收集本地数据库、环境文件或模型。

## 第二轮增量

新增 `lecture-copilot-check-url --env-file /srv/lecture-copilot-pilot/.env`，核查 HTTPS 访问与配置，不代表推理通过。服务器/免费子域名注册步骤见 `hosting_registration_20261026.md`。

## 第三轮增量

新增可选 CPU 摘要服务入口、权重 SHA256 核验、精确引用约束与中文最低检查。
基础 wheel 不包含摘要运行库或模型；需另行安装 `llama-cpp-python[server]==0.3.36`，
按 summary_native_20261026.md 准备权重和启动。摘要默认关闭，专业语义质量未验收。

## RC6 候选

本包为0.1.0rc7。先阅读 candidate_rc7_known_issues.md 的阻断清单及升级回退步骤。
manifest.json 记录基础提交和实际源码SHA256，基础提交不表示包含本轮改动的最终提交。
包内 verify_install.py 可在独立、已安装wheel的虚拟环境上执行：
`python verify_install.py --python /absolute/path/to/venv/bin/python`。
此检查使用临时数据并启动本机HTTP，不调用模型或证明真实麦克风可用。

## 可选临时预览

在生成新部署目录时追加 `--preview-mode text` 可试用本轮测试的短音频预览模式。
它仍是临时字幕，可能漏词；正式归档识别保持原配置。默认部署仍关闭预览。
该模式通过一次10分钟HTTP回放，但最长英文更新空档49.76秒，尚未达实时或一小时验收目标。
切回关闭预览：停服，将私有.env中 `LECTURE_COPILOT_ENABLE_LIVE_PREVIEW=false` 后重启。
不要再次运行配置生成器覆盖已有目录或口令。

## RC7 可选模式

新部署命令追加 `--preview-mode text-bounded` 可启用3秒限时等待，适用于试用与测量。详见 candidate_rc7_known_issues.md。
