# PlugScribe for Windows｜beta.3 产品边界与验收

状态：候选包已构建，Windows 10 LTSC 真机验收进行中。目标标签暂定 `v0.1.0-beta.3`；完成真机验收前不打标签、不上传发布站。

## 这版要验证什么

beta.3 的目标不是把 macOS 版原样搬到 Windows，也不是验证 Windows 本地 AI 算力。它只验证一条最短但完整的使用闭环：

```text
安装 PlugScribe
  → 填写 MiniMax Key，或连接私有 STT Hub
  → 插入 USB 录音设备
  → 自动发现、完整复制和去重
  → 远程转录
  → 拔出设备后仍可在录音库查看、播放和重试
```

测试机为 Windows 10 LTSC x64。首轮真机只需证明这条闭环可靠，不借 CUDA 机器可用与否扩大范围。

## 明确不做

- 不做 Windows 本地 Whisper。
- 不实现、探测或提示 CUDA。
- 不下载或打包 Whisper 模型、whisper.cpp、faster-whisper、PyTorch、CUDA Runtime 或显卡驱动。
- 不在 Windows 设置、首启、诊断和错误文案中显示“本机 Whisper”入口。
- 不因为 Windows 的范围收缩而删除 macOS 已有的本地 Whisper 能力。
- 自动化开发测试不使用真实 API Key 和真实录音；只有经用户授权的 Windows 真机验收才接触测试环境，凭据不得进入源码、日志或安装包。

FFmpeg 与 ffprobe 仍是 Windows 安装包的必要音频工具，用于识别时长、解码和长录音切片。它们不是本地 AI 转录能力，随包时必须附第三方许可并通过可重定位检查。

## 用户看到的产品

### 转录服务

Windows 只显示：

1. **MiniMax**：面向普通测试用户的默认选择。用户直接输入自己的 API Key，验证后保存到 Windows 的系统凭据存储。
2. **STT Hub**：面向已有私有服务的用户。填写私网或 Tailscale 服务地址和访问令牌；令牌同样保存到系统凭据存储，不要求用户准备“密钥文件”。

两者是单选服务，不是同时运行的两级设置。界面不暴露内部共用适配器、endpoint profile、状态机或兼容字段。

### 桌面应用心智

- 双击应用打开 PlugScribe 自己的窗口，不占用浏览器。
- 关闭窗口后继续在系统托盘运行，以便等待设备和完成转录。
- 托盘图标提供“打开录音库”和“退出 PlugScribe”；显式退出才真正结束服务。
- 正在导入或转录时退出，沿用 macOS 心智：停止并退出、继续后台运行、取消。
- 重复启动只唤起已有窗口，不启动第二个 worker，也不重复处理录音。

### 文件与数据

- 应用、日志、缓存和本地录音库使用 Windows 用户目录，不写入安装目录。
- 默认应用数据：`%LOCALAPPDATA%\PlugScribe`。
- 默认录音库：`%USERPROFILE%\Documents\PlugScribe`；用户可在设置中更改。
- API Key/Token 不进入 `config.json`、日志、诊断、安装包或录音库。
- 升级或覆盖安装不删除已有录音库；卸载应用也不默认删除用户数据。

## 实现边界

### 保留并复用

- Python 的导入、哈希去重、任务队列、数据库、远程转录与导出逻辑。
- React 录音库与设置页的信息架构。
- MiniMax/STT Hub 的长录音切片、说话人结果和重新转录流程。

### Windows 平台适配

- 枚举 Windows 可移动卷并识别 WAV、MP3、M4A；支持同一录音笔暴露多个卷。
- 尽可能从设备元数据读取型号；读取不到时使用卷名，不把 `REC_FILE` 目录名误当设备名。
- 使用 Windows 系统凭据能力保存 MiniMax Key 与 STT Hub Token。
- 提供 Windows 原生窗口、系统托盘、目录选择和“在文件资源管理器中显示”；系统通知不作为 beta.3 发布门槛。
- 采用 x64 one-directory 应用包和标准安装器；不以需要源码、Python 或命令行的形式交付。
- Windows 10 LTSC 若缺少界面运行时，安装器应检测并给出单一步骤处理，不能安装成功后静默打不开。

## beta.3 发布门槛

### 自动化门槛

- macOS 现有测试无回归。
- Windows 平台单元测试覆盖路径、卷发现、设备命名、凭据存储接口、单实例和远程 provider 限制。
- Windows 构建审计证明安装包不包含 Whisper/CUDA 相关模型、二进制或 Python 包。
- 安装包包含可运行的 FFmpeg/ffprobe 和第三方许可；离线扫描不依赖开发机路径。
- 配置和日志审计不出现真实 Key/Token。

### Windows 真机门槛

1. 在 Windows 10 LTSC x64 上安装和首次启动，不预装 Python、Node.js、FFmpeg 或开发工具。
2. 应用在自己的窗口打开；关闭窗口后托盘可重新打开；退出后进程和本地端口消失。
3. 设置页只出现 MiniMax 与 STT Hub；全应用搜索不到面向用户的本地 Whisper/CUDA 入口。
4. MiniMax Key 可输入、验证、保存、重启后继续使用且不回显明文。STT Hub 的真实服务验证移至 beta.3 发布后专项验收，不阻塞本版发行。
5. 插入测试录音笔后能按设备/卷识别两个卷，找到新录音并完成复制校验。
6. 使用 MiniMax 完成一条短录音，结果可查看。STT Hub 的短录音、长录音和说话人专项验证不阻塞 beta.3 发布。
7. 正常弹出设备后录音库仍完整；再次插入不重复复制或转录同一内容。
8. 覆盖安装下一构建后录音、转录、标题、设备来源和凭据仍在。

