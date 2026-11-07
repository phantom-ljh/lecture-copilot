# 联网浏览器客户端

用户电脑只需浏览器和网络连接，无需下载 Whisper、翻译权重或大模型。
浏览器继续采集 16 kHz PCM，上传到当前 HTTPS 服务端；服务端保存音频、运行识别和翻译，返回字幕。
现有模型接口、原文来源绑定、字幕优先队列、有限积压和两小时录音容量保持不变。
稳定识别没有更换模型或解码策略，也没有缩短 10/15/30 秒分段。
可选的临时双语字幕使用独立进程与短窗口；默认关闭，开启方法和实测限制见
[临时字幕说明](provisional_captions.md)。

## 用户操作

1. 打开管理员提供的 HTTPS 地址，用访问口令登录。
2. 选择课堂翻译、识别语言与自动中文翻译，点击开始并允许麦克风。
3. 页面明确说明音频会上传并保存在当前服务端；不开启录音不会自动采集音频。
4. 停止录音后可导出结果或重新打开已保存课堂；使用完可退出登录。

课程文件和音频保存在服务器数据库中。联网工作台不再表示“只保存在用户电脑”。
部署是一个私人工作区，口令持有人共享其中全部课程和课堂；不支持彼此隔离的多用户账号。
登录有效期为 12 小时，刷新后继续有效；到期后重新登录并恢复已保存课堂。
退出清除当前浏览器 cookie；管理员更换访问口令会使全部已有 cookie 失效。

## 管理员启动

在服务器上安装项目及所需 ASR/翻译依赖，按 [local_setup.md](local_setup.md) 配置服务器模型。
该文档中的模型安装步骤属于服务器操作，不是用户电脑的安装要求。
已有免费模型的来源、版本及许可证继续沿用；不自动接入任何付费 API。
服务器硬件、带宽和托管成本由部署者承担，本功能不意味着已提供免费的公共托管服务。

设置环境变量（口令不要提交到 git 或放在 URL 中）：

```bash
export LECTURE_COPILOT_NETWORK_ORIGIN=https://classroom.example
export LECTURE_COPILOT_NETWORK_ACCESS_TOKEN=$(python -c 'import secrets; print(secrets.token_hex(32))')
lecture-copilot --network --require asr --require translation --data-dir /srv/lecture-copilot --check-only
lecture-copilot --network --require asr --require translation --data-dir /srv/lecture-copilot
```

保留口令供用户登录。模型路径沿用 `LECTURE_COPILOT_ASR_MODEL_PATH` 和
`LECTURE_COPILOT_TRANSLATION_MODEL_PATH`。口令须为 32–256 位 ASCII 字母/数字，使用随机生成值。
启动器不会输出口令；检查模式不创建存储、不下载或加载模型。

应用默认监听服务器 `127.0.0.1:8000`，在前面配置 HTTPS 反向代理。
代理须保留外部 Host 和 Origin，关闭响应缓存并允许音频上传。
证书路径、域名和访问限流由管理员按实际服务器配置，例如 nginx 的 HTTPS server 内：

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $http_host;
    proxy_set_header Origin $http_origin;
    proxy_buffering off;
    proxy_read_timeout 650s;
    client_max_body_size 100m;
    client_body_timeout 30s;
    add_header Strict-Transport-Security "max-age=31536000" always;
}
```

已有证书和 TLS server 配置是此片段的前提；这不是完整部署配置。
容器代理确需跨容器访问时可显式使用 `--host 0.0.0.0 --network`，只让代理访问后端端口。
不要向公网发布后端 HTTP 端口或使用不带联网配置的裸 uvicorn 命令。
`--network`、HTTPS origin 和访问口令必须同时配置；失败会在绑定端口/创建存储前停止。
代理后的应用不信任 forwarded headers，因此不能用伪造这些头绕过来源检查。

## 访问与验证

所有 API、工作台、静态资源和 API 文档都需要有效签名 cookie。
登录使用 Secure、HttpOnly、SameSite=Strict 和 `__Host-` cookie；口令不返回给 JavaScript。
所有修改请求（包括登录/退出）必须携带与配置完全相同的 Origin；重复 Host/Origin 头拒绝。
登录请求正文限制 1 KiB，无 token query 参数、localStorage 口令或第三方脚本。
Cookie 属性参考 [MDN Set-Cookie](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Set-Cookie)。

自动化测试验证未登录拒绝、登录属性、跨域拒绝、过期/伪造 cookie、口令轮换、退出，以及
HTTPS TestClient 中创建课堂、保存 WAV 和读取原字节，以及用模拟服务验证原文来源绑定、
翻译和缓存。模拟服务测试不衡量识别准确率或模型速度，测试没有安装任何客户端模型。
此验证不等同于真实公网 HTTPS、浏览器麦克风或长时实测。
下一阶段在实际部署中测量分段等待、上传确认、识别、翻译、页面显示的整体耗时，并重放一小时有字幕视频。
此前约 64 ms 到 0.4 ms 的结果仅属于音频预处理，不能作为联网端到端延迟。
