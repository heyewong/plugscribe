# PlugScribe beta.9

发布状态（2026-10-14）：beta.9 已发布到 `release.0ma.ai` 与 `0ma.ai` 下载页，三端齐全（macOS Apple 芯片 / macOS Intel / Windows x64），`latest.json` 带 Ed25519 签名与公告 `release-0.1.0-beta.9`。本版是 beta.8 两个真机验收发现（见 [`BETA8.md`](./BETA8.md)）的修复版。

## 本版内容

- 应用内「退出 PlugScribe」结束整个应用：后端在显式退出被接受时写 `user-exit.json`，macOS 壳与 Windows 壳据此退出；无标记的后端退出仍按崩溃自愈（最多 5 次、逐步退避）。此前 macOS 壳会自动重启后端、Windows 壳会留在托盘。
- 覆盖安装清理上一版移除的前端资源：安装器新增 `[InstallDelete]`，升级不再在安装目录累积旧 chunk。
- 退出语义的判据与标记约定见 [`UPDATE_MANIFEST.md`](./UPDATE_MANIFEST.md) 的「原生壳的退出语义」。

## 验收

- 自动化：253 项测试通过（含新增的用户退出标记用例）。
- Windows 真机（gen8 Windows 10 LTSC）：内退出后 1 秒内 0 进程 0 监听、无残留标记；托盘菜单退出同样 0 进程 0 监听；强杀后端后壳 2 秒内自愈；覆盖安装后静态资源由 4 个写入批次收敛为 1 个批次，`config.json` SHA-256、sqlite 字节数与录音库不变。
- macOS 真机：应用内退出 1 秒内整应用退出（修复前同一操作会重启后端）。
- 发布链：tag `v0.1.0-beta.9`（commit `3775a2c`）→ Woodpecker 流水线 #84（audit passed）→ Forgejo Release 资产 → 0ma-release 清单签名 → candidate/promote。

## 安装包

| 平台 | 文件 | 大小 | SHA-256 |
| --- | --- | ---: | --- |
| darwin-arm64 | PlugScribe-unsigned-arm64.dmg | 51,309,742 | `2515d7b5e0923cad071390f260e18d62afcb34bb7e1554b99467f31de4e36901` |
| darwin-x86_64 | PlugScribe-unsigned-x86_64.dmg | 115,875,179 | `7943723e569678efdcbd0cc0570c7a5ba3033fe353fd2e4aa890f0da317c4655` |
| windows-x64 | PlugScribe-v0.1.0-beta.9-windows-x64.exe | 334,172,015 | `6b779c5e5dcb277a585b8f605dc2a5a12fdfdc40505d0046982fbcbfa06ecc17` |

安装包仍未做代码签名，下载页已声明系统可能出现安全提示。

## 仍未覆盖

- 实体双卷录音笔的插入识别、弹出与重插（门槛 5 与 7 的设备部分）。
- 全新机器首次安装，含未安装 WebView2 Runtime 的离线路径。
- macOS Intel 真机（当前只有 CI 构建与 Rosetta 验证）。
- STT Hub 真实服务端到端（沿用 beta.3 的「发布后专项」安排）。

## 升级路径说明

beta.7 与 beta.8 的安装包在 tag `bbef4f3` 上构建，不含其后的 `95a4cbb`（把退出钩子接到壳实际走的 `run_app()`）。因此在 **macOS** 上，从已安装的 beta.7/beta.8 点应用内「下载并安装」会跳过原地替换、回退为打开 DMG，用户需要手动拖入 `/Applications`；Windows 不受影响。beta.9 起原地替换恢复（真机复核：已发布的 beta.8 触发更新 → 打开 DMG；替换为已发布的 beta.9 后，应用内退出 1 秒内结束整个应用）。
