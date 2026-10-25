# PlugScribe beta.11

发布状态（2026-10-25）：beta.11 已发布到 `release.0ma.ai` 与 `0ma.ai` 下载页，三端齐全（macOS Apple 芯片 / macOS Intel / Windows x64），`latest.json` 带 Ed25519 签名与公告 `release-0.1.0-beta.11`。

## 本版内容

- **不再重复同一版本的发布通知**：客户端版本已不低于清单版本时，`info` 级公告不再展示；`warning` / `critical` 仍对所有客户端展示，用于服务或安全通知。
- **macOS 安装包文件名更清楚**：改为 `PlugScribe-<版本>-macos-arm64.dmg` / `-macos-intel.dmg`，不再使用内部构建式的 `unsigned-arm64` / `unsigned-x86_64`。安装包仍未签名，下载页已声明。
- **录音来源说明**：设置页在“录音来源”卡片内说明会持续扫描目录及子目录、自动导入去重并转录，来源文件只读。
- 延续 beta.10 的修复：Windows 安装器桌面快捷方式写入用户桌面、设备轮询不再弹出 PowerShell 窗口、设置保存失败时列出具体预检项。

## 验收

- tag 流水线 #106（commit `58d9fb4`）：Windows 构建与发布成功；macOS 构建成功，发布步骤因 Woodpecker 在编译期替换工作流内的 shell 变量失败，已用发布脚本从 `106-58d9fb4…` 补传两份 DMG。工作流已改为把路径计算放进发布脚本（`446618d`）。
- gen8 Windows 10 LTSC：静默覆盖安装 beta.11 成功；用户桌面快捷方式创建、公共桌面无快捷方式；版本 `0.1.0-beta.11`；既有录音库 2 项保留。
- 清单与安装包下载后逐字节计算 SHA-256 一致。
- 0ma-release candidate #72 → promote #73；生产部署 `0edc7b6e-ae9e-4697-98da-53bca4625228`，canonical smoke 通过；公网 `latest.json` 验签 `verified`。
- `0ma.ai` 下载页 commit `1c58224`，生产部署 `2317afb0.0ma-ai.pages.dev`。

## 安装包

| 平台 | 文件 | 大小 | SHA-256 |
| --- | --- | ---: | --- |
| darwin-arm64 | PlugScribe-0.1.0-beta.11-macos-arm64.dmg | 51,320,808 | `751e2ccefa20cfcd26548655191d8972749b450a4be87317882303ce8818c76c` |
| darwin-x86_64 | PlugScribe-0.1.0-beta.11-macos-intel.dmg | 117,020,732 | `daf0c063e9cd41bc13cd91e59cfa8f20a2c1ae05450f3bbbe69beb9a40dbb1af` |
| windows-x64 | PlugScribe-v0.1.0-beta.11-windows-x64.exe | 334,173,091 | `9529780a2e9dee02f709e23d19c32e5d775b488df12b9d8e494d4b6d558b5eda` |

安装包仍未做代码签名，下载页已声明系统可能出现安全提示。

## 仍未覆盖

- 实体双卷录音笔的插入识别、弹出与重插。
- 全新机器首次安装，含未安装 WebView2 Runtime 的离线路径。
- macOS Intel 真机（当前只有 CI 构建与 Rosetta 验证）。
- STT Hub 真实服务端到端。

## 升级说明

beta.10 及更早的客户端会收到 beta.11 的更新与公告；beta.11 客户端不会再次展示同一版本的 `info` 公告。macOS 的原地更新仍要求签名与 SHA-256 校验通过；安装包文件名变化不影响清单中的内容寻址下载。
