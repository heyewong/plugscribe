# PlugScribe M4 PRD：录音库、主题标题与界面重构

- 状态：已定义，待实现
- 日期：2026-09-21
- 产品与 UI 负责人：Codex 主代理
- 常规后端实现：`gpt-5.6-luna`

## 一句话定义

PlugScribe 是一个安静工作的本地录音库：一个或多个 USB 录音设备接入后，录音被完整复制、去重、转录并保存在库中，再以容易识别、容易搜索、仍能追溯原文件的主题呈现。

它不是“插入设备自动识别”工具，也不是堆满运行参数的转录控制台。设备识别只是输入能力，录音内容才是产品主体。

## 本阶段要解决的问题

当前实现把品牌、设备状态、处理统计、设备文件、任务列表、结果详情和设置表单堆在同一页面。它暴露了内部流水线，却没有形成用户心智：

- `PlugScribe` 品牌被功能性说明稀释，像设备管理器而不是一个独立产品。
- “设备文件”和“处理任务”是同一录音的两个技术视图，造成重复列表和认知负担。
- 页面依赖大量说明文字解释状态，空间和操作层级本身没有说清楚。
- 设置与日常列表共享一条长页面，低频参数挤压高频内容。
- 完成后的录音仍以机器文件名作为主标题，用户很难从历史列表中定位内容。
- 当前 UI 是 `plugscribe/ui.py` 内的单文件 HTML/CSS/JS，多轮字符串替换已经使视觉重构和测试维护变得脆弱。

## 产品目标

M4 完成后，用户应当得到以下体验：

1. 打开应用，第一眼看到 `PlugScribe` 和按日期组织的录音主题，而不是设备说明。
2. 一条录音在界面里只出现一次；导入、转录、标题生成是它的状态，而不是三套列表。
3. 转录完成后，AI 为录音生成简短主题标题；原始文件名、日期、时长始终保留且可见。
4. 设置离开录音列表，成为独立页面；普通选项先出现，高级参数按服务折叠。
5. 大多数状态通过位置、图标、颜色、进度和按钮可用性表达，只在错误或不可逆操作时写完整说明。
6. 没有 API、设备未接入或标题生成失败时，转录主链路仍然可用。
7. 用户能明确知道哪些录音已经完整进入 PlugScribe；此后即使用户在录音设备或 Finder 中自行删除原文件，也不影响录音库。
8. 同一台或不同设备再次出现相同录音时，只补充来源记录，不重复复制、转录或生成标题。

## 本阶段不做

- 不修改、移动或重命名录音设备上的原文件。
- 不把 AI 生成标题写回音频文件名或现有产物目录名。
- 不同时生成摘要、观点、待办等大段 AI 内容；M4 只做主题标题。
- 不把设置做成首页抽屉或长折叠区。
- 不因为引入 React 而重写可靠导入、SQLite 队列、转录或通知内核。
- 不默认把使用本地 Whisper 的用户转录内容发送到云端；启用 AI 标题必须明确确认。
- 不实现账号系统、云同步、团队协作或删除原件。
- 不提供删除设备录音的按钮、命令或自动化，也不调用设备删除接口。PlugScribe 只证明录音是否已安全进入库；删除完全由用户在录音设备或 Finder 中自行完成。

## 核心用户心智：库与设备分离

M4 必须建立清楚的两层关系：

```text
USB 设备 = 可移除的收件箱
PlugScribe 录音库 = 本机长期保存的内容资产
```

设备负责“录进来”，录音库负责“留下来”。录音一旦通过内容哈希校验进入本地对象存储，它的生命周期就与设备分离：

- 拔出设备，不影响正在从本地副本进行的转录。
- 用户在设备上删除原文件，不会删除 PlugScribe 中的音频副本、转录或主题。
- 再次插入仍保留文件的设备，相同内容由 SHA-256 去重，不会重复转录。
- 同一录音出现在两台设备上，录音库仍只有一个 Recording，但详情保留两个来源。
- 同名但内容不同的录音仍然是两条独立 Recording。

### 是否按设备分组

数据层必须按设备保存来源，界面默认不按设备分组。

用户长期查找的是“哪次访谈/会议说了什么”，通常按主题和日期回忆，而不是按哪支录音笔回忆。强制设备分组会把可移除介质变成内容层级，设备更换后也会让库碎片化。

正确结构是：

- `录音库` 是默认入口，按日期组织，可搜索主题、文件名和内容。
- `设备` 是侧边栏中的来源分组；点击设备相当于给录音库加来源过滤，并同时显示本次导入状态。
- 录音详情显示来源设备和首次导入时间，但来源不是主标题。
- 用户可以主动选择“按设备分组”，但这不是默认视图。

### 两种“安全”状态

界面必须区分：

