# PlugScribe beta.12

发布状态（2026-12-05）：beta.12 已发布到 `release.0ma.ai` 与 `0ma.ai` 下载页，三端齐全
（macOS Apple 芯片 / macOS Intel / Windows x64），`latest.json` 带 Ed25519 签名与公告
`release-0.1.0-beta.12`。这是首个带 stable/beta 双通道更新器的公开测试版，也是 stable
正式版发布前的桥接版。

## 本版内容

- **更新器支持双通道**：stable 客户端只读 stable；beta 客户端依次读 stable、beta，
  候选版本按 SemVer 取最高。更高版本的 stable 发布后，beta 客户端自动转正，不需要
  卸载重装。
- **统一打开系统安装包**：下载完成并通过 `size` / `sha256` 校验后打开系统安装向导；
  macOS 不再原地替换应用、不自动重启，避免被 Gatekeeper 拦截后回滚。
- **关于页显示与切换通道**：显示当前通道；切换到测试版需要二次确认。稳定版客户端
  不会收到测试版更新。
- 延续 beta.11 的公告去重：已是最新版时不再重复展示同版本 `info` 公告。

## 验收

- tag `v0.1.0-beta.12`（commit `4d0638d`）已推送 GitHub 与 Forgejo；Woodpecker
  tag 流水线 #123 的 macOS 与 Windows 构建、Forgejo Release 发布均成功，三份资产齐全。
- GitHub Release `v0.1.0-beta.12` 已按同字节镜像三份安装包与 `SHA256SUMS.txt`。
- 本地 301 项 Python 测试、前端 lint 与 build 通过。
- 0ma-release candidate #82（preview deployment `ab271c70-581e-422f-acc3-a9bbf1d765c7`）
  与 promote #83 成功；生产部署 `f08be428-50a5-4a45-b112-87f2ac43fc95`，reviewed
  manifest SHA-256 `d7fc372dc69669d44ff2a20e0c1472d1ecb163550a344c98303f5eb3a389a69f`。
- preview 与生产均完整下载三份安装包并逐字节核对 SHA-256，包括 334 MB 的分片
  Windows 包。
- 生产 `/plugscribe/beta/latest.json` 返回 200 且与仓库字节一致，验签 `verified`；
  `/plugscribe/stable/latest.json` 返回 404 `manifest_or_asset_not_found`；WxArk/Wark
  canonical 清单字节不变。
- 用 beta.11 客户端路径模拟检查更新：`state=available`、`latest=0.1.0-beta.12`、
  `feed=beta`、`signature=verified`。
- Windows 10 LTSC 测试机：从 beta.11 静默覆盖安装 beta.12 成功，卸载项版本
  `0.1.0-beta.12`，桌面快捷方式存在，`config.json` 与 `stt-hub.token` 保留。
- macOS Apple 芯片 DMG 只读挂载：`CFBundleShortVersionString=0.1.0`、
  `CFBundleVersion=0.1.0.12`。
- `0ma.ai` 下载页 commit `d416355`，生产部署 `b5d90e5d-eb3e-49ca-b3f9-fe6eb38f964c`。

## 安装包

| 平台 | 文件 | 大小 | SHA-256 |
| --- | --- | ---: | --- |
| darwin-arm64 | PlugScribe-0.1.0-beta.12-macos-arm64.dmg | 47,916,190 | `b8537503ce97b8b0ff1b0127b4305e820bd01de31b61deeb488000c38d65a373` |
| darwin-x86_64 | PlugScribe-0.1.0-beta.12-macos-intel.dmg | 115,836,936 | `7e3e184370a9ccbab93c89f58d4bf5cfceec0470159f577599c9e0f1ffe253a8` |
| windows-x64 | PlugScribe-v0.1.0-beta.12-windows-x64.exe | 334,183,288 | `feb4c18a3ef60eccc48b3cc4e8619adca3013c8ff316ac7ea5ca4b4efaf6c391` |

安装包仍未做代码签名，下载页已声明系统可能出现安全提示。

## 仍未覆盖

- 实体双卷录音笔的插入识别、弹出与重插。
- 全新机器首次安装，含未安装 WebView2 Runtime 的离线路径。
- macOS Intel 真机（当前只有 CI 构建与包内容检查）。
- macOS 上从 beta.11 通过应用内按钮完成的真机更新流程；本轮验证了更新检查结果与包内容，
  Windows 完成了真机覆盖安装。

## 升级说明

beta.11 及更早的客户端会从 beta feed 发现 beta.12。stable 正式版尚未发布；发布后
beta.12 会自动转正到正式版，并保留已安装版本，不会降级。
