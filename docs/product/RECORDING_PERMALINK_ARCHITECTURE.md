# PlugScribe 录音永久链接与引用架构（提案）

状态：已按第 1–4 步实施（2026-12-23）。
日期：2026-12-23（v2：默认定位符改 http；补 ?t= 时间轴锚点与本地事件钩子留白）

## 结论

PlugScribe 已经有自己的「录音库」——本机的录音库从 M4 起就是产品主体，不是将来才有的东西。还没有的是「录音库之外的人或程序能稳定引用一篇录音」。`HUB_VISION.md` 把 Hub、AI 索引和 MCP 列为远期方向，并要求先稳定个人版的录音 ID 与数据契约。本提案补这一层。

不新造 ID。三层契约：

| 层 | 取值 | 存放 |
|---|---|---|
| 库命名空间 `library_id` | `v_` + 10 位 Crockford Base32（例：`v_7Q2M9X4TKA`，仅示例） | 库创建时生成一次，部署级常量，不进入业务表每一行 |
| 录音键 `recording_key` | 现有 `tasks.content_hash`：原音频字节的完整 SHA-256（64 位小写十六进制） | 现有 `tasks.content_hash`，不改 |
| 逻辑引用 `ref` | `ps:<library_id>:<recording_key>` | 外部笔记、外部 App、API、MCP 只存这一串 |

可点击的定位符只有一种（默认走明文 HTTP）：

```text
http://plugscribe.internal/v/<library_id>/r/<recording_key>
```

`plugscribe.internal` 是永不真实解析的虚拟占位域名。默认用 `http://` 而不是 `https://`：没有真实证书的 https 会在插件改写前先卡 TLS 握手（手机代理还要 MitM）。真实地址（`127.0.0.1:<port>`、将来的 tailnet 节点名）只存在客户端重定向规则里，不写进任何笔记或数据库。一句话：**能存 ID 就不要存 locator；必须存 locator 时，只存那个永不变的占位域名。**

## 为什么现在要定

按 `HUB_VISION.md` 的顺序，先把个人版的录音身份、内容哈希、来源、转录版本与数据迁移契约稳定下来，再谈 Hub 归档、AI 索引和 MCP。身份层是后面所有引用、检索和引用的地基；一旦外部先记住了某个地址或整数，再改就是全量迁移。

现状里可供外部使用的东西都不是引用，只是副本或内部接口：

- **导出文件**：`transcript.md` / `transcript.txt` / `transcript.srt` 和 `original.*` 是本地文件快照；路径、文件名（`<日期>_<content_hash 前 12 位>`）随输出目录和用户改名而变，不是可解析的标识。导出 Markdown 的标题来自 `original_filename`，用户可改。
- **本机 HTTP 接口**：`127.0.0.1:8765` 上给工作台自用的 BFF（`GET /api/recordings`、`/api/recordings/<id>` 等）。它不是对外 API：只绑 loopback；读没有 token；写要求 `X-PlugScribe-Token`；路径用 `tasks.id`；没有单条录音的网页路由（前端只有 `/`、`/settings`、`/about`，选中一条只是组件 state）。
- **SQLite**：`~/Library/Application Support/PlugScribe/plugscribe.sqlite3` 是应用内部数据库，不是接口，不应被外部程序依赖。
- **MCP**：现在没有。`HUB_VISION.md` 只把它列为最后一步的远期能力。

## 现状里哪里能长出身份