1. `可以断开`：当前没有读取该设备的操作，可以拔出。
2. `已安全导入`：本次扫描发现的所有支持格式录音都已有经过哈希校验的本地副本。此后如果用户自行在设备上删除这些录音，录音库不受影响。

第二个承诺更强。只有本批次所有条目都属于 `verified` 或 `duplicate_with_verified_object`，且没有等待稳定、复制中或导入失败，才能显示。若设备在完成扫描后又新增录音，状态必须退回扫描/导入中，不能沿用旧承诺。

安全状态必须带范围，例如“本次 12 条录音已安全导入”，不能笼统声称整台设备所有文件都已备份。未支持的文件格式不计入，也不能暗示已保存。这里的信息只是一份导入凭证，不是删除入口。

## 核心信息模型

内容界面只暴露一个核心对象：`Recording`。当前数据库中的 task 继续承担持久化实体，但 API 对前端提供统一的录音视图。设备与来源是 Recording 的 provenance，不是另一套内容对象。

每条录音包含：

- `topic_title`：AI 或用户给出的主题标题；成功后成为主标题。
- `original_filename`：永不被 AI 修改，作为追溯依据。
- `recorded_at`：优先用来源修改时间，未来可读取音频元数据。
- `duration_seconds`：音频时长。
- `stage`：等待、导入、转录、生成标题、完成、失败。
- `transcript_preview`：详情页中的转录预览。
- `artifacts`：Markdown、TXT、SRT 和输出目录。
- `title_source`：`llm`、`manual` 或 `fallback`。
- `sources`：一个或多个来源设备、原路径和导入时间。

列表主信息顺序固定为：

```text
主题标题
日期 · 原始文件名 · 时长
```

如果标题尚未生成，则临时以去扩展名后的原文件名作为主标题；这只是 fallback，不冒充 AI 结果。

## 主要用户流程

### 日常使用

1. PlugScribe 在后台发现并安全导入录音。
2. 侧边栏底部出现一条轻量设备/导入状态；首页列表新增录音行。
3. 录音行依次显示导入、转录、标题生成状态。
4. 转录成功即视为核心任务完成，标题生成作为可重试的后处理，不反向把转录标记为失败。
5. 标题生成成功后，列表主标题原位更新；用户可打开详情、搜索、复制文字或打开产物。

### 插入一台或多台设备

1. 侧边栏“设备”组出现已连接设备；用户可为它改成“采访录音笔”等名称。
2. 每台设备独立扫描、等待稳定和创建导入批次，一台设备失败不阻塞另一台。
3. 设备页显示本次发现、已复制、已存在、等待和失败数量；复制中的条目有明确阶段。
4. 所有支持格式录音都完成校验后，设备项和设备页显示“本次录音已安全导入”。
5. 用户可以拔出设备，也可以稍后在设备或 Finder 中自行删除该批录音；转录和标题生成继续读取本地对象。
6. 再次插入时，保留的旧文件只记录为已存在，新文件才进入处理队列。

### 查找历史录音

1. 用户在顶部搜索主题、原文件名或转录文字。
2. 用户可用“全部 / 处理中 / 需处理”过滤。
3. 列表按日期分组，默认最新在前。
4. 点击一行，在右侧详情面板查看转录与文件操作，不跳走列表上下文。

### 设置

设置是独立路由，支持 `⌘,` 打开，分为四个页面：

- 转录：服务、模型、语言、输出内容。
- AI 标题：启用开关、PlugScribe 自己的 API Key、模型、连通性测试。
- 文件与设备：已配置设备/来源目录、添加来源、输出目录。
- 启动与诊断：登录启动、扫描间隔、稳定窗口、运行状态和预检。

设置保存成功后立即生效；未改动时不出现保存提示，离开有未保存内容时才阻止。

## AI 主题标题

### 行为

- 触发点：结构化转录结果已经落盘之后。
- 与转录解耦：标题接口超时、限流、无 Key 或返回非法内容，不影响 `completed` 转录状态。
- 输入：原始文件名、录音日期，以及转录文本的受控采样。
- 长文本采样：默认取开头 6,000 字、中部 3,000 字、结尾 3,000 字；去掉空白和重复段后再发送。
- 输出：严格 JSON，形如 `{"title":"……","confidence":0.92}`。
- 标题要求：8–22 个中文字符为主；使用具体名词短语；不带日期、文件名、句号、引号，不以“关于”开头，不虚构人名或结论。
- 用户手动修改后，`title_source=manual`，任何自动重试都不得覆盖。
- 用户可显式选择“重新生成”，确认后才替换当前 AI 标题；手工标题需要二次确认。
- 幂等键使用 `transcript_hash + provider + model + prompt_version`。

### 凭据与隐私

