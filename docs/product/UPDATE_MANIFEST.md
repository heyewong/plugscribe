# 官方下载与更新清单（PlugScribe stable / beta lanes）

PlugScribe 的机器可读下载入口由 `0ma-release` 控制面提供，规范地址是：

- 可变清单（核心路由）：`https://release.0ma.ai/meta/plugscribe/<channel>/desktop/latest.json`
- 不可变清单（核心路由）：`https://release.0ma.ai/meta/plugscribe/<channel>/desktop/v<release>/release.json`
- 安装包（核心数据面）：`https://release.0ma.ai/artifacts/plugscribe/desktop/<platform>/v<release>/<sha256>/<filename>`

历史客户端使用的 `/plugscribe/<channel>/latest.json`、`/plugscribe/<channel>/v<release>/release.json`
与 `/dl/plugscribe/<channel>/v<release>/<sha256>/<filename>` 由网关兼容层继续提供，已有清单
和对象不需要改写；新版本清单统一生成 `/artifacts/...` 地址。

`<channel>` 当前为 `stable` 或 `beta`；未来新增 `alpha` / `dev` 时沿用同一路径规则，
不需要改客户端路由。`stable` 的 `release` 必须是 `X.Y.Z`，其他通道必须是
`X.Y.Z-<channel>.N`（例如 `1.1.0-beta.1`）。

权威契约与严格校验器在 `0ma-release` 仓库：`docs/contracts/plugscribe-beta-manifest.md`、`scripts/validate_plugscribe_manifest.py`。本仓库负责**产出**清单内容并交给该控制面，客户端只读取上面的地址。仓库是否开源与这条链路无关。

## 清单格式

```json
{
  "schema": 1,
  "product": "plugscribe",
  "channel": "stable",
  "release": "1.1.0",
  "published_at": "2026-10-13T11:23:01Z",
  "desktop": {
    "darwin-arm64": {
      "filename": "PlugScribe-1.1.0-macos-arm64.dmg",
      "url": "https://release.0ma.ai/artifacts/plugscribe/desktop/darwin-arm64/v1.1.0/<sha256>/PlugScribe-1.1.0-macos-arm64.dmg",
      "size": 50055705,
      "sha256": "60374d82…"
    },
    "darwin-x86_64": { "…": "…" },
    "windows-x64": {
      "filename": "PlugScribe-1.1.0-windows-x64.exe",
      "url": "https://release.0ma.ai/artifacts/plugscribe/desktop/windows-x64/v1.1.0/<sha256>/PlugScribe-1.1.0-windows-x64.exe",
      "size": 334142805,
      "sha256": "9abae709…"
    }
  }
}
```

约束（控制面校验器逐条强制）：

- 顶层字段必须**恰好**是 `schema` / `product` / `channel` / `release` / `published_at` / `desktop`，没有多余字段。
- `schema=1`、`product="plugscribe"`、`channel` 与清单路径一致；`release` 不带 `v` 前缀。
- `stable` 的 `release` 形如 `1.1.0`；`beta` 形如 `1.1.0-beta.6`。
- `published_at` 必须是 `YYYY-MM-DDTHH:MM:SSZ`（UTC，秒级，无时区偏移、无小数秒）。
- `desktop` 的键只允许 `darwin-arm64` / `darwin-x86_64`（`.dmg`）与 `windows-x64`（`.exe`）；每项恰好是 `filename` / `url` / `size` / `sha256`。
- 安装包文件名统一为 `PlugScribe-<release>-<platform>.<ext>`，版本前不加 `v`。
- 新清单的 `url` 使用内容寻址的 `/artifacts/plugscribe/desktop/<platform>/v<release>/<sha256>/<filename>`；
  历史 `/dl/plugscribe/<channel>/v<release>/<sha256>/<filename>` 形式继续被校验器接受，
  不带 sha256 段的旧形式只在安装包小于 300 MB 时被接受，大于 300 MB 的必须用内容寻址形式。
- 通道不发布源码归档。

## 产出方式

工具：`packaging/update/update_manifest.py`（仅标准库，校验规则与控制面一致）。

三个平台的安装包由不同作业构建，所以清单在**三份安装包齐备后**一次性生成：

