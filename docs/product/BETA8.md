# PlugScribe beta.8 候选与 Windows 真机验收

发布状态（2026-10-14）：beta.8 已发布到 `release.0ma.ai` 与 `0ma.ai` 下载页，三端齐全（macOS Apple 芯片 / macOS Intel / Windows x64），`latest.json` 带 Ed25519 签名与公告。macOS 侧已完成应用内原地更新真机闭环；本页记录 **Windows x64 在 gen8 Windows 10 LTSC 真机上的验收结果**，门槛沿用 [`WINDOWS_BETA3.md`](./WINDOWS_BETA3.md) 的「gen8 真机门槛」。

## 验收对象与环境

- 候选包：`PlugScribe-v0.1.0-beta.8-windows-x64.exe`，334,168,753 bytes，SHA-256 `abe8f4e1b1403a8c573655de4f0fee966aeed3806a4b093c2f2b76362551ea68`。
  - 与线上 `https://release.0ma.ai/plugscribe/beta/latest.json` 的 `desktop["windows-x64"]` 条目逐字节一致；测试机上的流水线产物（`plugscribe-ci-artifacts/windows/77-bbef4f37…`）同哈希。
- 测试机：`DESKTOP-8PR8VPG`（gen8 `win10lstc` / `win10vm`），Windows 10 Enterprise LTSC x64 build 19044，交互桌面会话（RDP）用户 `huanghe`。
- 安装前状态：已安装 `0.1.0-beta.6`；`%LOCALAPPDATA%\PlugScribe` 已有 `config.json` 与 `plugscribe.sqlite3`；`Documents\PlugScribe` 有 1 条既有录音。
- 平台边界不变：Windows 只使用 MiniMax / STT Hub，不做本地 Whisper、不探测 CUDA（沿用 beta.3 的「明确不做」）。

## 结果

| # | gen8 真机门槛 | 结果 |
|---|---|---|
| 1 | Windows 10 LTSC x64 上安装和首次启动，不预装 Python、Node.js、FFmpeg 或开发工具 | 部分通过（见下） |
| 2 | 应用在自己的窗口打开；关闭窗口后托盘可重新打开；退出后进程和本地端口消失 | 通过 |
| 3 | 设置页只出现 MiniMax 与 STT Hub；全应用搜索不到面向用户的本地 Whisper/CUDA 入口 | 通过（渲染与载荷；字面搜索见发现 A） |
| 4 | MiniMax Key 可输入、验证、保存、重启后继续使用且不回显明文 | 通过 |
| 5 | 插入测试录音笔后能按设备/卷识别两个卷，找到新录音并完成复制校验 | 未覆盖（无实体录音笔） |
| 6 | 使用 MiniMax 完成一条短录音，结果可查看 | 通过 |
| 7 | 正常弹出设备后录音库仍完整；再次插入不重复复制或转录同一内容 | 部分通过（去重已验，设备部分未覆盖） |
| 8 | 覆盖安装下一构建后录音、转录、标题、设备来源和凭据仍在 | 通过 |

### 1｜安装与启动环境

静默覆盖安装（`/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`）返回 0，注册表卸载项变为 `PlugScribe version 0.1.0-beta.8`。当前用户 `PATH` 上未发现 `python`/`python3`/`ffmpeg`/`ffprobe`/`dotnet`/`ISCC`，但存在 Node.js（`%LOCALAPPDATA%\pi-node\current\node.exe`）。因此「完全不预装开发者工具」的前提只部分成立；本次是覆盖安装而非全新机器首装，WebView2 也仍是「运行时已安装」这条路径（与 beta.3 记录的限制相同）。

### 2｜桌面壳行为

- 启动：壳进程 + 后端进程，窗口标题 `PlugScribe`、窗口句柄非 0 且可见，只监听 `127.0.0.1:<随机端口>`。
- 关闭窗口（`WM_CLOSE`）：窗口句柄归零、不再可见；壳与后端进程不变，端口仍在监听，后端仍报告 `release_version=0.1.0-beta.8` —— 即「关闭窗口后继续在托盘运行」。
- 重新唤起（再次运行壳，等价托盘重新打开）：窗口重新可见，壳 1 个、后端 1 个、监听 1 个 —— 单实例生效，不会起第二个 worker。
- 托盘菜单「退出 PlugScribe」：触发真实菜单项后 2 秒内后端进程与监听消失，随后壳进程退出，最终 **0 进程、0 监听**。

### 3｜平台边界

`/api/runtime` 报告 `windows_remote_only=true`、`provider_ids=["minimax","stt-hub"]`、`supports_local_transcription=false`、`label="MiniMax"`。

渲染结果：壳加载的 `index.html` 引用 `settings-page-ijTo1dYN.js`（与仓库中已提交的前端构建逐字节一致），该组件的转录服务下拉是 `{supportsLocal && <option>本机 Whisper</option>}`，Windows 上 `supports_local_transcription=false` 使该项不渲染，实际只出现 MiniMax 与 STT Hub。