研发阶段已按用户授权，将现有 DeepSeek Key 一次性复制到 PlugScribe 自己的测试密钥文件：`~/Library/Application Support/PlugScribe/secrets/deepseek-api-key`。文件权限为 `0600`，不在仓库内。这个动作只为开发和真实接口测试提供凭据；PlugScribe 的产品代码不读取、检测或依赖 pi。

M4 的凭据策略：

1. 正式产品中，用户在 PlugScribe 的“AI 标题”设置里填写或更新 DeepSeek API Key；PlugScribe 不查找其他软件的配置。
2. 后端把正式 Key 保存到 macOS Keychain，service 使用 PlugScribe 自己的命名空间；`config.json` 只保存启用状态、provider 和 model，不保存 Key 或其他软件路径。
3. 前端只能读取“已配置/未配置”，永远不能读回 Key。更新时使用 write-only password 字段；删除凭据需要显式确认。
4. 研发和自动化测试允许通过 `PLUGSCRIBE_DEEPSEEK_API_KEY_FILE` 指向 PlugScribe 自己的 `0600` 测试密钥文件；此入口不出现在普通用户 UI 中。
5. HTTP Authorization、请求体和 Key 永不写日志、数据库、错误提示或前端状态 API。
6. 默认模型使用 DeepSeek 官方接口的 `deepseek-flash`。
7. 现有用户升级后，AI 标题默认关闭；只有用户配置 PlugScribe 自己的 Key，并确认“转录文本会发送给所选服务”后才开启。
8. 用户修改或卸载任何其他软件都不能影响 PlugScribe；只有 PlugScribe 自己的 Key 被撤销、删除或失效时，标题服务才进入失败回退。