## 发布决策

只有自动化门槛和 Windows 真机门槛全部通过，才创建 `v0.1.0-beta.3`。首个 Windows 包仍是无代码签名的测试版时，下载页必须明确系统可能出现安全提示；不得把“可手动安装”写成“已签名”或“正式支持”。公开 Release 和网站只发布安装包，不发布源码压缩包。

## beta.3 之后的持续构建

本次在 Windows 真机上的手工构建用于建立 Windows 打包基线。完成 beta.3 真机验收后，后续 Windows 安装包统一交给 Woodpecker CI/CD：

- 使用 Windows CI runner 执行测试、前端构建、PyInstaller、原生壳发布、Inno Setup 打包和离线审计。
- 普通提交只生成内部构建产物；版本标签还会把安装包、SHA-256 与审计结果上传到对应的 Forgejo Release。
- 公开下载站（0ma-release / 0ma.ai）仍按发布决定人工更新，不随 CI 自动上线。
- Release 与网站只发布 Windows 安装包，不生成或上传源码压缩包。
- FFmpeg 与 WebView2 构件从受控构建资源或缓存取得，构建前校验固定 SHA-256；不依赖临时公网下载。WebView2 自 0.1.2 起采用 Evergreen Bootstrapper（见文末「2026-12-20 WebView2 分发决策」）：目标环境需具备互联网连接，未预装 Runtime 时安装器在线拉取补齐。
- CI 不保存或调用真实 MiniMax Key、STT Hub Token 和用户录音；服务测试使用 mock 或专用测试凭据。
- 将来取得代码签名证书后，在上传发布站之前增加签名与签名校验步骤，不改变前面的构建和审计链路。

## 2026-09-28 Windows 验收记录

已完成：

- 在 Windows 10 LTSC 测试机上原生构建、审计并覆盖安装候选包。
- 通过 Windows App 进入真实 RDP 桌面，确认 PlugScribe 在自己的原生窗口中打开，WebView2 页面正常显示。
- 点击窗口关闭后窗口隐藏，托盘图标、原生壳和后台服务继续存在；后台只监听 `127.0.0.1`。
- 连续启动两次仍只有一个壳进程和一个后台进程，单实例唤起机制生效。
- Windows 运行时报告 `windows_remote_only=true`，只暴露 MiniMax 与 STT Hub，且 `supports_local_transcription=false`；安装目录未发现 Whisper/CUDA payload。
- 自动化回归为 `125 passed, 2 skipped`；前端 lint 与生产构建通过。两项跳过来自测试沙箱禁止监听端口，不是产品失败。
- 覆盖安装未触碰 `%LOCALAPPDATA%\PlugScribe` 与 Documents 中的用户数据位置。

候选安装包：`PlugScribe-v0.1.0-beta.3-windows-x64.exe`，334,102,657 bytes，SHA-256 `0590408900e62398fc3423761b9aeb0ea9e53433d02a701aac5b847670f9e4d0`。

仍需人工完成：

- 在交互桌面确认托盘重新打开及菜单“退出 PlugScribe”后壳、后台和监听端口全部消失。窗口显示及关闭到托盘已经通过。
- 使用真实 MiniMax Key 完成一条录音。STT Hub 的真实短录音、长录音和说话人验证移至 beta.3 发布后专项验收。
- 插入双卷录音设备，验证复制、校验、去重、弹出后播放与再次插入。
- 在真正未安装 WebView2 Runtime 的干净 Windows 10 LTSC 环境执行一次完整离线安装。当前机器已单独安装并验证微软官方离线 Runtime，因此只能证明候选包的检测与已安装路径。

## 平台依据

- [Microsoft：分发 WebView2 Runtime](https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution)：Windows 10 设备仍可能没有 WebView2，安装器应检测，并按联网/离线场景部署 Evergreen Runtime。
- [Microsoft：Windows Known Folders](https://learn.microsoft.com/windows/win32/shell/known-folders)：机器相关数据使用 Local AppData，用户拥有的普通文件使用 Documents。
- [Microsoft：CredReadW](https://learn.microsoft.com/windows/win32/api/wincred/nf-wincred-credreadw)：凭据从当前 Windows 登录会话的用户凭据集中读取。

## 2026-12-20 WebView2 分发决策（0.1.2）

0.1.2 起，Windows 安装包的 WebView2 构件改为官方 **Evergreen Bootstrapper**（约 2 MB，官方下载链接 `https://go.microsoft.com/fwlink/p/?LinkId=2124703`），不再随包携带完整离线 Runtime。

- 背景：旧离线安装器的官方 fwlink（linkid=2124269）已失效；0.1.1 所带离线构件（约 210 MB）使安装包达 334 MB。河公子决定 0.1.2 采用引导程序，安装包约 123 MB。
- 部署前提调整：目标环境需具备互联网连接——若系统未预装 WebView2 Runtime，安装器检测到缺失后将在线拉取补齐；不再承诺纯离线环境开箱即用。上文「仍需人工完成」中的干净环境完整离线安装项对本版不再适用。
- 供应链校验不变：`packaging/windows/dependency_manifest.json` 固定引导程序 SHA-256（`AA0D34BC63AE42C4F6164C2EE6ECFDF573004A2D073234EF23394A8D8ADA2577`），构建缓存由受控资源供给，CI 构建前逐项校验；不依赖临时公网下载。
- 已安装 WebView2 的机器不受影响：安装器检测已存在 Runtime 时跳过引导程序。
