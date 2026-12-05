# 更新记录

本项目遵循 [SemVer 2.0](docs/VERSIONING.md)。安装包版本以 Git tag 为准；`pyproject.toml` 中的版本只是开发基线。

## Unreleased

- 开源仓库整理：Apache-2.0 许可证、NOTICE、第三方声明、贡献与安全文档。
- 统一 SemVer 2.0 解析、优先级比较和打包版本校验。
- README 改为面向使用者的四步流程，并新增工作流线稿。
- 基准数据移入 `docs/benchmark.md`。
- 新增 GitHub Actions 测试、lint 与前端构建。
- 桌面界面支持简体中文 / English 切换，设置持久化；转录语言独立配置，新增英文转录与英文说话人分离阈值。
- README 提供英文默认版与简体中文版，首屏与演示资源改为普通 USB 录音笔定位。

## 0.1.0-beta.11 — 2026-10-25

- 同一版本的 `info` 级发布公告不再重复展示；`warning` / `critical` 仍对所有客户端展示。
- macOS 安装包文件名改为 `-macos-arm64.dmg` / `-macos-intel.dmg`。
- 设置页说明录音来源会持续扫描、自动导入去重，来源文件只读。
- 延续 Windows 安装器快捷方式、设备轮询和设置预检修复。

## 0.1.0-beta.10 — 2026-10-25

- 修复 Windows 安装器桌面快捷方式写入用户桌面。
- 设备轮询不再弹出 PowerShell 窗口。
- 设置保存失败时列出具体预检项。

## 0.1.0-beta.9 — 2026-10-14

- 修复 beta.8 真机验收发现的问题。
- 覆盖安装后静态资源写入批次收敛，用户配置、数据库和录音库保持不变。

更早版本的验收记录见 [`docs/product/`](docs/product/README.md)。