| 候选 | 是什么 | 能不能当公开 ID |
|---|---|---|
| `tasks.id` | `uuid.uuid4().hex`（32 位十六进制），当前 `/api/recordings/<id>` 用的键 | 不能。它是这个 SQLite 实例的随机主键：数据库重建、从音频重新导入都会新生成，且它本来就是对外接口里的内部键；按「内部主键与对外公开 ID 双层隔离」只能留作内部/旧接口兼容 |
| `tasks.content_hash` | 原音频字节的 SHA-256（`util.file_hash`），`NOT NULL UNIQUE`，去重主键，`inbox/<content_hash><suffix>` 也用 | 可以，是 `recording_key` 的天然来源：唯一、稳定、可离线重算、同一文件跨机器一致；只差把它宣布为公开契约 |
| `content_hash[:12]` 的目录前缀 | 导出目录名的一部分，48 bit | 不能。只是显示路径，且截断后不保证唯一、不能回查 |
| `transcript_hash` | transcript.json 的文件哈希 | 不是主体身份，是「转录版本」的候选；二者分开 |
| 标题、原始文件名、`source_path`、`recorded_at` | 展示/来源元数据 | 不能。可改、可重名、可缺失 |

把 `content_hash` 直接当 `recording_key`，沿用现有值，不新建列、不回填、不改 `inbox` 与 S3 路径。对外契约把它声明为**不透明字符串**：只承诺唯一、永久、可存储，不要求调用方按哈希验算或解释结构；未来若换 key 生成方式，外部无需迁移。

## 三层契约的细则

### `library_id`：库级命名空间

- 格式 `v_` + 10 位 Crockford Base32（约 50 bit），创建库时生成一次，写进 `app_state` 的 `library_id` 键并把副本落 `library.json` 随备份走；不做成每行一列。
- 显示名（「我的录音库」）可改、可重复；`library_id` 不可改、不可复用。
- 当前实例的 `library_id` 从第一次升级时生成（还没有值）；**不要用主机名、路径、设备名或用户邮箱生成**。
- 一个库一个 id。未来 Hub 是一个新库，用它自己的 id；若拆库/迁库，`library_id` 错配的语义由 `/v/` 路由处理（见下）。单机单库也要现在拼上，因为外部历史引用以后改不了。

### `recording_key`：录音对象键

- 直接用完整 `content_hash`（64 位小写十六进制）。它是原音频字节的 SHA-256：与标题、转录、来源设备无关；重转录不改它；从导出文件重新导入同一音频仍是同一个 key；同一内容出现在两台设备只保留一个 Recording（现有 M4 去重语义）。
- 不截断：`content_hash[:12]` 只配做目录名。不能用整数 `id`、文件名、路径、日期；也不能新建随机 `recording_key`（会多一张映射表、两套真相）。
- `content_hash` 在授权共享的库内不算秘密；不要把它当成可对外公开全网索引的匿名 ID。
- `recording_key` 永远和 `library_id` 一起出现。同一音频出现在两个库时，两个 `ref` 不同——这不冲突，`library_id` 决定问哪座库。

### 逻辑引用与解析规则

```text
ps:<library_id>:<recording_key>
```

- 这是外部系统（外部笔记、其他 App）**唯一该存进长期字段**的字符串。它不是可点击链接，是文本标识。
- 解析函数只写两份（Python / JS）：接受 `ps:` 全串、`library_id:recording_key`、裸 64 位 `recording_key`（视为当前库）；**拒绝 `https://` 输入**（不能把 locator 当 ID 传播）。解析只拆三段，不判断库是否在本地——库级校验是 `/v/` 和 API 入口的职责。
- `ps:` 前缀与 Go 服务名无关，是纯文本约定；在第一批外部引用落盘前如有正式命名变化可统一改，之后冻结。
- `tasks.id` 只读兼容：老工作台、老调用方还能用 `/api/recordings/<tasks.id>`；新生成的链接、新文档、MCP 结果一律不再发它。

## 定位符：虚拟占位域名与路由

### 可点击链接

```text
http://plugscribe.internal/v/<library_id>/r/<recording_key>
```

