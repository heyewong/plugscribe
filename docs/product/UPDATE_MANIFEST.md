# 官方下载与更新清单（PlugScribe beta lane）

PlugScribe 的机器可读下载入口由 `0ma-release` 控制面提供，规范地址是：

- 可变：`https://release.0ma.ai/plugscribe/beta/latest.json`
- 不可变：`https://release.0ma.ai/plugscribe/beta/v<release>/release.json`
- 安装包：`https://release.0ma.ai/dl/plugscribe/beta/v<release>/<sha256>/<filename>`

权威契约与严格校验器在 `0ma-release` 仓库：`docs/contracts/plugscribe-beta-manifest.md`、`scripts/validate_plugscribe_manifest.py`。本仓库负责**产出**清单内容并交给该控制面，客户端只读取上面的地址。仓库是否开源与这条链路无关。

## 清单格式

```json
{
  "schema": 1,
  "product": "plugscribe",
  "channel": "beta",
  "release": "0.1.0-beta.6",
  "published_at": "2026-10-13T11:23:01Z",
  "desktop": {
    "darwin-arm64": {
      "filename": "PlugScribe-0.1.0-beta.6-macos-arm64.dmg",
      "url": "https://release.0ma.ai/dl/plugscribe/beta/v0.1.0-beta.6/<sha256>/PlugScribe-0.1.0-beta.6-macos-arm64.dmg",
      "size": 50055705,
      "sha256": "60374d82…"
    },
    "darwin-x86_64": { "…": "…" },
    "windows-x64": {
      "filename": "PlugScribe-v0.1.0-beta.6-windows-x64.exe",
      "url": "https://release.0ma.ai/dl/plugscribe/beta/v0.1.0-beta.6/<sha256>/PlugScribe-v0.1.0-beta.6-windows-x64.exe",
      "size": 334142805,
      "sha256": "9abae709…"
    }
  }
}
```

约束（控制面校验器逐条强制）：

- 顶层字段必须**恰好**是 `schema` / `product` / `channel` / `release` / `published_at` / `desktop`，没有多余字段。
- `schema=1`、`product="plugscribe"`、`channel="beta"`；`release` 不带 `v` 前缀，形如 `0.1.0-beta.6`。
- `published_at` 必须是 `YYYY-MM-DDTHH:MM:SSZ`（UTC，秒级，无时区偏移、无小数秒）。
- `desktop` 的键只允许 `darwin-arm64` / `darwin-x86_64`（`.dmg`）与 `windows-x64`（`.exe`）；每项恰好是 `filename` / `url` / `size` / `sha256`。
- `url` 用内容寻址形式 `…/v<release>/<sha256>/<filename>`；不带 sha256 段的旧形式只在安装包小于 300 MB 时被接受，大于 300 MB 的必须用内容寻址形式。
- 通道不发布源码归档。

## 产出方式

工具：`packaging/update/update_manifest.py`（仅标准库，校验规则与控制面一致）。

三个平台的安装包由不同作业构建，所以清单在**三份安装包齐备后**一次性生成：

```sh
python packaging/update/update_manifest.py render \
  --release 0.1.0-beta.6 \
  --desktop darwin-arm64=release/PlugScribe-v0.1.0-beta.6-macos-arm64/PlugScribe-0.1.0-beta.6-macos-arm64.dmg \
  --desktop darwin-x86_64=release/PlugScribe-v0.1.0-beta.6-macos-x86_64/PlugScribe-0.1.0-beta.6-macos-intel.dmg \
  --desktop windows-x64=build/windows-beta3/installer/PlugScribe-v0.1.0-beta.6-windows-x64.exe \
  --output release.json
python packaging/update/update_manifest.py validate release.json
```

`published_at` 默认取当前 UTC 秒。生成的清单必须与 `0ma-release/public/plugscribe/beta/` 下的现有文件同构。

## CI 与发布步骤

两个 Woodpecker 配置（`.woodpecker/macos.yml`、`.woodpecker/windows.yml`）在 `push`、`manual`、`tag` 上都触发，但结构上区分「验证」与「发布」：

- **构建步骤**（`macos-test-and-package`、`windows-test-and-package`）不引用任何受保护 secret，所以普通 push 也会跑整套测试、打包与审计，只是不上传；受保护 secret 若出现在整条流水线里，Woodpecker 会在流水线创建阶段直接拒绝该事件。
- **发布步骤**（`publish-release`）只在 `tag` 事件运行，引用受保护 secret `forgejo_release_token`（该 secret 本身只允许 `manual`/`tag` 事件），负责把已暂存的安装包上传到 Forgejo Release。
- **clone 步骤**自带只读仓库令牌 secret `plugscribe_clone_token`：clone 在隔离的 HOME 下执行，读不到 agent 的 `~/.netrc`，不显式提供凭据时私有仓库的 push 流水线会在 fetch 阶段失败。
- 发布版本一律来自 tag（`CI_COMMIT_TAG`）；打包脚本里的默认版本只用于本地或推送构建打标签，改动时跟着最新发布版本更新。

## 交给控制面

`0ma-release` 的发布器从它自己的 `public/plugscribe/beta/` 读取清单，然后：

1. 校验清单；
2. 读取本仓库 Forgejo Release `v<release>`，要求**其资产集合恰好等于清单里的 filename 集合**（多一个或少一个都会失败）；
3. 逐一下载并核对 `size` 与 `sha256`；
4. 把安装包上传到 R2 键 `dl/plugscribe/beta/v<release>/<sha256>/<filename>`，写 `plugscribe/beta/<release>/release.json` 与 `plugscribe/beta/latest.json`，再部署 Pages。

