# PlugScribe 本地事件钩子与 Obsidian 适配器

本目录是仓库内的外部消费者案例参考，不是 PlugScribe 的内置功能，也不进入 app 安装包。产品只提供通用的 `event_hook` 出口；第三方笔记应用适配由各自的消费者实现。

`event_hook` 是 PlugScribe 的可选本地事件出口。默认关闭；开启后，单条录音进入
`completed` 终态时，核心只把一个极简的 `transcription.completed` 载荷交给
配置的命令（stdin）或 HTTP(S) Webhook。载荷只含 `ref` 等定位信息，不含逐字稿
或音频；消费端拿 `api_base_url` 回查只读接口。

## 配置

在 PlugScribe 的 `config.json` 中加入（默认值就在 `config.example.json`）：

```json
{
  "event_hook": {
    "enabled": true,
    "events": ["transcription.completed"],
    "webhook_url": "",
    "command": [
      "python3",
      "/path/to/PlugScribe/examples/hooks/obsidian_inbox_sink.py",
      "--vault-inbox",
      "/path/to/Obsidian/Inbox",
      "--author",
      "你的名字"
    ],
    "timeout_seconds": 5,
    "allow_remote_webhook": false
  }
}
```

- `command` 必须是字符串列表，以 `shell=False` 运行；不要写成 shell 字符串。
- `webhook_url` 与 `command` 可同时配置，也可只配一个。
- 明文 `http://` 只允许本机回环地址（`127.0.0.1` / `localhost` / `::1`）；指向其他主机必须使用
  HTTPS，或显式设置 `allow_remote_webhook: true`。默认关闭。
- 应用需以带本地 HTTP 服务的方式运行（例如 `python -m plugscribe app`），否则事件里的
  `api_base_url` 指向的本机地址没有监听，适配器无法回查。事件钩子投递失败不会影响
  录音任务状态，只在日志中记录结构化 warning。
- 投递在后台线程异步执行，单次默认超时 5 秒；超时或 Webhook 返回 5xx 只记 warning。

## Obsidian Inbox 适配器

`obsidian_inbox_sink.py` 只使用 Python 标准库。它从 stdin 读取事件，调用
`api_base_url` 上已有的只读接口
`GET /api/v1/libraries/<library_id>/recordings/<recording_key>`，在
`--vault-inbox` 下生成一张不可变卡片：

```bash
python3 examples/hooks/obsidian_inbox_sink.py \
  --vault-inbox ~/Obsidian/Inbox \
  --author 河公子 < event.json
```

脚本参数：

| 参数 | 作用 |
|---|---|
| `--vault-inbox` | 必填；生成的 `.md` 写入该目录（不存在则创建） |
| `--author` | `author` frontmatter 字段，默认 `PlugScribe` |
| `--api-timeout` | 回查读接口的超时秒数，默认 10 |
| `--api-base-url` | 调试用；覆盖事件里的 `api_base_url` |
| `--update-transcript` | 只有 `transcript_revision` 变化时，更新已有卡片的版本标记与 `updated`；不改正文、不碰手工批注 |
| `--force-overwrite` | 显式要求整张卡片重新生成并覆盖；与上一个参数互斥 |

### 幂等与防覆盖

- 写入前会递归扫描 `--vault-inbox` 下所有 `.md` 的 YAML frontmatter，按 `source_ref`
  查找已有卡片。
- 默认遇到同一 `source_ref`：打印 `skip: already exists`，**不写文件**，退出码 `0`。
  这保护 `immutable: true` 与手工批注。
- `--update-transcript`：仅当读到的 `transcript_revision` 与卡片中的值不同，才更新
  该标记和 `updated` 时间；版本相同即跳过。
- `--force-overwrite`：显式允许覆盖同一 `source_ref` 的卡片，通常不需要。
- 不存在的 `source_ref` 会生成新文件；写文件用独占创建，不用覆盖已有文件。

### frontmatter 与正文

frontmatter 包含：`uid`（`n_` + `sha256(ref)` 前 12 位小写 hex）、`id`（`TRN-` +
录音时间）、`type`、`title`、`created`、`updated`、`meeting_date`、`source_ref`、
`source_permalink`、`transcript_revision`、`source`、`aliases`、`tags: [domain/录音转写]`、
`immutable: true`、`author`、`provenance`。

正文顶部是 `> [!info] 原始录音溯源` callout 与永久链接；有 AI 摘要时输出 `## 摘要`；
`## 逐字稿` 按片段展示时间戳、说话人（来自 DTO 的 `speaker_names`）与文本。
