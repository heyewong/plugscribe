# PlugScribe for Mac｜自用发行版

状态：本机自用发行，版本 `0.1.0`，Apple Silicon（arm64），最低 macOS 13。此版未使用 Developer ID 签名或 Apple 公证；它是可安装的个人版，不是供陌生用户无障碍下载的公开正式版。

## 安装与启动

本地发行目录：[`../../release/PlugScribe-v0.1.0-macos-arm64/`](../../release/PlugScribe-v0.1.0-macos-arm64/)。使用其中的 `PlugScribe-unsigned-arm64.dmg`，将 `PlugScribe.app` 拖入“应用程序”。首次启动如果被 macOS 提示无法验证开发者，使用 Finder 右键“打开”并按系统提示确认。不要修改系统级 Gatekeeper 设置。

应用自带 Python 运行时，不要求另装 Python；本地转录目前仍需要外部 `ffmpeg`、`ffprobe`、`whisper-cli` 和 Whisper 模型，或者配置可用的远程转录服务。DeepSeek 标题凭据保存在 PlugScribe 自己的 Keychain 项中，不从 pi agent 读取；发行包不包含 API Key。

## 资料库与升级

- 数据库、录音副本、转录结果及配置：`~/Library/Application Support/PlugScribe/`
- 日志：`~/Library/Logs/PlugScribe/`
- 缓存：`~/Library/Caches/PlugScribe/`

升级时先退出旧版，再用新 `.app` 替换“应用程序”中的旧版。**不要删除 Application Support 中的 PlugScribe 目录**：安装包与用户数据分开，替换应用不应清空录音库。源码版配置若尚未迁移，可使用仓库的 [`import_config.py`](../../packaging/macos/import_config.py) 明确指定源文件导入；它不会搬动录音、数据库、模型或 Keychain 凭据。现有本机配置已导入，但仍建议在较大版本升级前备份数据库与录音库。

录音笔上的原件始终由用户自行管理。PlugScribe 不删除或重命名设备文件；只有看到本地录音副本完整校验后，才可把“设备上是否清理”作为自己的决定。Hub 归档是未来另一个独立校验状态，当前版尚无 Hub。

## 自用版限制与后续门槛

- 未签名、未公证，无自动更新；其他 Mac 从网络下载时可能受到 Gatekeeper 限制。对外分发前需补齐 Developer ID、签名、公证和升级测试。
- 只有 arm64 构建；Intel Mac 与 Windows 没有发行包。
- 当前是浏览器式 React/shadcn UI 与本地服务的安装包，不等于 Swift 原生客户端；原生菜单栏、登录项、应用生命周期及 UI 会按 [`Swift 计划`](./SWIFT_MACOS_PLAN.md)演进。
- 仍需在多台真实录音设备上持续验证断连、重复插拔、长时间运行和跨设备去重；当前 PX470 的一次实机验证不代表所有型号均已覆盖。

本地发布脚本为 [`release_self_use.py`](../../packaging/macos/release_self_use.py)。发行目录内的 `SHA256SUMS.txt` 和 `RELEASE_MANIFEST.json` 用于核对具体构建；执行 `shasum -a 256 -c SHA256SUMS.txt` 时需先进入该发行目录。本次不推送 Forgejo、不创建 Git 标签或公开下载页；未来仍可在签名公证准备好后复用 Forgejo/Woodpecker 做发布流水线。

## 本次构建核验

`PlugScribe-unsigned-arm64.dmg` 的 SHA-256：`fa919b5b71a21a45460f248911fbbe2a4563f30ecb2a8e882adb56e575173b06`。`shasum -a 256 -c`、`hdiutil verify`、内置 Python 的 SQLite/SSL/LZMA 导入均通过；项目测试共 71 项（70 项通过、1 项跳过）。发行包内未发现用户配置、录音库或 API Key。已在确认无当前转录任务后正常退出旧实例，并启动本发行目录的 `.app`：服务正常监听、模型可用、现有录音库 18 条可读取。尚未完成“从 DMG 拖入应用程序后首次打开”的 Finder 全流程实测；这仍是自用安装验收的最后一步。