所以落地一个 beta 的步骤是：把本次 `release.json` 放进 `0ma-release` 的 `public/plugscribe/beta/v<release>/release.json`、把同内容更新到 `latest.json`，再走控制面的发布（preview → production）。**这一步不改本仓库的 CI**：Forgejo Release 仍是构建记录，公开页面只提供控制面产出的清单与安装包。

## 签名与公告（可选字段）

清单可携带两个可选顶层字段（控制面契约已支持）：

- `signature`：`{"algorithm":"ed25519","key_id","value"}`，签的是**规范字节**——去掉 `signature` 字段、键排序、紧凑分隔符、ASCII 转义的 JSON。
- `announcement`：`{"id","level","title","body","url"}`，发布时公告；只出现在可变的 `latest.json`，不可变 `release.json` 不带。`info` 级公告只在新版本可用时展示；`warning` / `critical` 级对已是最新版的客户端也展示，用于服务或安全通知。

签发（私钥由维护者保管，仓库与安装包都不含私钥）：

```sh
python packaging/update/sign_manifest.py keygen --private-key ~/…/plugscribe-release-signing.key   # 仅首次
python packaging/update/sign_manifest.py sign --private-key ~/…/plugscribe-release-signing.key \
  --key-id plugscribe-update-2026 --manifest release.json
python packaging/update/sign_manifest.py verify --public-key <hex> --manifest release.json
```

公钥内置在 `plugscribe/update_signing.py::PUBLIC_KEYS`（按 `key_id` 索引，便于轮换）。客户端在清单带 `signature` 时必须验签通过才接受；**自动下载安装要求签名状态为 `verified`**，签名缺失或失败都拒绝安装。

## 客户端行为

1. 读取 `https://release.0ma.ai/plugscribe/beta/latest.json`，按平台（macOS Apple Silicon / Intel、Windows x64）取条目，与本地 `release_version` 比较。
2. 校验清单签名：`invalid` 直接判定更新不可用；`verified` / `absent` 继续（后者是过渡态，不满足自动安装条件）。
3. 有新版时在"关于"页显示版本；点"下载并安装"后由客户端下载该平台安装包：
   - 只接受 `https://release.0ma.ai` 的地址与纯 `.dmg` / `.exe` 文件名；
   - 流式下载到 `.part`，按清单的 `size` 与 `sha256` 校验通过后才落盘，失败删除半包并保持当前版本可用；
   - Windows 交给系统默认处理程序（Inno Setup 安装器）；macOS 见下节原地替换，失败回退为打开 DMG。
4. 清单里的 `announcement` 在应用顶部显示为可关闭横幅，按 `id` 去重（关闭状态持久保存）。客户端版本已不低于清单版本时，`info` 级公告不再展示，避免“已升级却仍收到同一版本推送”；`warning` / `critical` 级仍展示。网络不可用或清单缺失时静默保持现状。

## macOS 原地更新

macOS 上"下载并安装"在签名与 SHA-256 都通过后走原地替换，不让用户拖拽：

1. 只读挂载 DMG，把唯一的 `.app` 拷到应用数据目录下的 staging（与目标同卷，替换是 rename 而非拷贝）。
2. 写入 `updates/pending-swap.json` 标记，并拉起 detached helper；helper 等**原生壳进程**退出。
3. 后端按既有退出流程停服退出；壳读到标记即整体退出（没有标记则视为意外退出，自动重启后端，最多 5 次、逐步退避）。
4. helper 原子换包（旧包先改名保留）→ 重启新版 → 15 秒内没起来就回滚并重启旧版；成功后才删旧包与标记。

护栏：仅当签名 `verified`、`size`/`sha256` 匹配、且**当前没有转录在进行**时执行；不剥离 quarantine、不绕过 Gatekeeper；不触碰用户数据目录；staging 或换包失败都回退到打开 DMG。转录中断不会发生（进行中会拒绝更新），任务状态仍持久保存在本地。

## 原生壳的退出语义

后端进程只负责本地服务，**壳决定一次后端退出意味着什么**。两端共用同一套判据，标记文件都放在应用数据目录：

| 后端退出的原因 | 标记 | 壳的行为 |
|---|---|---|
| 用户显式退出（应用内"退出 PlugScribe"、托盘/菜单退出） | `user-exit.json` | 结束整个应用 |
| 原地更新（macOS） | `updates/pending-swap.json` | 结束整个应用，交给 helper 换包 |
| 其他（崩溃、被结束） | 无 | 重启后端（最多 5 次、逐步退避） |

`user-exit.json` 只在 `request_exit(confirm=True)` 被接受时写下（需要确认而用户未确认时不留标记），后端每次启动都会清掉它，因此残留标记不会把后来的崩溃误判成用户退出。壳在据此退出时会删除该标记。

## 测试

- `tests/test_update_manifest.py`：契约字段、平台/后缀、内容寻址 URL、300 MB 阈值、日期格式、非法输入与命令行。
- `tests/test_update_check.py`：版本比较、平台选择、离线/异常容错、缓存。

任何格式变更都要同步 `0ma-release` 的契约与校验器；改动前先用 `0ma-release` 的校验器双向验证一次（本仓库生成的清单要过它，线上清单要过本仓库的 `validate`）。
