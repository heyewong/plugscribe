# PlugScribe 原生 macOS 路线与 Windows 预留

状态：远期架构备选，**内测阶段暂停，不启动 SwiftUI 工程**（2026-09-21）。当前可运行的 Python/React 版是行为基线和数据来源，不是要丢弃的原型垃圾。下一步以 [`MACOS_BETA.md`](./MACOS_BETA.md) 的真实用户验证为先；只有证明原生体验收益大于 Mac/Windows 双端维护成本，再决定是否推进下列阶段。

## 决策

1. **Mac 体验原生化**：新桌面壳以 SwiftUI 为主，必要处使用 AppKit，负责窗口、菜单栏、启动/退出、登录项、设备权限、Keychain 和系统通知。录音库、录音详情、设置应逐步成为原生界面；现有 React 界面可在过渡期继续使用，但不把 WebView 换壳称为最终原生化。
2. **录音库核心不立即翻译成 Swift**：已经验证的导入、哈希去重、原件只读、转录任务、主题标题和 SQLite 迁移先保持 Python 实现。Swift 前端通过一个版本化的本地接口与核心交互；先复现用户体验，再按实测痛点决定重写哪些模块。
3. **保留 Windows 选择权**：Swift 语言有 Windows 工具链，但 SwiftUI 是 Apple 平台 UI，不应假设同一套 SwiftUI 页面可移植。设备发现、密钥存储、登录启动和通知都放在平台适配层；核心数据模型、内容哈希、数据库迁移与任务状态不引用 macOS 路径/API。
4. **不让 Hub 成为依赖**：远期部署在 NAS 上的 PlugScribe Hub 可统一保存录音与转录、建立 AI 索引并提供 MCP 接口；Mac/Windows 等客户端按需连接。个人版的本地导入、查看、转录和导出在离线时仍应可用，详见 [`HUB_VISION.md`](./HUB_VISION.md)。

## 目标架构

```text
macOS：SwiftUI/AppKit 壳 ─┐
                         ├─ 版本化本地 Core 接口 ─ 录音库 / 导入 / 去重 / 队列 / 标题
Windows：独立桌面壳（未来）─┘                         │
                              macOS / Windows 设备、凭据、通知适配器
                         各客户端可选连接 PlugScribe Hub（远期）
```

近期 Core 仍可由 Python 进程提供。若未来确实需要同时面向 Mac/Windows 分发、且 Python 运行时打包成为持续成本，再通过独立技术验证决定迁至 Rust/C++ 等可移植核心，或继续保留 Python。**不要在 Windows 需求未验证前，把全部业务核心重写成只依赖 Apple Framework 的 Swift 代码。**

## 迁移阶段与验收门槛

### S0｜定格自用版本与数据契约

- 锁定自用版构建、校验值和已知限制；持续用 PX470 日常使用。
- 为 `Recording`、`Device`、`Source`、`ImportBatch`、任务阶段、标题与错误建立版本化 JSON 契约；对录音内容使用合成样本做黄金测试，不把真实录音放进仓库。
- 明确 SQLite schema 版本与迁移：新客户端必须读取现有 18 条录音、来源、标题和 Keychain；升级前做数据库备份，任何失败可回退到自用版。
- 退出门槛：源版和安装版对相同测试目录给出一致的导入、去重、状态结果；用户数据从不写入 `.app`。

### S1｜Swift 原生应用壳

- 安装完整 Xcode，建立 `PlugScribe.app` 工程与稳定 bundle ID；App 生命周期、窗口、菜单栏“打开录音库/暂停监听/退出”、重复启动唤醒、崩溃恢复。
- 用受控 helper 管理当前 Core，关闭应用时正常释放设备句柄；避免两个后端同时持有同一数据库或监听端口。
- 登录项使用适合最低支持 macOS 版本的系统 API；当前源码版指向虚拟环境的 LaunchAgent 不迁入正式原生壳。
- 退出门槛：安装、启动、重新打开、正常退出、重启登录和 Finder 正常弹出均在无终端操作下完成。

### S2｜SwiftUI 录音库与设置

- 按现有设计重做“全部录音 / 处理中 / 需处理 / 设备来源筛选”、主题与日期列表、详情、错误重试和独立设置。设备仍只是录音库来源筛选，不额外发明设备管理层级。
- 信息架构与交互由主代理亲自设计与验收；普通接口、模型与测试可交 Luna。
- 将可移除卷权限、状态与安全导入范围表达为可验证事实；不提供设备原件删除。
- 退出门槛：现有主要用户旅程无需打开浏览器；无障碍、深浅色和窗口尺寸经人工核对。

### S3｜核心去 Python 化的决策点（不是预先承诺全量重写）

- 量化 Python helper 的启动时间、内存、包体、升级与签名复杂度，和稳定性故障。
- 先评估跨平台可复用的窄模块：文件发现/稳定性、内容寻址副本、SQLite 迁移、任务状态机。转录引擎与音频解码分别评估 whisper.cpp 和平台/可移植媒体库，不因 UI 语言改变就强制重写模型推理。
- 若 Windows 已进入明确计划，选择跨平台 Core 技术和双平台测试；若仅 Mac 有真实需求，可选择继续 Python helper 或将核心渐进迁至 Swift。每一步对旧库做只读兼容与可回退验证。

## Windows 预留规则

- **共享语义，不共享 Apple UI**：SwiftUI 用于 Mac；Windows UI 将单独评估 WinUI 3 或可复用的 Web 界面。Swift 工具链虽支持 Windows，但这不等于 Apple 的 SwiftUI/AppKit/ServiceManagement 可在 Windows 运行。
- **跨平台标识**：录音身份以内容哈希与库内 ID 为准，不以 `/Volumes/...`、盘符或设备名称为主键。来源记录允许多个设备和不同路径；设备序列号缺失时明确降级。
- **可移植数据**：SQLite 迁移与导出格式有版本号；路径不写死到记录内容；跨机器导入时重新绑定外部文件位置；同一库不允许两个进程同时写入。
- **未来 Hub 边界**：客户端对 Hub 使用版本化协议传录音、转录与来源元数据；Hub 自管存储与索引，不直接共享或远程写入桌面端 SQLite。上传须有明确的完成校验与失败重试，不能以“已排队”冒充“已归档”。
- **平台适配**：macOS 的卷挂载/钥匙串/登录项与 Windows 的卷通知/Credential Manager/启动项分离。USB 设备始终只读，不负责删除录音。
- **共同测试**：用同一组合成 WAV/MP3/M4A、同名不同内容、断连、重复插拔和跨设备去重样本在两平台运行；音频模型与第三方许可分别核查。

## 现在不做

- 不为了“显得原生”立刻丢弃已验收的 Python 流水线或现有录音库。
- 不承诺 SwiftUI 一份 UI 同时覆盖 Windows，也不现在建设 Windows 版或 Hub。
- 不把签名公证问题归咎于 Python；原生 Swift 对外分发同样需要 Developer ID 与公证。
- 不在当前自用版本中引入未经验证的自动数据库迁移、云同步或设备删除。

参考：[Apple SwiftUI 平台范围](https://developer.apple.com/documentation/technologyoverviews/swiftui)、[Apple 后台进程与菜单栏建议](https://developer.apple.com/documentation/appkit/managing-ongoing-background-processes-in-your-mac)、[Swift Windows 工具链](https://www.swift.org/install/windows/)、[Microsoft Windows App SDK](https://learn.microsoft.com/en-us/windows/apps/windows-app-sdk/)、[whisper.cpp SwiftUI 示例](https://github.com/ggml-org/whisper.cpp/blob/master/examples/whisper.swiftui/README.md)。