- **默认 `http://`，不用 `https://`**：占位域名永不真实解析。走 https 会在 webRequest 插件生效前先做 DNS/TLS 握手——扩展晚一步或浏览器安全策略较严时，会先被 `ERR_NAME_NOT_RESOLVED` / `ERR_CERT_AUTHORITY_INVALID` 截断；手机代理的 URL Rewrite 对 HTTPS 还要 MitM 证书。`.internal` 不是 HSTS 预加载域名，浏览器允许纯 http 请求，插件的 `webRequest` 和系统代理的 URL Rewrite 都能在明文阶段稳定捕获。
- 统一读一个部署常量 `PUBLIC_CANONICAL_ORIGIN=http://plugscribe.internal`；未配置 fail fast。**禁止读 `window.location.origin`** 生成分享链接（它会把 `127.0.0.1:8765` 写进外部笔记）。只支持这一个 http 值，不要把 `https://` 当默认或降级档。
- 选 `.internal` 不选 `.local`：`.local` 是 RFC 6762 mDNS 保留，浏览器会先走 mDNS 查询；`.internal` 无公共解析。
- 手机端没有本地代理时打不开，这是接受的降级：仍可拷贝 `ps:` ref 或 Tailscale/原图文件。不要为此上公网、买域名或做 `plugscribe://` 协议处理器。
- 不把 `plugscribe://` 自定义协议写进持久化笔记：网页版笔记会拦截非 http(s) 链接，手机端也没有注册。桌面端只能在 UI 内部渲染时转成该协议做体验增强（可选），不成为存储格式。

### 应用内路由与客户端重定向

- 工作台新增 `#recording=<library_id>:<recording_key>`（可选再带 `&t=<秒>`、`&end=<秒>`）；`#recording=<recording_key>` 视为当前库。打开后直接选中该录音详情。当前 UI 没有 per-recording 路由，选中是 `selectedId` state，所以这是新增项。
- 本机服务新增 `GET /v/<library_id>/r/<recording_key>`：`library_id` 匹配当前实例且命中 active → 302 到 `/#recording=<library_id>:<recording_key>`，有 `?t=` / `?end=` 时按白名单透传（见下）。
- 浏览器插件（Redirector / Header Editor / 同类 `webRequest` 层）把 `^http://plugscribe\.internal/v/(.*)$` 改写到 `http://127.0.0.1:<port>/$1`，再把 302 落到工作台。**必须是网络请求层插件，油猴脚本兜不了**（页面加载前域名解析就失败）。也可用系统级代理的 URL Rewrite（Clash/Surge/Quantumult X）。
- 不要用 `https://plugscribe.internal` 作默认或降级档：TLS 握手先于 webRequest 覆盖，手机端还要 MitM 证书。
- 换机器、换端口、将来换 tailnet 节点：只改客户端规则或部署常量，不改任何历史引用。

### 时间轴锚点（片段深链，第一版先占住格式）

- 片段定位符：`http://plugscribe.internal/v/<library_id>/r/<recording_key>?t=142.5`。`t` 是从音频开头算起的秒数：非负十进制，最多 3 位小数（`start_ms / 1000`，如 142.5）；可选 `&end=150.0` 表示片段终点。**不要用 URL Hash 的 `#t=`**——Hash 不会发给服务端，`/v/` 路由看不到，无法透传。
- 302 透传：`GET /v/<library_id>/r/<recording_key>?t=142.5[&end=150.0]` → `302 Location: /#recording=<library_id>:<recording_key>&t=142.5[&end=150.0]`。只透传白名单参数（`t`、`end`），其余丢弃；非法或越界的 `t` 忽略并仍打开录音详情（不要 404、不要报错）。
- 前端工作台从 hash 读 `t`：有播放器时把进度条 seek 到该秒并高亮对应时间戳字幕行（`end` 用于范围高亮）；播放器还没做时也要接受该链接并退化为打开整条录音。`?t=` 只是定位符的附属参数，不是身份，不拼进 `ref`。
- MCP 的 `structuredContent` 有 `start_ms` 时，`permalink` 必须自动拼上 `?t=<start_ms / 1000>`（有 `end_ms` 再带 `&end=<...>`），AI 拿到即可贴进 Obsidian。
- 不做 `#seg_08` 这类段序号锚点：重转录会改段号，时间才是稳锚点。