```sh
python packaging/update/update_manifest.py render \
  --channel stable \
  --release 1.1.0 \
  --desktop darwin-arm64=release/PlugScribe-v1.1.0-macos-arm64/PlugScribe-1.1.0-macos-arm64.dmg \
  --desktop darwin-x86_64=release/PlugScribe-v1.1.0-macos-x86_64/PlugScribe-1.1.0-macos-intel.dmg \
  --desktop windows-x64=build/windows-beta3/installer/PlugScribe-1.1.0-windows-x64.exe \
  --output release.json
python packaging/update/update_manifest.py validate release.json --channel stable
```

`published_at` 默认取当前 UTC 秒。生成的清单必须与 `0ma-release/manifests/plugscribe/<channel>/` 下的现有文件同构。

## CI 与发布步骤

Woodpecker 的 workflow 名取自 `.woodpecker/` 下的文件名。三个 workflow 只在需要时启动，
普通 `push` 不再触发任何物理机打包：

- **`macos-test-and-package`**（`.woodpecker/macos-test-and-package.yml`）与
  **`windows-test-and-package`**（`.woodpecker/windows-test-and-package.yml`）只在
  `tag` 与 `manual` 事件触发：日常改代码／改文档只走 GitHub Actions 的轻量 CI（单测与
  前端 lint/build），不会让两台物理机开始打包。
  - 构建步骤（`test-and-build-macos-installers` / `test-and-build-windows-installer`）
    不引用受保护的 release token：跑整套测试、打包与审计，产物落到本机候选目录。
  - 上传步骤（`upload-macos-installers-to-forgejo` / `upload-windows-installer-to-forgejo`）
    只在 `tag` 事件运行，引用只允许 `tag` 事件的 `forgejo_release_token`，把已暂存的
    安装包上传到 Forgejo Release。`manual` 运行只构建、不上传。
- **`release`**（`.woodpecker/release.yml`）是汇总发布：只在 `tag` 触发，并
  `depends_on: [macos-test-and-package, windows-test-and-package]`——两个平台 workflow
  都在同一个 tag 上成功后才启动。它从 Forgejo Release 取回三份安装包，生成全局
  `SHA256SUMS.txt`，先上传到 Forgejo Release，再把同一批字节（三份安装包 +
  `SHA256SUMS.txt`）镜像到 GitHub Release（不存在就创建），并逐项复核两端的资产集合、
  大小与 SHA-256。已有资产只在字节一致时才接受（幂等），不一致直接失败。
  它使用 `forgejo_release_token` 与只允许 `tag` 事件的 `github_release_token`。
- **clone 步骤**自带只读仓库令牌 secret `plugscribe_clone_token`：clone 在隔离的 HOME 下
  执行，读不到 agent 的 `~/.netrc`。
- 发布版本一律来自 tag（`CI_COMMIT_TAG`）：`vX.Y.Z` 归入 stable，带 prerelease 后缀的
  归入对应通道。

### 仓库拓扑：Forgejo 主仓库 + GitHub 单向镜像

- **Forgejo `huanghe/plugscribe` 是唯一主仓库**。GitHub `heyewong/plugscribe` 是它的
  单向 push mirror（Forgejo 仓库设置 → Push mirror：`sync_on_commit` + 10 分钟间隔，
  branch filter `main`）。以后只推 Forgejo，不再两边双推。
- GitHub 仍然接受 PR：GitHub Actions 的 `CI` 对 PR 跑单测与前端 lint/build。PR 合并到
  GitHub main 后，GitHub main 会领先于 Forgejo main。GitHub 云端 runner 到不了内网
  Forgejo，所以回推不在 GitHub Action 里做。
- **反向同步**由 Woodpecker repo 4 的 cron `github-main-sync`（每天上海时间零点，
  `0 0 * * *`，`event: [cron, manual]`；
  手动触发时在 Run pipeline 里只选 `sync-github-main`）
  执行 `.woodpecker/sync-github-main.yml`：fetch GitHub main → GitHub 领先则 fast-forward
  Forgejo main；双方都前进时把 GitHub main 合并进 Forgejo main（冲突会让该 cron 失败，
  需人工处理）→ 推回 Forgejo main。随后 Forgejo → GitHub push mirror 镜像回 GitHub，
  此时是 no-op（GitHub 已有这些提交）。
