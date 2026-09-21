# M4 Luna 开发交接：非 UI 部分

执行模型：`gpt-5.6-luna`

开始前必须完整阅读：

1. [`M4_PRD.md`](./M4_PRD.md)
2. [`M4_UI_SPEC.md`](./M4_UI_SPEC.md)
3. 项目根目录 `README.md`

## 你的任务

只实现 M4 的普通后端与测试工作，为 Codex 主代理亲自实现的新 UI 提供稳定接口。不要修改视觉设计、页面结构、CSS、React 组件或文案层级。

## 交付 A：统一录音 API

- 为现有 task 建立面向 UI 的 Recording DTO。
- 实现 `GET /api/recordings`：支持 `query`、`status`、`limit`、`offset`，默认录音日期倒序。
- 实现 `GET /api/recordings/:id`。
- 搜索至少覆盖主题和原始文件名；全文转录搜索可以先用 SQLite `LIKE`，不要求引入 FTS。
- 保留旧 API 兼容，不删除现有 handler。
- 不向前端返回完整内部配置、凭据、Authorization header 或敏感错误对象。

## 交付 B：多设备、来源与安全导入

- 把现有单一 `source_dir` 向后兼容迁移为 sources 列表；旧配置第一次启动后自动产生一个 source。
- 新增 devices、sources 和 ingest_batch_items；迁移现有 batches/task_sources，不丢历史来源。
- 每个 source 独立扫描和创建批次，一台设备离线或失败不阻塞其他 source。
- 设备身份优先取系统 serial/volume UUID；拿不到时使用可解释的 best-effort fingerprint，并允许用户命名。不得用卷标或绝对路径单独充当稳定设备 ID。
- 内容哈希仍是 Recording 去重依据；同一内容跨设备只建立新的 task_source。
- 计算两种状态：`safe_to_disconnect` 与 `all_supported_recordings_secured`，不得混为一个布尔值。后一个字段只证明本批录音已进入库，不授权软件执行删除。
- 只有批次所有支持格式条目均已哈希校验或命中已校验本地对象，且无等待/复制/失败时，才能给出 `all_supported_recordings_secured=true`。
- 设备新增文件或批次重新打开后，旧安全结论不得继续代表新批次。
- 来源文件或整台设备消失时，只更新 presence；不得级联删除 task、本地对象、标题或产物。
- 实现 devices/source API 与设备显示名称修改；删除 source 配置也不得删除录音库内容。
- 不实现任何设备文件删除 handler、action 或后台清理逻辑。

## 交付 C：标题持久化与服务边界

- 新增 `recording_titles` 表和可重复执行的数据库迁移。
- 实现 `TitleGenerator` 小接口与 DeepSeek 实现，不把它塞进 transcriber。
- 标题任务在转录结果落盘后触发，失败不改变 task 的 completed 状态。
- 实现 JSON 输出验证、8–22 中文字符目标、最大长度硬限制、去引号/换行和空输出处理。
- 实现 `transcript_hash + provider + model + prompt_version` 幂等。
- 实现手工标题保护、显式重新生成与失败重试。
- 空转录、无语音或文本少于 20 字时不请求 LLM。

## 交付 D：PlugScribe 独立凭据存储

- 定义小型 `CredentialStore` 接口，并实现 macOS Keychain 后端；service/account 使用 PlugScribe 自己的稳定命名空间。
- 设置 API 接受 write-only `api_key`，保存后只返回 `configured: true/false`，任何 GET 都不能返回 Key。
- config 只保存 `title_provider`、`title_model` 和启用状态，不保存 Key、Key 文件路径或其他软件配置路径。
- 不检测 pi 是否安装，不读取 `~/.pi`，不解析任何第三方 agent/provider 配置。
- 研发测试允许通过 `PLUGSCRIBE_DEEPSEEK_API_KEY_FILE` 指向 `~/Library/Application Support/PlugScribe/secrets/deepseek-api-key`；要求普通文件、当前用户所有且权限不宽于 `0600`。该机制不得出现在普通用户 UI。
- Key 只在发请求前进入内存，不打日志、不进入 snapshot/API；测试依赖必须注入假 CredentialStore。
- DeepSeek API model 默认使用官方 `deepseek-flash`。
- HTTP client 设置连接与总超时，重试只覆盖明确的短暂网络/5xx/429 错误并限制次数。

## 交付 E：设置与运行状态 API

- 新增最小化的公开 settings DTO 与 PATCH handler。
- 新增标题 provider 连通性检查；该接口不得触发真实标题落库。
- 把设备/worker/批次状态放到独立 runtime DTO，避免 recordings 请求携带整页快照。
- runtime DTO 对每台设备返回当前批次计数、`safe_to_disconnect`、`all_supported_recordings_secured` 和状态原因。
- 保持现有 Host、Origin、token 和路径边界保护。

## 必测场景

- 旧数据库自动迁移，已有任务不丢失。
- recordings 排序、分页、状态过滤、主题/文件名搜索。
- 旧 `source_dir` 配置迁移、多 source 独立扫描、单设备离线不阻塞其他设备。
- 同内容同设备/跨设备去重，同名不同内容不去重，一个 Recording 保留多个来源。
- 复制中、等待稳定、失败、duplicate、全部 verified 时两种安全状态的真值表。
- 用户删除设备原文件、移除 source 配置和设备离线都不删除录音库内容。
- DeepSeek 正常 JSON、空内容、非法 JSON、超长标题、超时、429、5xx。
- 生成成功、生成失败、重启恢复和幂等不重复请求。
- 手工标题不被后台重试覆盖。
- 无语音/极短文本不请求外部服务。
- Keychain 未配置、保存/读取失败，以及研发 Key 文件权限过宽、所有者错误或文件不存在。
- status/settings/error/log 中均不出现测试 Key。
- 现有全部导入、转录、通知与 UI API 回归测试继续通过。

## 禁止事项

- 不修改 `frontend` 中的布局、组件、样式或文案。
- 不在 `plugscribe/ui.py` 继续追加 HTML 字符串替换。
- 不直接把标题生成变成新的 task stage，避免污染可靠转录状态机。
- 不把 Key 复制到仓库、`config.json`、SQLite 或测试 fixture 的真实值中。
- 不创建任何删除设备文件的 API、UI 能力或定时任务；安全状态只能只读告知。
- 不因标题失败重试转录，也不因重新转录无条件覆盖手工标题。
- 不引入 Celery、Redis、独立服务或通用 job framework。

## 交付格式

每个交付批次都要包含：改动摘要、迁移说明、API 示例、测试命令与结果、未完成项。不要宣称真实 DeepSeek 调用通过，除非确实用用户授权的 Key 完成了脱敏验证。
