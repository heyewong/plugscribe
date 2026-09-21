# PlugScribe M4 第一轮实现记录

日期：2026-09-21

## 已交付

- React + TypeScript + Vite 前端，使用 Tailwind CSS、shadcn/ui、Radix 和 Lucide。
- 录音库成为默认入口；日期分组、搜索、处理筛选、失败筛选和主题标题在同一列表完成。
- 设备只作为录音来源和筛选条件，不成为第二套文件列表，也不成为强制目录层级。
- 录音详情使用桌面分栏、窄窗口 Sheet；支持打开产物、重试、重新转录、手工标题和显式重新生成标题。
- 设置从录音库移出，分为转录、AI 标题、文件与设备、启动与诊断四个 pane。
- 多来源配置、设备/来源/批次数据、跨设备内容哈希去重和多个来源追溯。
- `safe_to_disconnect` 与 `all_supported_recordings_secured` 分开计算；没有设备文件删除接口或 UI。
- DeepSeek 标题是转录完成后的独立后处理；失败不会改变转录完成状态。
- 正式凭据写入 PlugScribe 自己的 macOS Keychain；前端只能读取“已配置/未配置”。
- 研发测试文件只通过 `PLUGSCRIBE_DEEPSEEK_API_KEY_FILE` 显式启用，不检测或读取 pi。

## 当前本地 API

- `GET /api/recordings`
- `GET /api/recordings/:id`
- `PATCH /api/recordings/:id/title`
- `POST /api/recordings/:id/title/generate`
- `GET /api/settings`
- `PATCH /api/settings`
- `POST /api/settings/title-provider`
- `POST /api/settings/title-provider/check`
- `GET /api/runtime`
- `GET /api/devices`

旧 `/api/status` 和 `/api/task/:id` 暂时保留兼容；新 UI 已不依赖这两个读取接口。

## 验证结果

- Python：`67` 项测试运行，`66` 项通过、`1` 项按环境跳过。
- 前端：TypeScript 生产构建通过；ESLint 通过。
- 生产静态资源、统一录音 API、详情读取和手工标题保存已通过本地端到端浏览器验证。
- 使用 PlugScribe 私有测试 Key 和 5 段合成中文转录完成真实 DeepSeek 调用，5/5 返回满足长度与 JSON 校验的标题。
- 2026-09-21 经用户明确授权，用 Sony ICD-PX470 做真实设备验收：扫描发现 18 条录音，16 条已有本地副本、2 条新增；等待与导入失败均为 0，18 条均通过本地副本校验。重复扫描确认 18/18 被识别为已有录音，没有重复入库。
- 两条新增录音均由本机 Whisper 转录完成，并由 DeepSeek 生成主题标题；只发送生成标题所需的转录文本采样，没有把音频上传到 MiniMax。原始文件名未改变。
- 实机验收发现并修复：无设备时的幽灵设备卡、单来源批次未归属设备、设备侧边栏把 `REC_FILE` 当型号、列表把处理耗时当录音时长。现从设备根目录 `capability_02.xml` 读取 `ICD-PX470`，录音时长从已导入的本地音频探测；运行界面已核对侧边栏型号。
- 用户在 Finder 弹出时遇到“ChatGPT 正在使用 REC_SDCARD”：只读 `lsof` 确认为本任务启动的 PlugScribe 后台扫描进程正持有设备 MP3；正常停止该进程后释放句柄，用户成功弹出。未强制推出、未修改或删除设备文件。现已修复重复扫描：已知来源签名未变且本地已校验副本存在、大小一致时，只检查来源元数据，不再打开设备音频；新文件、来源变化、本地副本缺失或尺寸异常仍走完整哈希/复制校验。两个来源设备的重复内容均有 fast-path 回归测试。修复后在 PlugScribe 保持运行时实机复插：PX470 型号识别正确，18/18 个文件判定为已入库，0 个新任务、等待或导入失败；`lsof` 检查 REC_SDCARD 和 IC RECORDER 均无打开文件。用户随后通过 Finder 正常弹出两个卷；服务继续运行，设备转为离线，录音库仍保留 18 条。
- 经用户授权，将 DeepSeek Key 写入 PlugScribe 专属 macOS Keychain。弹出后以无研发密钥环境变量的正常方式重启：凭据显示已配置；PX470 保持离线且型号不退化为卷名；18 条录音全部仍为完成状态，两条 AI 主题仍保留。离线型号持久化回归已纳入测试。

DeepSeek 请求采用当前官方 `deepseek-flash`、JSON Output、关闭思考模式和有限输出长度；实现依据：

- <https://api-docs.deepseek.com/api/list-models/>
- <https://api-docs.deepseek.com/guides/json_mode/>
- <https://api-docs.deepseek.com/guides/thinking_mode/>

## 下一轮验收

1. 使用至少两台真实 USB 录音设备验证独立批次、断连、重复插拔和跨设备重复内容。
2. 验证用户在设备或 Finder 中自行删除原件后，录音库副本、转录、标题和产物不受影响。
3. 继续评测更多真实录音的标题质量，尤其是短语音、无语音与多主题长录音。
4. 完成菜单栏原生入口和 macOS 登录项运行态收尾。
