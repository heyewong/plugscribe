# PlugScribe 录音引用规范

状态：v1（2026-12-23）。面向外部笔记、外部 App 与只读 MCP 的引用契约。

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

## 5. MCP Server 接入指南

`plugscribe.mcp_server` 是本地 stdio MCP Server，只读，薄包装现有的 `/api/v1` HTTP 接口；它**不直接读取** `plugscribe.sqlite3`。默认关闭；仅在 `config.json` 显式设置 `mcp.enabled: true` 并把 `library_id` 放入 `mcp.allowed_library_ids` 后，工具才允许访问该库。

### 配置与启动

推荐在应用的 **设置 → MCP Server** 中配置：启用 MCP Server、允许的录音库、API 地址和单次逐字稿上限。设置页会把当前安装的命令、参数和环境变量生成为可直接复制的 `mcpServers` JSON；app 安装包用户不需要系统 Python，也不需要自己猜安装路径。写出的内容与下面 `config.json` 的 `mcp` 块等价。

```json
{
  "mcp": {
    "enabled": true,
    "allowed_library_ids": ["v_6VE74790HW"],
    "api_base_url": "http://127.0.0.1:8765",
    "max_transcript_chars": 20000
  }
}
```

- `allowed_library_ids` 必须是实际 `library_id`（`app_data_dir/library.json` 里的值，或 `/api/v1/libraries` 返回的值）。不在白名单的库统一拒绝，即使知道其 `ref`。
- `api_base_url` 指向正在运行的本地 PlugScribe BFF；后台服务未启动时，工具会返回 `PlugScribe local service is not running on ...` 的 `isError` 结果，而不是崩溃。
- `max_transcript_chars` 是 `get_transcript` 的默认截断上限。
- 启动前请先开 PlugScribe 的本地服务（如 `python3 -m plugscribe app --config /path/to/config.json`）。

```bash
python3 -m plugscribe.mcp_server --config /path/to/config.json
```

Server 启动时读取 `config.json` 并在 `app_data_dir/library.json` 中校验本机 `library_id`；`mcp.enabled: false` 时以非零退出并拒绝提供服务。stdio 只输出 MCP JSON-RPC 行，日志不会写入 stdout。

运行中的本地服务会在 `app_data_dir/runtime-endpoint.json` 记录实际 loopback 地址、`library_id` 和进程号；MCP Server 启动时会优先使用其中与 `library_id` 匹配的地址，`api_base_url` 是找不到该记录时的回退地址。这是为了适配 app 安装版（Windows 的本地服务使用随机端口）：它只读这一份小 JSON，不直接访问 SQLite。服务正常停止时会移除该记录。

### 客户端配置

Claude Desktop / Cursor 的标准 `mcpServers` 写法。源码或 pip 安装时，用绝对路径指向已安装 PlugScribe 的 Python；**app 安装包用户请直接复制设置页生成的配置**（它指向安装包内的 MCP 入口）。

安装包自带的入口分别是 macOS `PlugScribe.app/Contents/Resources/bin/plugscribe-mcp` 与 Windows `PlugScribe\\backend\\mcp\\PlugScribeMCP.exe`；设置页的“复制配置”会给出当前机器的绝对路径。

```json
{
  "mcpServers": {
    "plugscribe": {
      "command": "/absolute/path/to/python3",
      "args": [
        "-m", "plugscribe.mcp_server",
        "--config", "/absolute/path/to/config.json"
      ]
    }
  }
}
```

- Claude Desktop：写入 `claude_desktop_config.json`（macOS 为 `~/Library/Application Support/Claude/claude_desktop_config.json`）后重启应用。
- Cursor：写入全局 `~/.cursor/mcp.json` 或项目 `.cursor/mcp.json`。
- OpenCode（当前文档用 `mcp.servers`，不是顶层 `mcpServers`）；它的新版客户端会先探测较新协议，这里使用经典 `initialize` 握手，所以示例加 `"protocol": "legacy"`：

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "plugscribe": {
        "type": "local",
        "command": [
          "/absolute/path/to/python3",
          "-m", "plugscribe.mcp_server",
          "--config", "/absolute/path/to/config.json"
        ],
        "protocol": "legacy",
        "disabled": false
      }
    }
  }
}
```

### 只读工具

| 工具 | 说明 |
|---|---|
| `list_libraries()` | 只列出 `allowed_library_ids` 中的库：`library_id`、`display_name`、`recording_count`。 |
| `search_recordings(library_id, query=None, date_from=None, date_to=None, limit=10)` | 关键词（标题/摘要/逐字稿）与日期过滤。只返回元数据、短 `snippet`、`matched_segments`；**不返回全文逐字稿**。 |
| `get_recording(ref)` | 传 `ps:<library_id>:<recording_key>`，返回元数据、AI 摘要（如有）与 `transcript_revision`。 |
| `get_transcript(ref, start_ms=None, end_ms=None, format="markdown")` | 返回带时间戳与说话人的逐字稿；可分段，超出 `max_transcript_chars` 会截断并提示用 `start_ms` / `end_ms` 继续。 |

`search_recordings` 命中字幕段时，每条 `matched_segments` 含 `start_ms`、`end_ms`、`quote` 以及已经拼好的 `permalink`（例如 `http://plugscribe.internal/v/<library_id>/r/<recording_key>?t=12.3&end=15`）。每条命中本身也始终带 `ref` 与基础 `permalink`。工具只读，不提供删除、修改、重转录或本地音频路径。