### 路由边界：`library_id` 错配

`/v/<library_id>/r/<recording_key>` 和按 key 查询的 API 都必须在进数据库前先校验 `library_id`：

1. 匹配当前实例：查 `content_hash`；命中 `merged` 行沿 `redirect_to` 到正本，响应带 `merged_from`。
2. 不匹配但命中跨库墓碑：`status=moved` → 301，`moved_to` 是新的 `ps:<new_library>:<key>`。
3. 不匹配且无墓碑：404（或 421 Misdirected Request），错误体 `{"error":"library_not_on_this_node","requested_library_id":"...","current_library_id":"..."}`，不返回录音数据。

**绝对禁止**：忽略 URL 里的 `<library_id>`，直接拿 `<recording_key>` 去本地库捞。`content_hash` 是内容地址，跨库相同并不代表同一份受权库的数据；静默回退会造成「看起来打开了，其实串库」。

## 墓碑与版本

当前 `content_hash UNIQUE` 已让完全同字节的文件不可能产生两条 Recording；本轮没有真正的合并/跨库迁移，因此**只先定语义，不建表**。真要支持时加一张 redirect/alias 表（`from_library_id`, `from_key`, `kind=merged|moved`, `to_ref`, `created_at`），或沿用同一语义的字段；不要直接删旧记录：

- 同库合并：旧 key 仍占一行，`status=merged`，`redirect_to` 指正本；查询时沿链最多 8 跳并检测环，返回正本并附 `merged_from`。
- 跨库迁移：源库 `status=moved`，`moved_to: ps:<new_library>:<key>`，`/v/` 返回 301。
- **引用的是录音主体，不是某个转录版本。** `transcript_hash`（现有）可作 `transcript_revision`；引用一段话时带 `transcript_revision` + `start_ms` / `end_ms` + 引文原文。重转录不改变 `recording_key`。旧 revision 是否能回查取决于是否保留旧 transcript 文件，不强承诺；不得把 revision 拼进 `recording_key`。
- `recorded_at`、`title`、来源设备、原始文件名都是元数据字段，随时可改，绝不参与身份。

## API 形状（建议）

现有 `/api/recordings`、`/api/recordings/<tasks.id>` 是工作台私有接口，保留不动。新增的公开读契约（v1，只读）：

```text
GET /api/v1/libraries/<library_id>/recordings/<recording_key>
GET /api/v1/libraries/<library_id>/recordings/<recording_key>/transcript?revision=<transcript_hash>
GET /api/v1/libraries/<library_id>/recordings?query=...&limit=...
GET /api/v1/libraries
```

单条响应骨架：

```json
{
  "ref": "ps:v_7Q2M9X4TKA:8f14e45fceea167a5a36dedd4bea2543...",
  "library_id": "v_7Q2M9X4TKA",
  "recording_key": "8f14e45fceea167a5a36dedd4bea2543...",
  "title": "2026-12-22 供应链复盘",
  "recorded_at": "2026-12-22T09:30:00+08:00",
  "duration_seconds": 1832.4,
  "transcript_revision": "sha256:...",
  "merged_from": null
}
```

- `ref` 永远在响应里回显；所有返回列表的项都带 `ref`（不只给内部 `id`）。`title` 是展示用、可改。
- 错误码：未知 key 404；错库上面那条 421/404；`moved` 301/308 带 `Location`；`merged` 200 + `merged_from`。
- 只在 loopback 或用户的 Tailnet/Hub 内可用；开公开 API 不在本提案范围。写操作以后另议，**ref 不是权限凭证**。
- 现有 `tasks.id` 字段可以留在私有 DTO 里，不写进新契约。新增 `ref` 字段是加法。

## MCP 访问（等 API 稳定之后）

按 `HUB_VISION.md` 的「最后加 MCP 的只读检索与引用」，MCP 只是同一条读 API 的薄包装，不直接读 SQLite、不重做业务规则：

