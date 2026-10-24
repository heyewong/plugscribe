# PlugScribe beta.10

发布状态（2026-10-25）：beta.10 已发布到 `release.0ma.ai` 与 `0ma.ai` 下载页，三端齐全（macOS Apple 芯片 / macOS Intel / Windows x64），`latest.json` 带 Ed25519 签名与公告 `release-0.1.0-beta.10`。本版修复 Windows 安装器、设备状态轮询窗口和设置预检提示。

## 本版内容

- **Windows 安装器不再因桌面快捷方式失败**：安装器以 `PrivilegesRequired=lowest` 运行，桌面快捷方式改为写入 `{userdesktop}`。此前写入 `{commondesktop}`（`C:\Users\Public\Desktop`）会因普通用户无写权限报 `IPersistFile::Save failed` / `0x80070005`，整个安装中止。
- **设备状态轮询不再弹出 PowerShell 窗口**：Windows 磁盘型号的 WMI 查询使用 `CREATE_NO_WINDOW`，并按盘符缓存 60 秒。插入设备后不再每隔几秒弹出短命控制台窗口。
- **设置保存失败时给出具体原因**：预检未通过时返回并展示每个失败项（如“目录边界：来源目录不能包含输出目录”），附带处理建议并跳到对应设置页，不再只显示“请先处理标记为错误的项目”。

## 验收

- 自动化：`tests.test_windows_packaging`、`test_windows_device`、`test_m2` 新增/相关用例通过；前端 `npm run lint`、`tsc -b`、`npm run build` 通过；0ma-release `make test` 90 项 Python + 11 项 Pages Function 通过。
- CI：Woodpecker push #97（commit `4c3b399`）Windows/macOS 构建通过；tag #99 构建通过并上传 Windows 安装包。macOS 发布步骤因 `CI_COMMIT_SHA` 在该步骤为空未找到暂存目录，已用同一发布脚本从 `99-4c3b399…` 手工补传两份 DMG，并在下载后按 SHA-256 核对清单。工作流已加入 `git rev-parse HEAD` 回退。
- Windows 真机（gen8 Windows 10 LTSC）：静默覆盖安装 beta.10 成功；`%USERPROFILE%\Desktop\PlugScribe.lnk` 创建且目标正确，`C:\Users\Public\Desktop` 无快捷方式；安装版本元数据 `0.1.0-beta.10`；既有录音库 2 项保留。
- 预检 API：目录边界冲突时返回具体错误，并同时列出 MiniMax Key 缺失项。

## 安装包

| 平台 | 文件 | 大小 | SHA-256 |
| --- | --- | ---: | --- |
| darwin-arm64 | PlugScribe-unsigned-arm64.dmg | 51,311,134 | `feee8550ad886d168c7e1dc67e98f6e6705d93ed981dcd354c5bcf64e4d4cda8` |
| darwin-x86_64 | PlugScribe-unsigned-x86_64.dmg | 116,993,046 | `bfeea96f6f001e07c568eaea3f79625fecba3942b8fa82baab2f4f144b54edf3` |
| windows-x64 | PlugScribe-v0.1.0-beta.10-windows-x64.exe | 334,172,869 | `4749bf34d4fc0c289e3f0aba325ad2dfd703c10426b799eb720a1f935744b80e` |

安装包仍未做代码签名，下载页已声明系统可能出现安全提示。

## 仍未覆盖

- 实体双卷录音笔的插入识别、弹出与重插（门槛 5 与 7 的设备部分）。
- 全新机器首次安装，含未安装 WebView2 Runtime 的离线路径。
- macOS Intel 真机（当前只有 CI 构建与 Rosetta 验证）。
- STT Hub 真实服务端到端（沿用 beta.3 的「发布后专项」安排）。

## 发布链

- tag `v0.1.0-beta.10`（commit `4c3b399983da6760f526c462da11fccaf65d5e35`）→ Woodpecker tag 流水线 #99 → Forgejo Release 三端资产。
- 0ma-release：candidate #70 → promote #71；生产部署 `07830dc8-8922-41c7-ad7c-77516ce551b2`，canonical smoke 通过。
- `latest.json` 验签 `verified`；Windows 内容寻址 URL 的 HEAD、ETag、`Range` 与清单一致。
