# PlugScribe M2 日常可用 Beta 验收记录

- 日期：2026-09-12
- 依据：`M2_PRD.md`
- 当前提交：本轮 M2 Beta 收尾提交（以 Git 历史为准）
- 结论：真实 Sony 的“等待设备 → 插入 → 批次导入通知 → 手动弹出 → 断开后后台转录 → 完成通知 → 打开 Markdown”已手动通过；真实任务的异常退出恢复、优雅退出后的重启恢复、完成通知幂等、登录启动项开关，以及复制中物理弹出后的失败保护与重新插入恢复也已通过。M2 手动验收项已完成。

## 已实现并自动验证

- 单入口 `python3 -m plugscribe app --config config.json` 同时启动本地 Dashboard 和 worker。
- worker 使用每个应用数据目录的单实例锁；第二个同配置实例会被拒绝。
- 首次无配置时显示设置页；保存前分别检查目录边界、来源、输出、应用数据、FFmpeg、whisper-cli 和本地模型。
- 配置使用临时文件和原子替换；设置修改保留已有应用数据目录、可执行程序和任务数据库。
- M1 任务表向前迁移，增加任务开始/完成时间和耗时，不删除原任务、哈希、输出路径或结果。
- Dashboard 显示设备等待/连接、worker 状态、最近扫描、当前任务、文件、任务、错误和结果预览。
- 导入和转录分阶段：批次完成通知在本地副本校验完成后先发送，转录随后只读取本地副本。
- 启动恢复会继续处理已导入但未完成的任务，并消费未发送的完成/失败通知。
- 用户退出发生在转录或导出期间时，任务会保留为可恢复阶段；下一次启动从本地副本继续，而不是丢失录音。
- Dashboard 可立即扫描、重试单条/全部、打开已记录的 Markdown/输出目录，以及运行预检和保存设置。
- 打开结果只接受任务 ID 和固定类型，服务端校验路径位于配置的输出目录内，不接受任意客户端路径。
- POST 写操作验证 `Host`、`Origin` 和启动时令牌；错误请求返回稳定 JSON。
- 扫描、批次、通知 outbox、任务耗时和 worker 状态持久化到 SQLite。
- 批次满足“无等待稳定、无导入失败、有新录音”时才建立导入完成通知；重复文件不阻塞，导入中断不通知可弹出。
- 通知事件按事件键幂等；通知失败只保留 outbox 错误，不改变任务结果。
- 登录时启动使用用户级 LaunchAgent，只处理 PlugScribe 自己创建的条目。
- 真实运行时 Dashboard 已显示 Sony 历史任务 `260903_1603.mp3`，设备拔出后显示“等待设备”，worker 仍为 running；立即扫描请求成功入队。

## 自动测试

`python3 -B -m unittest discover -s tests -v`

- 29 项测试通过。
- 当前沙箱禁止绑定本地端口，因此 HTTP 集成测试在普通沙箱运行中跳过；在允许本地监听的环境中单独运行通过。
- 覆盖单 worker 生命周期、配置预检/原子保存、M1 数据迁移、导入与转录分离、拔出后继续转录、启动恢复通知、批次导入中断、通知幂等、通知失败保留 outbox、界面重试、HTTP 授权和结果路径边界、登录启动项边界，以及全部 M1 回归测试。

## 真实 Sony 记录

此前已完成 Sony ICD-PX470 的 M1 完整链路：

- USB 大容量存储挂载为 `IC RECORDER` 和 `REC_SDCARD`。
- 来源目录：`/Volumes/REC_SDCARD/PRIVATE/SONY/REC_FILE/FOLDER01`。
- 样本：`260903_1603.mp3`，约 84.8 MB、58 分 54 秒、双声道 44.1 kHz。
- 真实本地模型 `ggml-large-v3-turbo.bin` 转录成功，生成 1,035 个时间段和 17,977 个字符。
- 原件、应用导入副本和输出音频 SHA-256 均为 `61baae5267f8048cda1086339a1a91b9ce0b12342a798931e7fbf16c5c9071b8`。
- 重复扫描保持同一任务 ID，不重复转录。

## 本轮真实 Sony 手动验收（2026-09-12）

设备为 Sony ICD-PX470；USB 接入后 Finder 显示 `IC RECORDER` 和 `REC_SDCARD` 两个卷，配置来源目录为 `/Volumes/REC_SDCARD/PRIVATE/SONY/REC_FILE`。

