# PlugScribe 当前产品与发行文档

当前正式版：`0.1.1`（macOS Apple 芯片 / Intel 与 Windows x64），stable 通道已上线。
`0.1.1` 修复了测试版客户端预下载正式版后启动安装程序未记录通道转正的问题，不新增功能。
Windows 只提供 MiniMax 与 STT Hub，不做本地 Whisper/CUDA；macOS 既有能力继续维护。
SwiftUI 仍暂停，NAS Hub 保留为远期方向。

1. [`WINDOWS_BETA3.md`](./WINDOWS_BETA3.md)：Windows beta.3 的远程转录边界、实现范围与 Windows 真机门槛。
2. [`MACOS_BETA.md`](./MACOS_BETA.md)：macOS 内测范围、发行前门槛与真实用户验收路线。
3. [`SELF_USE_RELEASE.md`](./SELF_USE_RELEASE.md)：上一阶段本机发行包、安装/升级、依赖与已知限制。
4. [`SWIFT_MACOS_PLAN.md`](./SWIFT_MACOS_PLAN.md)：暂缓的 Swift 原生化计划及 Windows 成本边界。
5. [`HUB_VISION.md`](./HUB_VISION.md)：NAS 统一录音库、AI 索引与 MCP 的远期构想。
6. [`UPDATE_MANIFEST.md`](./UPDATE_MANIFEST.md)：应用内更新入口的清单格式、发布产出、客户端行为与原生壳退出语义。
7. [`V0.1.1.md`](./V0.1.1.md)：当前正式版的发布范围、产物、双端验收与已知限制。
8. [`V0.1.0.md`](./V0.1.0.md)：首个稳定版的发布记录，已被 `0.1.1` 取代。
9. [`BETA13.md`](./BETA13.md)：stable 候选版（beta.13）的内容、验收与安装包。
10. [`BETA12.md`](./BETA12.md)：上一发布版（beta.12），首个双通道更新器版本；更早的 Windows 真机验收见 [`BETA8.md`](./BETA8.md)。
11. [`0.1.2-BETA.md`](./0.1.2-BETA.md)：0.1.2 止血候选，自动转录触发保护与可移动盘授权；stable 晋升待真机插盘验收。

各版本候选记录保留当时的范围与验收：[`BETA4.md`](./BETA4.md)、[`BETA5.md`](./BETA5.md)、[`BETA6.md`](./BETA6.md)、[`BETA8.md`](./BETA8.md)、[`BETA9.md`](./BETA9.md)、[`BETA10.md`](./BETA10.md)、[`BETA11.md`](./BETA11.md)、[`BETA12.md`](./BETA12.md)。

历史文档保留原文：[`M4–M5 归档`](../archive/2026-09-21-m4-m5-self-use/README.md)记录录音库重构和打包研发；[`M1–M3 归档`](../archive/2026-09-21-before-library-redesign/README.md)记录早期原型与验收。历史文档中的进度与命名不再作为当前版本承诺。
