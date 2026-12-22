# PlugScribe 当前产品与发行文档

当前正式版：`0.1.2`（macOS Apple 芯片 / Intel 与 Windows x64），stable 通道已上线。
`0.1.2` 修复了 Windows 插入无关移动硬盘 / U 盘被自动导入转录的问题，并加入可移动
设备授权、自动转录开关、设备身份变化保护与转录服务显示；Windows 安装包改用
Evergreen 引导程序，目标环境需具备互联网连接。
Windows 只提供 MiniMax 与 STT Hub，不做本地 Whisper/CUDA；macOS 既有能力继续维护。
SwiftUI 仍暂停，NAS Hub 保留为远期方向。

1. [`WINDOWS_BETA3.md`](./WINDOWS_BETA3.md)：Windows beta.3 的远程转录边界、实现范围与 Windows 真机门槛。
2. [`MACOS_BETA.md`](./MACOS_BETA.md)：macOS 内测范围、发行前门槛与真实用户验收路线。
3. [`SELF_USE_RELEASE.md`](./SELF_USE_RELEASE.md)：上一阶段本机发行包、安装/升级、依赖与已知限制。
4. [`SWIFT_MACOS_PLAN.md`](./SWIFT_MACOS_PLAN.md)：暂缓的 Swift 原生化计划及 Windows 成本边界。
5. [`HUB_VISION.md`](./HUB_VISION.md)：NAS 统一录音库、AI 索引与 MCP 的远期构想。
6. [`UPDATE_MANIFEST.md`](./UPDATE_MANIFEST.md)：应用内更新入口的清单格式、发布产出、客户端行为与原生壳退出语义。
7. [`V0.1.2.md`](./V0.1.2.md)：当前正式版的发布范围、产物、双端验收与已知限制。
8. [`V0.1.1.md`](./V0.1.1.md)：上一正式版（`0.1.1`）的发布记录，已被 `0.1.2` 取代；[`V0.1.0.md`](./V0.1.0.md) 为首个稳定版记录。
9. [`BETA13.md`](./BETA13.md)：stable 候选版（beta.13）的内容、验收与安装包。
10. [`BETA12.md`](./BETA12.md)：上一发布版（beta.12），首个双通道更新器版本；更早的 Windows 真机验收见 [`BETA8.md`](./BETA8.md)。
11. [`0.1.2-BETA.md`](./0.1.2-BETA.md)：0.1.2 止血候选，自动转录触发保护与可移动盘授权；已晋升为 stable `0.1.2`，发布记录见 [`V0.1.2.md`](./V0.1.2.md)。
12. [`RECORDING_PERMALINK_ARCHITECTURE.md`](./RECORDING_PERMALINK_ARCHITECTURE.md)：录音永久链接与引用架构（已实施第 1–4 步）。
13. [`RECORDING_REFERENCE.md`](./RECORDING_REFERENCE.md)：录音引用规范（`ps:` 引用、`http://plugscribe.internal` 定位符、`?t=` 时间锚点、读接口、事件钩子与 MCP Server 接入指南）。
14. [`RECORDING_PERMALINK_SETUP.md`](./RECORDING_PERMALINK_SETUP.md)：本地与跨端访问配置（Redirector / Header Editor / Surge / Quantumult X / Clash）。

各版本候选记录保留当时的范围与验收：[`BETA4.md`](./BETA4.md)、[`BETA5.md`](./BETA5.md)、[`BETA6.md`](./BETA6.md)、[`BETA8.md`](./BETA8.md)、[`BETA9.md`](./BETA9.md)、[`BETA10.md`](./BETA10.md)、[`BETA11.md`](./BETA11.md)、[`BETA12.md`](./BETA12.md)。

历史文档保留原文：[`M4–M5 归档`](../archive/2026-09-21-m4-m5-self-use/README.md)记录录音库重构和打包研发；[`M1–M3 归档`](../archive/2026-09-21-before-library-redesign/README.md)记录早期原型与验收。历史文档中的进度与命名不再作为当前版本承诺。