载荷检查：安装目录内没有文件名匹配 `whisper|ggml|cuda|cublas|torch|nvidia|faster|ctranslate` 的文件，也没有本地模型目录（`%LOCALAPPDATA%\PlugScribe\Models` 不存在）；大于 20 MiB 的文件只有随包 `ffmpeg.exe`/`ffprobe.exe`。

按字面核对「全应用搜索不到」时不成立，原因有二，均不影响渲染结果：当前前端构建里仍保留被运行时开关挡住的 `本机 Whisper` 分支字符串；并且升级后的安装目录里累积着旧版本遗留的前端 chunk（见「发现」）。

### 4｜MiniMax 凭据

- 保存：`{"accepted":true,"configured":true,"message":"MiniMax API Key 已安全保存"}`。
- 界面：壳加载的 `settings-page-ijTo1dYN.js` 内含 `minimax-credentials`、`minimax-credentials/check`、`stt-hub-credentials` 端点与 `type="password"` 输入、`MiniMax API Key` 文案 —— 输入、验证、保存与清除都在界面里。
- 验证：`/api/settings/minimax-credentials/check` → `{"available":true,"configured":true,"message":"MiniMax API Key 有效，测试音频识别成功"}`（合成探针，不读取用户录音）。
- 重启后：全新后端进程 `/api/settings` → `minimax_api_key_configured=true`、`minimax_credential_source=keychain`；接口与界面均不回显明文。
- 环境备注：同一保存动作在 SSH 网络登录会话中会失败（`CredWrite` + `CRED_PERSIST_LOCAL_MACHINE` 返回「无法保存 PlugScribe 凭据」），在真实交互桌面会话中成功。这是登录会话类型限制，不是产品缺陷，但意味着远程 SSH 自动化不能覆盖凭据写入。

### 6｜短录音闭环

用系统 TTS 生成 21.8 秒英文测试录音（避免复用库中已有内容而触发去重），放入配置的来源目录并触发扫描：约 15 秒完成，`stage=completed`、244 字、1 段；导出 `transcript.md`(419 B)/`transcript.txt`(269 B)/`transcript.srt`(290 B) 落在 `Documents\PlugScribe\2026-10-14_7ed70937c870`，录音库总数 1 → 2，稿件可在录音库查看。

### 7｜去重

把已转录的同一段音频改名复制回来源目录并重扫，录音库总数保持 2 —— 内容哈希去重生效，不会重复复制或重复转录。实体录音笔的弹出/重插部分未覆盖。

### 8｜覆盖安装的数据保留

安装前后 `%LOCALAPPDATA%\PlugScribe` 的 `config.json` SHA-256 与 `plugscribe.sqlite3` 字节数完全一致，`Documents\PlugScribe` 录音库保留；上一轮写入的凭据在新进程仍可用。

## 未覆盖 / 仍需完成

- **门槛 5**：实体双卷录音笔的插入识别与复制校验。
- **门槛 7 的设备部分**：正常弹出后录音库完整、再次插入不重复；本次只验证了内容哈希去重。
- **全新机器的首次安装**：含未安装 WebView2 Runtime 的离线路径；本次是在已有 beta.6 与 WebView2 的机器上覆盖安装。
- **门槛 3 的字面部分**：当前构建的 JS 仍含被运行时开关挡住的「本机 Whisper」字符串，且升级后的安装目录会保留旧版本 chunk（发现 A）。
- **STT Hub 真实服务**：沿用 beta.3 的「发布后专项」安排，不阻塞本版。

## 发现

### A｜覆盖安装不清理上一版移除的前端文件

覆盖安装后，`backend\_internal\plugscribe\static\assets` 里同时存在四批构建产物（目录时间戳 2026/10/08、10/11、10/13、10/14）；只有 10/14 那批是本次 beta.8 安装写入的，其余三批来自更早安装并且不再被 `index.html` 引用。安装目录 443,863,035 bytes 中约 1.6 MB 属于这类陈旧前端文件。Inno Setup 升级只增改不删除，安装器目前没有 `[InstallDelete]` 之类的清理项。影响：升级机器上的应用目录会持续累积文件，也会让「全应用搜索某字符串」这类按字面执行的检查命中旧版本内容。待定：是否在安装器中声明清理 `backend\_internal\plugscribe\static`，或在升级时由应用删除不再被引用的资源。

### B｜应用内「退出 PlugScribe」的语义（待决）

应用内退出（设置 → 启动与诊断 → 退出应用）会停止后端并释放端口，但原生壳仍留在托盘中、页面提示「现在可以关闭此页面」，用户还需再用托盘菜单退出。macOS 壳对同一路径的处理是自动重启后端（`launcher.m` 的 `backendExited`：非用户退出、无 `updates/pending-swap.json` 标记时重启，最多 5 次）。两端目前都把「应用内退出」与「整应用退出」当成两件事。托盘菜单退出本身已通过验收。待定：是否把应用内退出统一定义为整应用退出（后端写用户退出标记、壳据此退出，崩溃仍自动重启），或按平台隐藏该入口。
