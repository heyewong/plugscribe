# M5：macOS 可安装版本与发行

状态：未签名 arm64 内部测试包已构建并在本机启动验证（2026-09-21）。用户确认暂时没有 Apple Developer Program 与 Developer ID；这不等同于面向普通用户的正式发行。

## 目标与范围

先交付可在本机独立安装和启动的 PlugScribe for Mac 内部测试版，以未签名 `.app` + `.dmg` 为目标；原生退出入口仍须后续补齐。没有 Developer ID 签名/公证时，其他 Mac 从网络下载后可能被 Gatekeeper 拦截，不能作为无门槛正式发行。未来正式版再加签名、公证与升级验收。不把 PlugScribe Center、跨设备同步或自动更新放进首个安装包的必备范围。录音和配置留在用户数据目录，更新应用不应覆盖录音库。

## 发行决策

- 继续使用现有 Forgejo 仓库作为源码与 Release 的发布处，Woodpecker 负责测试和构建。当前仓库尚无 Woodpecker 流水线文件，不能视为已接入 CI。
- 当前 Git 远端使用局域网地址；它适合内部测试版，但如果未来面向外部用户，需另定可公开访问的下载入口或镜像，不能假设外部用户能访问现有 Forgejo。
- 先在不含签名凭据的构建任务中运行 Python 测试、前端 lint/build 和打包检查；仅受保护的版本标签触发 macOS 签名、公证与发布。签名私钥和公证凭据不得进入仓库、普通 PR 流水线、日志或安装包。
- macOS 构建与签名需要受控的 Mac runner。Woodpecker 的 macOS Local backend 直接在宿主机执行任务，因此仅适用于可信仓库和受限发行流水线；不能把签名 runner 暴露给不受信任的 PR。
- 初版优先 `.dmg`：一个可拖入“应用程序”的 `.app` 足够时，不引入需要安装脚本的 `.pkg`。如果最终确定必须安装多个独立组件到固定位置，再重新评估 `.pkg`。
- 内测包明确标记为未签名，验证启动与数据安全；对外正式分发前仍需 Developer ID 签名、Hardened Runtime、公证、票据附加与干净 Mac 上的 Gatekeeper 验证。

## 当前缺口与发布门槛

1. **应用形态**：当前入口是 `python -m plugscribe app --config ...` 加本地浏览器；需要可独立启动的 `.app`、菜单栏/打开窗口入口、单实例和清晰的退出行为。不能要求用户先安装 Python、运行终端或打开源码目录。
2. **后台启动**：现有 `startup.py` 把当前 `sys.executable` 与源码工作目录写入 `~/Library/LaunchAgents`。安装版必须改为应用包内的稳定入口与 macOS 登录项管理，并验证升级、关闭登录启动、卸载时没有孤儿进程。
3. **依赖与模型**：当前本机转录依赖外部 `whisper-cli`、`ffmpeg`/`ffprobe` 和用户路径下的模型文件。确定随包提供哪些二进制、如何签名、许可是否允许再分发；模型采用随包提供还是首次启动单独下载/选择，必须明确大小、校验、离线行为和失败恢复。
4. **数据与凭据**：配置、SQLite、录音副本和输出必须始终在应用包外；升级后原文件名、主题、来源和 Keychain 凭据保持不变。绝不把开发机的 DeepSeek Key、录音、配置或绝对路径打进安装包。首启与源码版迁移需要专项测试。
5. **权限与安全**：验证可移动磁盘访问授权、本机服务只监听 loopback、端口占用处理、应用签名后的路径选择与 Finder 正常弹出。更新不能在设备上删除、移动或改名录音。
6. **质量门槛**：干净 macOS 用户账户安装/卸载/重装/升级、真实 PX470 插拔与重复导入、断连恢复、Keychain 保存、无外部依赖环境预检。跨设备实机和设备原件自行删除后的留存仍需后续补测；发布说明不得把未测事项写成已验收。
7. **项目元数据**：固定 bundle ID、版本号与构建号策略、图标、隐私说明、许可证文件和发布说明。`pyproject.toml` 声称 MIT，但仓库尚无独立 LICENSE 文件，发布前需补齐。

## 安装版存储布局

以下路径以非沙盒、当前用户安装为前提；实际实现使用系统提供的用户目录，不把某台开发机的绝对路径写入安装包。