- GitHub main 的 `enforce_admins` 已关闭（管理员 token 的 push 可绕过必需状态检查，供
  mirror 使用）；PR 仍受 7 项必需状态检查约束。GitHub 侧的其它非 main 分支属于镜像，
  以 Forgejo 为准。

### 安全边界（PR 与内网 Woodpecker）

- 内网 Woodpecker 只在受信任事件上跑：打包 workflow 只有 `tag`（正式发布）与 `manual`
  （仓库管理员在 Woodpecker 手动触发）；`sync-github-main` 只有 `cron` 与 `manual`。`push` 和
  `pull_request` 都不会为它们创建流水线。Woodpecker repo 4 的 `allow_pr` 已关闭，
  PR 不创建流水线。
- GitHub Actions 的 `CI` 只跑 GitHub 公共 runner：`permissions: contents: read`，不引用
  任何 secret；`pull_request` 工作流拿不到 secret。所有外部贡献者的 fork PR 需要维护者
  审批（fork-pr-contributor-approval = `all_external_contributors`）。不要用
  `pull_request_target` 或把 PR 代码交给内网 self-hosted runner。
- 受保护 secret 按事件限定：`github_release_token` 只允许 `tag`，
  `plugscribe_forgejo_sync_token` 只允许 `cron`/`manual`，`forgejo_release_token` 只允许
  `tag`/`manual`，`plugscribe_clone_token` 是只读 clone token。
- GitHub Actions 的 action 引用钉到 commit SHA（ci.yml 里带 `# v7` 注释），仓库打开
  `sha_pinning_required`。
- CI 用的 GitHub 凭据是仅限 `heyewong/plugscribe` 的 fine-grained PAT
  `plugscribe-ci-release-mirror-20261220`（Contents + Workflows: Read and write；
  Metadata: Read-only；到期 2027-12-19），用于 Forgejo push mirror 与 Woodpecker 的
  `github_release_token`。旧的全账号 OAuth token 不再用于 CI。

## 产物镜像（双远端）

每个公开版本必须把同一份构建产物同时发布到两个 Release，缺一即视为发布未完成：

- **Forgejo** `huanghe/plugscribe` 的 `v<release>`：构建记录，也是 0ma-release 拉取安装包的来源。
- **GitHub** `heyewong/plugscribe` 的 `v<release>`：开源平台镜像；预发布标为 prerelease，正式版标为 latest。

两个 Release 的资产集合必须一致：三份安装包（macOS arm64 / macOS Intel / Windows x64）加
`SHA256SUMS.txt`。文件名、大小与 SHA-256 必须和更新清单一致；GitHub 端只做同字节镜像，
不重新构建。GitHub Release 先以 draft 建立、上传并校验完 4 个资产后才 publish；上传后逐项核对
两份资产清单，任一远端缺失或大小不符都不得进入控制面 promote。

GitHub Release 继续作为人工下载与同字节备份镜像保留，不参与应用内更新；应用内更新只读取
`release.0ma.ai` 的签名清单。

## 交给控制面

`0ma-release` 的发布器从它自己的 `manifests/plugscribe/stable/` 与
`manifests/plugscribe/beta/` 读取 reviewed 清单，然后：

1. 校验清单；
2. 读取本仓库 Forgejo Release `v<release>`，要求其资产集合恰好等于清单里的 filename 集合加上
   `SHA256SUMS.txt`（多一个或少一个都会失败）；
3. 逐一下载并核对 `size` 与 `sha256`；
4. 把安装包写入 R2 键 `artifacts/plugscribe/desktop/<platform>/v<release>/<sha256>/<filename>`
   （历史 `/dl/plugscribe/...` 清单继续映射到对应的 `dl/plugscribe/...` 键），写对应通道的
   `meta/plugscribe/<channel>/desktop/v<release>/release.json` 与
   `meta/plugscribe/<channel>/desktop/latest.json`，再部署 Pages。