服务端搜索接口基于第 3 节：

```text
GET /api/v1/libraries
GET /api/v1/libraries/<library_id>/recordings?q=...&date_from=YYYY-MM-DD&date_to=YYYY-MM-DD&limit=10
```

第二个接口同样执行 `library_id` 强校验（被错库引用时 421），响应中的搜索结果不含全文或本地物理路径。

### 给 AI 的引用提示词建议

```text
使用 PlugScribe 检索录音时，请先 search_recordings，再用 get_recording/get_transcript 读取。
每条引用必须同时带上返回的 ref 和 permalink。若 matched_segments 有 start_ms，
请直接使用该段的 permalink（已带 ?t=...，需要 range 时带 &end=），不要自行拼时间，
也不要只引用录音的根链接。逐字稿被截断时，用 start_ms/end_ms 继续读取。
```

## 6. 事件钩子（Event Hook）载荷规范与安全边界

`event_hook` 是可选的外部通知出口，默认 `enabled: false`。它只在单条录音完成导出、数据库写入 `stage=completed` 后触发；`no_speech` 不触发。重试或重新转录再次进入 `completed` 时，是一次新的完成事件。

在应用的 **设置 → 事件钩子** 中可启用并填写 Webhook URL、远程明文 HTTP 开关、本地命令参数（每行一个参数）、投递超时；保存后与下面的 `config.json` 配置等价。该设置页随 app 安装包提供，app 安装用户无需编辑 JSON 文件。

### 配置

```json
{
  "event_hook": {
    "enabled": false,
    "events": ["transcription.completed"],
    "webhook_url": "",
    "command": [],
    "timeout_seconds": 5,
    "allow_remote_webhook": false
  }
}
```

- `command` 是字符串列表，通过 `stdin` 传入事件 JSON；以 `subprocess.run(..., shell=False)` 执行。
- `webhook_url` 与 `command` 可以同时配置，也可以只配置其中一个；必须显式配置后才投递。
- `webhook_url` 只允许 `http` 回环地址（`127.0.0.1` / `localhost` / `::1`）或 HTTPS。非回环的明文 HTTP 会被拒绝并记 warning，除非显式设置 `allow_remote_webhook: true`。Webhook 不跟随重定向。
- 默认超时 5 秒。投递在后台线程执行；超时、连接失败、非 2xx 或子进程失败只写结构化 warning 日志，不改变录音任务状态或 UI。

### 标准载荷（Thin Payload）

```json
{
  "event": "transcription.completed",
  "event_id": "evt_<uuid4_hex>",
  "occurred_at": "2026-12-23T00:58:00+08:00",
  "api_base_url": "http://127.0.0.1:8765",
  "data": {
    "library_id": "v_7Q2M9X4TKA",
    "recording_key": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "ref": "ps:v_7Q2M9X4TKA:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "permalink": "http://plugscribe.internal/v/v_7Q2M9X4TKA/r/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "transcript_revision": "<当前 transcript_hash 或 null>"
  }
}
```

- `event_id` 每次完成事件生成一次，为 `evt_` + UUID4 hex，可用于消费端去重。
- `api_base_url` 是当前本地 BFF 实际监听的 loopback 地址（由服务设置），不要写死在适配器里。
- 载荷只有定位符和版本元数据，**不得包含逐字稿、音频或其他大数据**。消费端拿到 `ref` 后，回查只读接口：

```text
GET {api_base_url}/api/v1/libraries/{library_id}/recordings/{recording_key}
```

响应中的 `transcript_revision` 对应本次完成时的 `transcript_hash`。示例 Obsidian 适配器见
`examples/hooks/obsidian_inbox_sink.py`（仓库内的外部消费者案例，不是产品内置功能，不随安装包分发）；
它默认对已存在 `source_ref` 的卡片幂等跳过，绝不覆盖 `immutable: true` 的用户笔记。
