# CPU 摘要接入与原生诊断（2026-10-26）

本轮在临时环境重置后重新构建；上一次未提交的原生记录未作为验收证据沿用。
本次独立环境安装上游 CPU wheel：llama-cpp-python 0.3.36（MIT），
使用原有固定版本 Qwen2.5-1.5B-Instruct Q4_K_M（Apache-2.0）。

- Runtime: https://pypi.org/project/llama-cpp-python/0.3.36/
- CPU wheel: https://abetlen.github.io/llama-cpp-python/whl/cpu
- Model: Qwen/Qwen2.5-1.5B-Instruct-GGUF revision `91cad51170dc346986eccefdc2dd33a9da36ead9`
- Model SHA-256: `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`
- Model bytes: 1117320736; weights are not committed or bundled.

## 已定位的问题与修复

本次留存的首个原生响应输出英文，并把有效引用 `0:0` 写为 `sequence:0:0`。
原校验器拒绝了它；原始 HTTP 响应、来源和异常均保存在
`benchmarks/pilot3-recovery-20261026/diagnostic*`。

修复包括更明确的中文提示，以及在每次 JSON schema 中将引用字段限制为本次输入的
精确 ID 枚举；没有语音时约束空要点。返回后的严格核验仍保留，不替模型改写 ID。
输入原文仍完整保留，request_sha256 绑定新的请求，input_sha256 仍绑定完整来源。
ID 有效不证明该原句支持摘要含义；结构化输出不等于语义验收。

## 服务端入口

`lecture-copilot-summary-server --model-directory /srv/models/qwen-summary --check-only`
核验固定运行库和完整权重；移除 `--check-only` 后显式启动本机 CPU 服务。
入口不下载模型、不调用付费接口、不监听公网，默认 8088 端口、2 线程、8192 上下文。
服务别名为 `lecture-local`；应用需显式配置 SUMMARY_ENDPOINT 和 SUMMARY_MODEL_NAME。
8192 是短诊断窗口配置，不能代表最坏 24000 字符输入已经通过；可显式选择更大上下文，
但须重新验证内存与 token 预算。摘要保持可选，不因该入口存在就默认启用。

## 验证边界

复测使用既有 100 句合成文本的 20 个五句窗口，不是新课堂录音或独立人工参考。
通过真实 loopback HTTP 和隔离服务调用，逐项保存来源、结果、失败、耗时；
执行预算 900 秒、每次请求 90 秒、连续 3 次失败停止，未执行项保留分母。
原生最终统计与审阅记录见同目录 report.json；无人工独立语义验收。
公网部署、真实浏览器麦克风、两次一小时运行仍待完成。