| 内容 | 建议位置 | 原则 |
| --- | --- | --- |
| 应用本体与随包可执行资源 | `/Applications/PlugScribe.app`（也可用户自行放入 `~/Applications`） | 包内只读；升级可整体替换 |
| `config.json`、SQLite、已导入录音副本、不可再生转录结果 | `~/Library/Application Support/PlugScribe/` | 录音库的真实资产；卸载或升级都不能隐式清除 |
| 首次下载的本地模型 | `~/Library/Application Support/PlugScribe/Models/` | 离线使用所需时保留；可再下载模型应避免无谓备份 |
| 可重建的临时缓存 | `~/Library/Caches/PlugScribe/` | 可清理，绝不把唯一录音副本放这里 |
| 诊断日志 | `~/Library/Logs/PlugScribe/` | 不含 API Key 和转录全文；应有限额与保留期 |
| 用户要直接使用的 Markdown/TXT/SRT | 用户主动选择的导出目录 | 现有 `~/Documents/PlugScribe` 配置继续有效；新安装不把程序内部文件静默塞进 Documents |
| DeepSeek API Key | PlugScribe 专属 macOS Keychain 项 | 不进配置、日志、DMG 或 CI |

当前 `app_data_dir` 已把 SQLite、录音副本和结果放在 `~/Library/Application Support/PlugScribe`，所以安装版应沿用该目录，避免为了追求新的 bundle-ID 目录而盲目搬动用户资料。源码版 `config.json` 的迁移应为明确、一次性且可回退的步骤；若发现目标已有数据，先停下提示，不能覆盖。

## 建议流水线

`提交/PR → 测试与前端构建 → 无签名 .app 工程验收 → 受保护版本标签 → Mac runner 构建 → Developer ID 签名 → Apple 公证/附票 → 干净 Mac 验证 → Forgejo Release 附件（DMG + 校验值 + 发布说明）`。

具体 Woodpecker 语法、runner 权限和 Forgejo 发布 API 以部署版本为准；先核实既有 Woodpecker 实例与 Mac runner 是否可用，不假设项目已配置。

## 命名与 Center

暂不改产品名。面向用户的桌面应用称 **PlugScribe for Mac**，未来服务可称 **PlugScribe Center**；两者共享录音库领域模型，但 Center 不应成为本地录音导入和查看的运行时前提。公开发布前做商标、域名与应用名称冲突检索。即便以后调整展示名称，也尽量保持 bundle ID、数据目录与 Keychain 服务标识稳定，并提供显式迁移，避免用户丢失录音和凭据。

## 尚需用户确认的发行条件

- 正式发行前是否申请 Apple Developer Program 团队及 Developer ID 证书；内部测试阶段已明确暂不申请。
- 正式版的目标 macOS 最低版本与硬件架构（当前内部包仅 Apple Silicon，最低版本暂设 macOS 13）。
- 本地 Whisper 模型首发采用随包提供、首次下载，还是由用户选择已有模型；这会显著影响安装包大小和开箱体验。

## 本轮实际交付与限制

- 构建命令：`python3 packaging/macos/build_app.py`。产物位于 `build/macos/PlugScribe.app` 和 `build/macos/PlugScribe-unsigned-arm64.dmg`；源码、构建产物均未上传 Forgejo。
- DMG 的 SHA-256：`2dc40ddfa3479b106490a21c17f274e733738ade516f7d55d4ee512f40f39c0b`。`hdiutil verify` 通过；内置 Python 在清空环境变量后可加载 SSL、SQLite、LZMA，并在独立端口启动 PlugScribe 服务。
- 已通过 `packaging/macos/import_config.py` 将这台机器的源码版配置显式导入 `~/Library/Application Support/PlugScribe/config.json`（未覆盖现有目标、未移动录音或密钥），配置权限为 `0600`；原 `config.json` 保留。随后正常停止源码版服务，从 `.app` 原生入口启动，验证 PX470 历史设备、18 条录音、本机转录设置和 PlugScribe Keychain 凭据状态仍在。后台目前运行的是安装版进程。
- 包中没有当前用户的配置、录音、密钥文件或开发机用户路径。Python 运行时自包含，但 `ffmpeg`、`ffprobe`、`whisper-cli` 和本地模型尚未随包提供；当前机器有这些依赖，换一台干净 Mac 时只能进入设置/预检，不能承诺开箱转录。现用大模型约 1.5 GB，是否随包提供需要另定。
- 该包未签名、未公证、仅 arm64，不能承诺下载后通过 Gatekeeper；尚未在另一台干净 Mac 验证，也未完成菜单栏原生退出、正式登录项、自动更新和卸载体验。初版安装包是内部技术预览，不是对普通用户的正式发布。
- 当前仓库无 Woodpecker 流水线文件；本轮没有创建 Forgejo Release。69 项 Python 测试运行通过（1 项跳过），前端 lint/build 与 `git diff --check` 通过。

参考：Apple Developer 的 [Developer ID](https://developer.apple.com/developer-id/)、[打包格式](https://developer.apple.com/documentation/xcode/packaging-mac-software-for-distribution)、[公证](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)、[SMAppService](https://developer.apple.com/documentation/servicemanagement/smappservice)；Woodpecker 的 [工作流标签](https://woodpecker-ci.org/docs/usage/workflow-syntax)、[Secrets](https://woodpecker-ci.org/docs/usage/secrets) 与 [macOS Local backend](https://woodpecker-ci.org/docs/next/administration/installation/supported-platforms)。
