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

## 当前修复与证据边界

请求只向模型传递原句 ID 和原文，保留顺序和原始空白，省去存储标识及音频哈希。
应用仍绑定完整 input_sha256 与实际请求 request_sha256。
新增结果在 provider 和隔离服务两侧检查每条至少包含汉字；历史结构校验不变。
这是最低输出检查，不能证明流畅度、正确性或全面性；生成 schema 不增加汉字正则。

已持久保存的原生证据仅为 diagnostic 批次（1 次失败，非法引用），以及模型获取校验记录。
后续会话曾观察到 20 窗口中 18 个完成、2 个失败及术语/条件问题，但最终 journal
在环境重置前未提交，当前无法复核，不列为可重现实测指标，也不重建或伪造原始记录。
下一轮应重新生成、即时保存每次回执，优先检查折现率、倒格子及数量关系/不确定性。
单纯修复引用和中文最低检查不代表修复这些语义问题。

公网部署、专业内容验收、真实浏览器麦克风、两次一小时运行仍待完成。
摘要保持默认关闭；本轮不依赖用户注册服务器或手动操作。
