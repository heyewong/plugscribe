# PlugScribe beta.13

发布状态（2026-12-06）：`v0.1.0-beta.13` 是 `0.1.0` stable 之前的候选发布。安装包与
Release 地址在 tag 构建完成后回填；stable 通道在此之前保持未发布。

## 本版内容

- **英文界面与英文转录**：桌面端支持简体中文 / English 切换并持久化；转录语言独立配置，
  新增英文转录与英文说话人分离路径。
- **更新预下载**：发现已签名的新版本后，后台下载安装包并校验 `size` / `sha256`；
  关于页显示准备进度，完成后提供“打开安装程序”。
- **关于页红点**：侧栏 Info 图标在检测到新版本时显示红点，查看关于页后按版本记录为已读。
- **统一安装动作**：安装包只交给系统安装向导，不原地替换应用、不自动重启；录音库、
  设置与凭据保持不变。
- **语言切换修复**：运行中切换界面语言后，导出标签、更新状态与设备标签即时跟随。

## 发布链

1. 从最终提交创建 `v0.1.0-beta.13`，推送 GitHub 与 Forgejo。
2. Woodpecker tag 流水线构建 macOS arm64、macOS Intel 与 Windows x64，并发布 Forgejo Release。
3. GitHub Release 镜像同一批安装包与 `SHA256SUMS.txt`，不重新构建。
4. 生成 beta 通道 `release.json` / `latest.json`，验签后走 0ma-release candidate → promote。
5. 生产清单确认 beta.13 可下载，stable 仍为 404。

## 安装包

构建完成后回填文件名、大小与 SHA-256。

## 升级说明

beta.12 及更早的 beta 客户端会从 beta feed 发现 beta.13。beta.13 同时检查 stable 与
beta；在 `0.1.0` stable 发布前，stable feed 继续返回 404。stable 正式版发布后，
beta.13 会按 SemVer 选择更高的 `0.1.0` 并自动转正。

安装包仍未做代码签名，系统可能提示确认。

## 仍未覆盖

- 实体双卷录音笔的插入识别、弹出与重插。
- 未安装 WebView2 Runtime 的全新 Windows 离线首装。
- macOS Intel 真机。