- 工具：`list_libraries` → `search_recordings(query, library_id?)` → `get_recording(ref)` → `get_transcript(ref, revision?)`。一期只读，没有写入、没有 retry/retranscribe。
- 每个检索 hit 的 `structuredContent` 都带一份可引用信封：`{ref, permalink, title, recorded_at, transcript_revision, quote, start_ms, end_ms}`。有 `start_ms` 时 `permalink` 必须已自动拼 `?t=<start_ms / 1000>`（有 `end_ms` 再加 `&end=`）。只给内部 id（`tasks.id`）或只给文件路径的结果不算结果。
- 参数优先接受 `ref`；兼容 `recording_key`；不接受 `http` URL 做输入（照解析函数的规则）。返回中的文本片段带时间界限，供 AI 生成带来源的引用。
- MCP 资源 URI（若做）可用 `plugscribe://libraries/<library_id>/recordings/<recording_key>`，它只在协议层内使用，**不写进外部文档**。
- 权限：只开放用户显式授权的库，默认全关；`MCP 不是默认公开录音的开关。` 本地 stdio 或 loopback 优先；同机 MCP 也要读同一套 `/api/v1`，不再开第二条数据路。

## 外部写入：优雅降级

外部笔记里不写裸链接；用双层冗余（与 How-To Step 4 同形）：

```markdown
[《2026-12-22 供应链复盘》 — PlugScribe](http://plugscribe.internal/v/v_7Q2M9X4TKA/r/8f14e45f...)
```

```yaml
source_ref: ps:v_7Q2M9X4TKA:8f14e45f...
```

链接失效或服务关机时，标题和 `source_ref` 仍可被人类阅读、被全局搜索找到；不要在正文或 frontmatter 写 `source_path`、`output_dir`、`127.0.0.1`、tailnet 主机名或端口。引用某句话时链接可加 `?t=<秒>` 片段锚点。`transcript.md` 的 frontmatter 也写同一 `source_ref`（可选 `transcript_revision`）。所有「复制引用 / 复制 Markdown」按钮读同一个常量。

## 落地顺序（建议）

1. 文档定稿：本文 + 一份对外的「录音引用规范」；`ps:` 前缀在第一批外部引用落盘前冻结。
2. 生成 `library_id`（`app_state` + `library.json` 备份），以及 `recording_ref` 的纯函数（Python / JS）；给 `RecordingService` DTO 加 `ref` 字段。
3. 新增 `GET /api/recordings/by-key/<recording_key>`（返回 `{ref, library_id, recording_key, ...}`）与 `GET /v/<library_id>/r/<recording_key>` 302（透传 `?t=` / `?end=`）；工作台加 `#recording=` 路由并解析 `t`。旧 `#id=` / `tasks.id` 入口保留只读兼容。
4. 复制引用、导出 frontmatter 统一走 `PUBLIC_CANONICAL_ORIGIN=http://plugscribe.internal`；部署文档写 Redirector/Header Editor 规则和手机 URL Rewrite。
5. 之后：读 API v1 → 只读 MCP → 等 Hub。Hub 的个人版数据库不能被当网络共享盘。
6. 本地事件钩子：转录进入 `completed` 后异步投递 `transcription.completed` 的极简载荷；支持本地命令（stdin JSON）或 Webhook。载荷规范与安全边界见 `RECORDING_REFERENCE.md` 第 6 节；`examples/hooks/` 仅是仓库内的外部消费者案例，不属于产品内置功能。

## 不做什么

- 不新造随机 `recording_key`，不建映射表，不加数据库列；
- 不用 `tasks.id`、不用 `content_hash[:12]`、不用标题/文件名/path/时间当 `recording_key`；
- 不把真实部署地址、端口、tailnet 名写进任何引用；
- 不默认 `https://plugscribe.internal`，不靠自签证书或 MitM；
- 不把 `plugscribe://` 自定义协议写进外部笔记；一期不做协议处理器；
- 不建全局 resolver、不注册命名中心、不做公网域名/公网 API、不默认开 MCP；
- 不在 `library_id` 错配时忽略参数回退本地库；
- 不在 `content_hash` 上「可重算」承诺；对外只把它当不透明串；
- 不把 `transcript_revision` 拼进身份；不把可改的 `title` 当身份。
- 不把 `?t=` 时间锚点当身份，不做 `#seg_08` 段号锚点。