- 无设备基线：Dashboard 显示“等待设备 / 设备未连接”，后台 worker 为 `running`，历史任务仍可见。
- 插入识别：Dashboard 显示“Sony Corporation · ICD-PX470”，并在稳定窗口后发现 12 个音频文件。
- 批次导入：批次 `511cc2ef61f74d0285586bca42216c92` 在 `17:12:31` 开始，`17:15:41` 完成导入；`files_seen=12`、`new_recordings=11`、`duplicates=1`、`waiting_stable=0`、`import_failed=0`。
- 导入通知：`17:15:42` 发送一次“PlugScribe 已导入录音 / 本批次已安全导入 11 个新录音，可以弹出设备”，Dashboard 同时显示“当前没有导入中的文件，可安全拔出”。
- 手动弹出：用户在 Finder 先后弹出 `IC RECORDER` 和 `REC_SDCARD`；随后 `mount` 不再返回这两个挂载点，Dashboard 切换为“等待设备 / 设备未连接”。
- 断开后继续处理：设备断开时，`260531_1001.mp3` 仍显示“正在转录”，其输入为应用数据目录中的本地副本；没有出现失败或重新导入。
- 完成通知：新录音 `260522_1902.mp3` 于 `17:18:38` 完成（耗时 176.6 秒），`17:18:39` 发送一次完成通知；`260529_1232.mp3` 于 `17:19:25` 完成（耗时 46.1 秒），同刻发送一次完成通知。通知 outbox 中每个事件均为 `attempt_count=1`、无错误。
- 打开结果：对 `260529_1232.mp3` 执行“打开 Markdown”，动作于 `17:25:44` 成功；产物为 `/Users/huanghe/Documents/PlugScribe/2026-09-12_04af780e60a6/transcript.md`，文件可读。
- 转录中退出恢复：重启后的真实任务 `260910_1231.mp3` 在 `17:31:47` 进入转录；终止应用后数据库仍保留 `transcribing/running` 和本地副本。再次启动后任务于 `17:37:11` 完成，产物为 `/Users/huanghe/Documents/PlugScribe/2026-09-12_99c01345861f/transcript.md`。本次使用进程级异常退出验证持久化恢复；优雅退出不把任务记为失败由新增回归测试覆盖。
- 登录时启动：设置页勾选后 Dashboard 显示“已开启登录时启动”，系统创建用户级 `/Users/huanghe/Library/LaunchAgents/com.plugscribe.app.plist`（`RunAtLoad=true`、`KeepAlive=true`、无管理员权限）；取消勾选后 Dashboard 显示“已关闭登录时启动”，该 LaunchAgent 已移除。
- 导入中断恢复（真实录音文件）：使用 `/Users/huanghe/Library/CloudStorage/SynologyDrive-huanghe/Artifacts/20260402 宝爷x黄河_直播间话术稿件生成器功能和商业模式讨论/260402_1111.mp3`，大小 `114279989` 字节。第一次复制 1 MiB 后模拟来源中断，任务进入 `failed/import` 且未发出可弹出通知；第二次扫描返回 `retried`，任务进入 `imported/succeeded`，本地副本哈希与原文件一致，原文件哈希在前后保持不变。该项验证了真实录音文件的安全恢复；真实 Sony 卷在物理复制过程中弹出仍待补做。
- 真实 Sony 复制中断（修复后复测）：将同一录音放入 Sony ICD-PX470，复制 1 MiB 后关闭副本文件句柄，由用户在 Finder 中先后弹出 `IC RECORDER` 和 `REC_SDCARD`；系统 `mount` 随后不再返回两个卷。批次 `e444aa5739134e11b76d709d8cbbb287` 记录 `files_seen=1`、`new_recordings=0`、`duplicates=0`、`waiting_stable=0`、`import_failed=1`、`import_notification_sent_at=None`，没有发送“可以弹出设备”通知；任务 `dd5f8edc168c4d5ea0a583bd742f4cad` 保持 `failed/import`，错误明确为“录音笔在复制中断开”。复测前发现并修复了重试失败被错误标记为 `retried`、进而误发安全弹出通知的缺陷，并由新增自动回归测试覆盖。
- 真实 Sony 重新插入恢复：重新插入两个卷后，对任务执行重试，返回 `retried`，任务进入 `imported/succeeded`；Sony 原文件大小 `114279989` 字节，原文件重试前后 SHA-256 均为 `456ff17c211ce8bff7c045da871a656ccf5921e2b9ba688ca00bb4c9406aa2e9`，本地副本 `/Users/huanghe/Library/Application Support/PlugScribe/inbox/456ff17c211ce8bff7c045da871a656ccf5921e2b9ba688ca00bb4c9406aa2e9.mp3` 大小和哈希一致。
- 优雅退出与重启恢复（真实任务）：应用正常退出时，目标任务处于 `transcribing/running`，数据库保留本地导入副本和可恢复状态；重启后目标任务再次进入 `transcribing/running`，随后于 `20:38:25` 进入 `completed/succeeded`，耗时 `1082.885` 秒，生成 `820` 个时间段、`23123` 个字符的结果 JSON 和 Markdown `/Users/huanghe/Documents/PlugScribe/2026-09-12_456ff17c211c/transcript.md`（`72388` 字节）。
- 完成通知重启幂等（真实任务）：应用自身通知出队逻辑发送目标任务完成事件 `task-completed:dd5f8edc168c4d5ea0a583bd742f4cad:8` 一次，`sent_at=20:41:20`、`attempt_count=1`、无错误；随后再次重启应用复查，任务仍为 `completed/succeeded`，该事件总数仍为 `1`，没有重复通知。

本轮已通过全部手动项：1、2、3、4、5 的“完成通知与打开 Markdown”部分，以及 8；其中 2 的真实 Sony 物理拔出、失败保护和重新插入恢复，及优雅退出后的完成通知幂等均已补齐。当前批次其余本地任务仍在队列中的状态不影响本验收结论。

## 仍待手动完成

无。M2 PRD 中本阶段要求的真实设备、导入失败保护、重试恢复、优雅退出恢复、通知幂等和结果打开均已完成手动或自动验收。

待记录信息：Mac 型号、macOS 版本、模型版本、录音时长、导入耗时、转录耗时和观察到的问题。

## 延后项

菜单栏原生入口、拖放导入、签名/公证/自动更新按 M2_PRD 允许延后到 M2.1；本阶段不加入云端转录、自动删除或移动原始录音。
