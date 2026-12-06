# PlugScribe beta.13

发布状态（2026-12-06）：已发布。`v0.1.0-beta.13` 是 `0.1.0` stable 之前的候选版本，
三端安装包、GitHub / Forgejo 双 Release、beta 更新清单和生产下载均已就绪；stable 通道
在观察期结束前保持未发布。

- Tag：`v0.1.0-beta.13` → 提交 `5381706`
- GitHub Release：<https://github.com/heyewong/plugscribe/releases/tag/v0.1.0-beta.13>
- Forgejo Release：`v0.1.0-beta.13`（id `1020`）
- Woodpecker tag 流水线：`#148`，macOS arm64 / Intel / Windows x64 全部成功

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

1. 从 `5381706` 创建 `v0.1.0-beta.13`，推送 GitHub 与 Forgejo。
2. Woodpecker tag 流水线 `#148` 构建 macOS arm64、macOS Intel 与 Windows x64，
   并发布 Forgejo Release `1020`。
3. GitHub Release 镜像同一批安装包与 `SHA256SUMS.txt`，不重新构建；发布时间
   `2026-12-06T02:59:35Z`。
4. 生成 beta 通道 `release.json` / `latest.json`，Ed25519 验签后走 0ma-release
   candidate `#84` → promote `#85`；控制面提交 `399f9ba`。
5. 生产清单确认 beta.13 可下载，stable 仍为 404。

## 安装包

| 平台 | 文件 | 大小 | SHA-256 |
| :--- | :--- | ---: | :--- |
| macOS Apple 芯片 | `PlugScribe-0.1.0-beta.13-macos-arm64.dmg` | 47,883,689 B | `0ffb073816b0e817f841b9ae0fde2c9c2ae31b5d39dd6e026417901d21ff3f35` |
| macOS Intel | `PlugScribe-0.1.0-beta.13-macos-intel.dmg` | 115,790,163 B | `58d23cf08af0205fa3a34be9ba1660482be98189894be1daae369082d2c01db4` |
| Windows x64 | `PlugScribe-0.1.0-beta.13-windows-x64.exe` | 334,197,290 B | `56698bd4149d2d3f9a7361362fc2d1a2d68cc951f6a30cca64e098c2f3a93eb3` |

`SHA256SUMS.txt` 为 321 B；GitHub 资产摘要与上表一致，Forgejo 资产为同一批构建产物。

## 更新清单

- 生产 beta 清单：`https://release.0ma.ai/plugscribe/beta/latest.json`，HTTP 200。
- 清单 SHA-256：`1707557afa6b465b85223fd8cea4f1863fc01736af1afe34a4b2c2f81e51f406`。
- 生产响应与仓库内 `latest.json` 字节一致。
- 签名算法 `ed25519`，`key_id` 为 `plugscribe-update-2026`，验签结果 `verified`。
- 生产 stable 清单：`https://release.0ma.ai/plugscribe/stable/latest.json`，HTTP 404。
- 三份生产安装包完整下载后 SHA-256 与清单一致；大文件 Range 请求返回 206 且
  `content-length` 正确。

## 升级说明

beta.12 及更早的 beta 客户端会从 beta feed 发现 beta.13。beta.13 同时检查 stable 与
beta；在 `0.1.0` stable 发布前，stable feed 继续返回 404。stable 正式版发布后，
beta.13 会按 SemVer 选择更高的 `0.1.0` 并自动转正。

安装包仍未做代码签名，系统可能提示确认。

## 真机验收

macOS Apple 芯片已完成 `beta.12 → beta.13` 实机更新：

- 已安装 `0.1.0-beta.12`（build `0.1.0.12`）从 beta feed 发现 `0.1.0-beta.13`，
  签名状态 `verified`。
- 旧客户端走原有 `update-install` 路径，后台下载 47,883,689 B 安装包；
  本地 SHA-256 为 `0ffb0738…f3f35`，与清单一致。
- 下载完成后系统安装包自动打开，挂载卷内 `PlugScribe.app` 的 build 为 `0.1.0.13`。
- 覆盖安装后重启，运行时 `release_version` 为 `0.1.0-beta.13`；强制检查更新返回
  `up_to_date`，beta feed 指向同一版本。

注意：beta.12 不含新的预下载接口，因此这次走的是旧版“下载后打开安装包”路径；
“发现新版本后在后台预下载、关于页显示准备完成”从 beta.13 起生效。

Windows x64 已完成 `beta.12 → beta.13` 实机更新：

- 已安装 `0.1.0-beta.12` 从 beta feed 发现 `0.1.0-beta.13`，签名状态 `verified`。
- 旧客户端走 `update-install` 路径，下载 334,197,290 B；本地 SHA-256 为
  `56698bd4…a93eb3`，与清单一致。
- 下载完成后系统自动打开 Inno Setup 安装向导；关闭向导后以
  `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART` 完成覆盖安装，退出码 `0`。
- 升级后运行时 `release_version` 为 `0.1.0-beta.13`；强制检查更新返回
  `up_to_date`，beta feed 指向同一版本。
- 升级未覆盖用户配置；恢复后的真实配置仍可读取原有 21 条录音记录
  （5 条成功、16 条失败）。

## 仍未覆盖

- 实体双卷录音笔的插入识别、弹出与重插。
- 未安装 WebView2 Runtime 的全新 Windows 离线首装。
- macOS Intel 真机。