所以落地一个版本的步骤是：先按「产物镜像（双远端）」把 Forgejo 与 GitHub 两个 Release
补齐并核对一致；然后把本次 `release.json` 放进 `0ma-release` 的
`manifests/plugscribe/<channel>/v<release>/release.json`，把同内容（可额外带公告）
更新到对应通道的 `latest.json`，再走控制面的 Candidate → Promote。
**这一步不改本仓库的 CI**：Forgejo Release 仍是构建记录，公开页面只提供控制面
产出的清单与安装包。stable 与 beta 的 `latest.json` 相互独立，不能互相覆盖。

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

1. 读取本地 `update_channel`；缺省时按已安装版本推断：含 prerelease 为 `beta`，否则为 `stable`。
2. 按通道链取候选 feed：`stable → [stable]`，`beta → [stable, beta]`，
   未来 `alpha → [stable, beta, alpha]`。每个 feed 独立读取
   `https://release.0ma.ai/meta/plugscribe/<channel>/desktop/latest.json`（旧版客户端仍读取
   `/plugscribe/<channel>/latest.json`，由网关兼容层映射到同一份字节），按平台
   （macOS Apple Silicon / Intel、Windows x64）取条目。
3. 每个 feed 校验签名和 `channel` 字段：`invalid` 只淘汰该 feed；
   `verified` / `absent` 继续（后者不满足自动安装条件）。清单声明的通道与
   URL 路径不一致时直接淘汰该 feed。
4. 过滤掉不高于当前版本的候选，按 SemVer 优先级取最高者；同版本 stable
   优先于 beta。因此 beta 客户端会选更高版本的 stable 正式版，而 stable
   客户端永远不会看到 beta。
5. 有新版时在"关于"页显示版本和来源通道；点"下载并安装"后由客户端下载：
   - 只接受 `https://release.0ma.ai` 的地址与纯 `.dmg` / `.exe` 文件名；
   - 流式下载到 `.part`，按清单的 `size` 与 `sha256` 校验通过后才落盘，失败删除半包并保持当前版本可用；
   - macOS 用 `open` 打开 DMG，Windows 交给系统默认处理程序（Inno Setup 安装器）；
   - **不做原地替换、不自动重启**；由用户在系统向导里完成安装，避免未签名/
     未公证包被 Gatekeeper/SmartScreen 拦截后回滚。
6. 若下载来源是 stable 且本地通道仍是 beta，写入
   `updates/pending-channel.json`。新版本首次启动时，只有
   `release_version == pending.version` 才把 `update_channel` 切为 `stable`；
   安装向导被取消或版本不符时清除 pending、保持原通道。
7. 清单里的 `announcement` 在应用顶部显示为可关闭横幅，按 `id` 去重（关闭状态持久保存）。客户端版本已不低于清单版本时，`info` 级公告不再展示，避免“已升级却仍收到同一版本推送”；`warning` / `critical` 级仍展示。网络不可用或清单缺失时静默保持现状。

## 原生壳的退出语义

后端进程只负责本地服务，**壳决定一次后端退出意味着什么**。两端共用同一套判据，标记文件都放在应用数据目录：

| 后端退出的原因 | 标记 | 壳的行为 |
|---|---|---|
| 用户显式退出（应用内"退出 PlugScribe"、托盘/菜单退出） | `user-exit.json` | 结束整个应用 |
| 其他（崩溃、被结束） | 无 | 重启后端（最多 5 次、逐步退避） |

`user-exit.json` 只在 `request_exit(confirm=True)` 被接受时写下（需要确认而用户未确认时不留标记），后端每次启动都会清掉它，因此残留标记不会把后来的崩溃误判成用户退出。壳在据此退出时会删除该标记。
旧的 `updates/pending-swap.json` 会被启动清理，但不再触发换包。

## 测试

- `tests/test_update_manifest.py`：契约字段、平台/后缀、内容寻址 URL、300 MB 阈值、日期格式、非法输入与命令行。
- `tests/test_update_check.py`：版本比较、通道链、beta 转正、跨通道拒绝、
  平台选择、离线/异常容错、缓存。

任何格式变更都要同步 `0ma-release` 的契约与校验器；改动前先用 `0ma-release` 的校验器双向验证一次（本仓库生成的清单要过它，线上清单要过本仓库的 `validate`）。