## 未决

- `library_id` 的首次生成时点与备份口径（`app_state` vs 独立的 `library.json`）在实现卡里定。
- Hub 是新建一个库还是一个「大库」收编多机：先各库一个 `library_id`，跨库迁移只定语义，不先建表。
- 早期是否立刻提供 `GET /v/...` 跳转（需要工作台加路由），或只发 `ps:` 文本引用。建议先发文本引用，链接后补。

## 修订记录

- v1（2026-12-23 00:30）：初稿。
- v2（2026-12-23 00:35）：默认 `PUBLIC_CANONICAL_ORIGIN` 改 `http://plugscribe.internal`（避免 https 在 webRequest 前卡 TLS 握手、手机端要 MitM）；补 `?t=` 时间轴锚点的 URL 格式、302 透传、前端 seek 与 MCP permalink 规则；落地顺序与未决补本地事件钩子留白。
- v3（2026-12-23）：实施本地事件钩子；`transcription.completed` 薄载荷、异步投递与安全边界见 `RECORDING_REFERENCE.md` 第 6 节。仓库内另有独立的外部消费者示例。

## 依据

- KB: `How-To：如何为自部署应用设计永久稳定链接架构` 与 9 张关联卡片（解耦、双层隔离、不透明标识符、墓碑重定向、优雅降级、命名空间前置、自定义协议局限、虚拟占位域名、social-archive 项目实战）
- `docs/product/HUB_VISION.md`：Hub 远期的演进顺序与「先稳定个人版录音 ID、内容哈希、来源、转录版本、标题、任务状态与数据迁移契约」
- `docs/archive/2026-09-21-m4-m5-self-use/M4_PRD.md`：录音库＝本机长期保存的内容资产；内容哈希去重
- 代码：`plugscribe/db.py`（`tasks.content_hash TEXT NOT NULL UNIQUE`）、`plugscribe/pipeline.py`（`id = uuid.uuid4().hex`）、`plugscribe/util.py`（`file_hash` = SHA-256）、`plugscribe/ui.py`（loopback BFF）

## 实施记录（2026-12-23）

- `plugscribe/references.py`：`parse_recording_ref` / `resolve_recording_ref` / `format_recording_ref` / `format_recording_permalink` / `parse_time_anchor`；`library_id` 的创建与 `app_state` + `library.json` 双份校验。
- `plugscribe/db.py`：打开数据库时确保 `library_id` 存在（`v_` + 10 位 Crockford），两份不一致 fails loud。
- `plugscribe/recordings.py` / `plugscribe/ui.py`：DTO 的 `ref`、`recording_key`、`permalink`、`library_id`；`/api/recordings/by-key/<recording_key>`、`/api/v1/libraries/<library_id>/recordings/<recording_key>`、`/v/<library_id>/r/<recording_key>` 302（`?t=` / `?end=` 白名单透传）。`library_id` 错配 421 `library_not_on_this_node`，不查本地库。
- `frontend/src/lib/reference.ts` + `pages/library-page.tsx` + `components/recording-detail.tsx`：`#recording=<library_id>:<recording_key>&t=` 解析、定位到录音详情、时间锚点高亮、复制引用。
- `plugscribe/export.py`：导出的 `transcript.md` frontmatter 写 `source_ref`。
- `tests/test_recording_references.py`：`parse_recording_ref` 边界、`library_id` 强校验（错库先拒、不泄漏/不查询）与身份备份冲突测试。
- 对外规范与重定向规则见 `RECORDING_REFERENCE.md`。
