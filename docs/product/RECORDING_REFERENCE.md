# PlugScribe 录音引用规范

状态：v1（2026-12-23）。面向外部笔记、外部 App 与后续 MCP 的只读引用契约。

## 1. 逻辑引用（唯一该长期保存的值）

```text
ps:<library_id>:<recording_key>
```

- `library_id`：形如 `v_` + 10 位 Crockford Base32（如 `v_7Q2M9X4TKA`，仅示例）。建库时生成，终身不变；显示名不是 ID。由 `GET /api/recordings/...` 的 `library_id` 或 snapshot 的 `library_id` 给出。
- `recording_key`：`tasks.content_hash` 的完整 64 位小写十六进制（原音频字节 SHA-256）。不截断、不得从标题或文件名推；对外当作不透明字符串。
- `ref`：上面两者用 `ps:` 拼成的整串。它没有大小写：`recording_key` 必须小写。

```text
ps:v_7Q2M9X4TKA:8f14e45fceea167a5a36dedd4bea2543...
```

不要把 `tasks.id`（32 位 UUID hex）、`content_hash[:12]`、文件路径、标题或日期当引用。裸 64 位 `recording_key` 只表示「当前库」的简写；写入外部时用完整 `ps:` 形式。

## 2. 可点击定位符

```text
http://plugscribe.internal/v/<library_id>/r/<recording_key>
http://plugscribe.internal/v/<library_id>/r/<recording_key>?t=142.5
http://plugscribe.internal/v/<library_id>/r/<recording_key>?t=142.5&end=150.0
```

- 默认且唯一推荐 `http://`，**不要 `https://`**：占位域名永不真实解析，https 会在浏览器插件改写前先做 DNS/TLS 握手（且没有真证书）；手机代理的 URL Rewrite 对 HTTPS 还要 MitM 证书。`.internal` 不是 HSTS 预加载域，纯 HTTP 可被 webRequest / URL Rewrite 在明文阶段稳定捕获。
- `t` 是从音频开头起算的秒数，非负、最多 3 位小数；`end` 是可选片段终点。用查询参数，**不用 `#t=`**（Hash 不发给服务端，无法 302 透传）。
- 不带 `?t=` 时打开整条录音；带 `?t=` 时前端在自己的录音详情里高亮对应时间戳字幕行（还没有音频播放器时先退化为打开整条）。
- 实际主机（`127.0.0.1:<port>`、未来的 Tailnet 节点）**绝不写进外部笔记**；只存在客户端重定向规则里。

### 客户端重定向（本机浏览器）

完整的多客户端配置（Redirector / Header Editor / Surge / Quantumult X / Clash）见 [RECORDING_PERMALINK_SETUP.md](./RECORDING_PERMALINK_SETUP.md)。

Redirector / Header Editor / 同类 `webRequest` 层插件，改写到当前本机服务：

| 字段 | 值 |
|---|---|
| Include pattern | `^http://plugscribe\.internal/v/(.*)$` |
| Redirect to | `http://127.0.0.1:<port>/$1` |
| Pattern type | Regular Expression |

不要用油猴脚本（页面加载前域名解析失败，脚本没有机会运行）。手机可用 Surge / Quantumult X / Clash 的 URL Rewrite 模块：

```text
^http?://plugscribe\.internal/v/(.*)$  http://<当前Tailnet地址>/$1  302
```

不要为此开公网、买域名或做 `plugscribe://` 协议处理器（网页版笔记会拦截非 http 链接，手机也没注册）。

## 3. 服务端行为

`GET /v/<library_id>/r/<recording_key>`：`library_id` 匹配当前库且 key 存在 → `302 Location: /#recording=<library_id>:<recording_key>[&t=142.5][&end=150.0]`。
只透传白名单 `t` / `end`，其他参数丢弃；非法/越界 `t` 忽略但仍打开详情（不 404）。
**`library_id` 不匹配时返回 421** `{"error":"library_not_on_this_node","requested_library_id":"...","current_library_id":"..."}`，绝不忽略参数回退查询本地库。

读接口（只读，不加写权限）：

```text
GET /api/recordings/by-key/<recording_key>[?library_id=<library_id>]
GET /api/v1/libraries/<library_id>/recordings/<recording_key>
```

响应包含 `library_id`、`recording_key`、`ref`、`permalink`、`title`、`recorded_at`、`transcript_revision`、`merged_from` 等。`ref` / `recording_key` / `library_id` 是身份字段；`title` 与 `recorded_at` 仅展示，可改。

## 4. 写进外部笔记（优雅降级）

```markdown
[《2026-12-22 供应链复盘》 — PlugScribe](http://plugscribe.internal/v/v_7Q2M9X4TKA/r/8f14e45f...)
```

```yaml
source_ref: ps:v_7Q2M9X4TKA:8f14e45f...
```

链接里可带 `?t=<秒>` 指向一句话。不要写 `source_path`、`output_dir`、`127.0.0.1` 或 tailnet 主机名。导出的 `transcript.md` 以 YAML frontmatter 写 `source_ref`。

## 5. MCP（后续）

MCP 的搜索 / 读取结果也必须带 `{ref, permalink, title, recorded_at, transcript_revision, quote, start_ms, end_ms}`；有 `start_ms` 时 `permalink` 自动拼 `?t=<start_ms/1000>`。只读，仅对用户显式授权的库开放。当前版本未实现 MCP。