DeepSeek 官方目前支持 JSON Output；实现时必须同时设置 JSON response format、在提示中明确要求 JSON，并处理偶发空内容。参考：[JSON Output](https://api-docs.deepseek.com/guides/json_mode/) 与 [Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/)。

### 数据与 API

建议新增 `recording_titles` 表，而不是继续扩张转录 task 状态：

```text
task_id              PRIMARY KEY → tasks.id
title                TEXT
source               llm | manual | fallback
status               pending | generating | succeeded | failed | disabled
provider             TEXT
model                TEXT
prompt_version       TEXT
transcript_hash      TEXT
confidence           REAL
last_error           TEXT
generated_at         TEXT
edited_at            TEXT
updated_at           TEXT
```

设备与来源需要显式建模：

```text
devices
  id, stable_key, display_name, manufacturer, model, serial,
  first_seen_at, last_seen_at, updated_at

sources
  id, device_id, adapter_type, display_name, root_path,
  volume_uuid, volume_name, relative_root, enabled,
  first_seen_at, last_seen_at

task_sources（沿用并迁移）
  task_id, source_id, source_path, original_filename,
  source_size, source_mtime_ns, imported_at, last_seen_at

ingest_batches（由现有 batches 演进）
  id, source_id, started_at, scan_finished_at, verified_at,
  files_seen, verified, duplicates, waiting, failed

ingest_batch_items
  batch_id, task_id, source_path, status, content_hash,
  verified_at, last_error
```

`stable_key` 优先使用系统可得的 USB serial / volume UUID 组合，但不能假设所有录音设备都提供稳定序列号。无法稳定识别时，使用设备型号、卷信息与用户确认建立本机身份；用户自定义名称优先显示。SD 卡或挂载卷是 Source，不必等同于物理 Device。

录音库的去重主键仍是内容哈希，不是设备 ID、路径、文件名或修改时间。`task_sources` 让一个 Recording 可以对应多个来源。

新增或调整的本地 API：

- `GET /api/recordings`：分页、搜索、状态过滤、按日期排序。
- `GET /api/recordings/:id`：详情、完整元数据和转录预览。
- `POST /api/recordings/:id/title/generate`：生成或重新生成标题。
- `PATCH /api/recordings/:id/title`：保存手工标题。
- `GET /api/settings` 与 `PATCH /api/settings`：替代前端读取整份内部配置。
- `POST /api/settings/title-provider/check`：只返回可用/不可用及可读原因。
- `GET /api/runtime`：设备、worker、导入批次等短暂运行状态。
- `GET /api/devices`：已知设备、连接状态、最近一次批次和安全状态。
- `GET /api/devices/:id`：设备详情、来源 roots、导入历史与本次批次。
- `PATCH /api/devices/:id`：只允许修改显示名称和启用状态。
- `POST /api/sources`：添加文件夹或 USB 来源；不得接受落在输出/应用数据目录内的路径。

兼容期保留现有 `/api/status` 和 `/api/task/:id`，新 UI 不再依赖它们；确认新接口稳定后再删除。

## 前端技术方向

前端从 `ui.py` 的内嵌页面迁移到独立的 Vite + React + TypeScript 应用，构建产物仍由现有 Python 本地 HTTP 服务提供，不引入远程前端服务。

采用：

- `shadcn/ui`（Radix 组件版本）与 Tailwind CSS 作为可控的组件基础，不使用成品主题直接套壳。
- Lucide 图标。
- TanStack Query 管理轮询、缓存与 mutation 状态。
- TanStack Table 只负责录音列表的排序、过滤和列模型；第一版最多读取 200 条，不先引入虚拟滚动。
- React Router 管理录音库和独立设置路由。

shadcn 的 Sidebar 是可组合、可折叠的应用导航基础；Data Table 官方建议按具体数据需求组合而不是套一个万能表格。参考：[Sidebar](https://ui.shadcn.com/docs/components/base/sidebar)、[Data Table](https://ui.shadcn.com/docs/components/base/data-table) 和 [Theming](https://ui.shadcn.com/docs/theming)。

## 实施顺序

### M4.1 领域与接口

- 引入统一 recordings API。
- 把单一 `source_dir` 兼容迁移为 sources 列表，支持多个设备独立扫描。
- 建立设备、来源、批次条目与 Recording 来源关系。
- 增加标题表、迁移和 title service 接口。
- 保持旧 UI 可运行，完成后端回归测试。

### M4.2 新 UI 壳与录音库

- 由 Codex 主代理亲自完成 React/shadcn 工程、视觉 token、侧边栏、录音列表、详情面板和状态交互。
- 实现录音库默认视图、设备来源筛选和设备批次页；不把设备变成录音库的强制目录层级。
- 新旧 UI 可用构建开关切换，直到核心操作一致。

### M4.3 AI 标题

- 实现 PlugScribe 独立的 Keychain 凭据存储，并用已复制的测试 Key 完成真实 DeepSeek 验证。
- 完成生成、失败回退、手工编辑、重试、隐私确认与幂等。
- 用真实长短转录各验证至少 5 条标题质量。

### M4.4 设置与收尾

- 迁移成独立设置页面。
- 删除首页旧设置、重复文件列表和大统计卡。
- 完成键盘、空状态、错误状态、窄窗口和深色模式验收。
- 移除 `ui.py` 的 HTML 字符串替换链，仅保留静态资源服务与 API handler。

## 验收标准

### 产品

- 首页顶端和侧边栏品牌始终显示 `PlugScribe`，不再使用“插入设备自动识别”作为产品名称或主标题。
- 同一录音只出现一行，不再同时出现“录音文件”和“处理任务”两套列表。
- 默认入口明确叫“录音库”；一个或多个设备显示在独立的“设备”来源组。
- 设置不出现在录音列表页面的文档流中。
- 完成录音以主题为主标题，同时可直接看见日期和原文件名。
- 搜索主题和原文件名均可命中。
- 无设备时历史录音仍是首页主体，设备缺席不显示持续错误。
- 用户在设备上删除原文件或断开设备后，已导入录音、标题、转录和产物仍可完整访问。
- 同一内容从同一或不同设备再次出现时不重复转录，详情可看到多个来源。
- 只有批次内全部支持格式录音经过校验或命中已校验对象时，才显示“已安全导入”。界面没有任何删除设备录音的操作。

### 标题

- Key 不进入配置、数据库、日志、快照或前端。
- 标题失败不改变转录完成状态，也不阻止打开产物。
- 手工标题不会被后台任务覆盖。
- 相同 transcript hash 与 prompt version 不重复计费生成。
- 空转录、无语音和少于 20 字的转录不调用 LLM，直接使用 fallback。
- 所有外部响应经过类型、长度和字符清洗后才入库。

### UI

- 1280×800 下无需滚动即可看到品牌、搜索、过滤器和至少 7 条录音。
- 900 px 宽时侧边栏可折叠，详情使用覆盖面板；不出现横向滚动。
- 仅凭键盘可搜索、切换过滤、打开录音、关闭详情和进入设置。
- 错误色只用于真正需要处理的失败，连接正常和完成状态不铺大面积绿色。
- 页面不使用解释性副标题填补布局；常态说明文字不超过一行。

### 回归

- 现有导入完整性、去重、断开设备后继续转录、重试、通知幂等和输出文件测试全部继续通过。
- 新增多设备独立扫描、同内容跨设备去重、来源删除不删库、批次安全状态失效与旧单目录配置迁移测试。
- 新增标题数据迁移、凭据权限、脱敏、超时、非法 JSON、手工标题保护和幂等测试。

## 完成定义

M4 只有在以下条件同时满足时才算完成：用户能从一个清晰的录音库完成日常查找与打开结果；至少两台来源可独立导入并正确去重；设备页能可靠说明本批录音是否已安全进入库；用户自行删除设备原文件不影响库；设置已完全离开首页；至少一条真实录音通过 DeepSeek 生成合格主题；关闭或破坏标题服务不会影响任何转录结果；旧 UI 字符串拼接实现已退出主路径。
