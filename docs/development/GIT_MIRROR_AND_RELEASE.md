# 仓库镜像、反向同步与发版窗口的最佳实践

本文记录 Forgejo ⇄ GitHub 拓扑下最容易踩的两个坑：**10 分钟反向同步窗口内的双向写冲突**，
以及 **Push Mirror 自动同步 tag 带来的「空壳发布」窗口**。

## 当前拓扑（速查）

- **Forgejo `huanghe/plugscribe` 是唯一主仓库**。GitHub `heyewong/plugscribe` 是它的单向
  push mirror：`sync_on_commit=true`、`interval=10m`、`branch_filter=main`。
- 本地开发只推 **Forgejo**（`git push forgejo main`），不要双推。
- GitHub 仍接受 PR：GitHub Actions 的 `CI` 对 PR 跑单测与前端 lint/build。
- CI 的 GitHub 凭据是只限 `heyewong/plugscribe` 的 fine-grained PAT
  `plugscribe-ci-release-mirror-20261220`（Contents 与 Workflows: Read and write，
  Metadata: Read-only，过期 2027-12-19）；它同时用在 Forgejo push mirror 的
  remote_password 和 Woodpecker 的 `github_release_token` secret。旧的可写全账号
  OAuth token 不再用于 CI。到期前换新 token 并同时更新这两处。
- 反向同步是 Woodpecker repo 4 的 cron `github-main-sync`（`*/10 * * * *`），执行
  `.woodpecker/sync-github-main.yml`（`event: [cron, manual]`）：fetch GitHub main →
  GitHub 领先则 fast-forward Forgejo main → 双方都动则 merge（冲突会让它失败，人工处理）
  → 推回 Forgejo main → push mirror 再镜像回 GitHub（no-op）。
- 想立刻同步、不等 cron：在 Woodpecker 的 **Run pipeline** 对话框里**只选
  `sync-github-main`**（或 `woodpecker-cli pipeline create 4 --branch main --workflow sync-github-main`）。
  `macos-test-and-package` / `windows-test-and-package` 也接受 manual，所以别选错 ——
  只选 `sync-github-main` 就不会触发打包。

## 风险 1：10 分钟 Cron 窗口内的「双向写冲突」

### 场景

1. 10:01 你在 GitHub 网页合了一个 PR → GitHub main 变成 Commit A；下一次 cron 在 10:10，
   这 9 分钟内 Forgejo 还没把 A 拉回来。
2. 10:03 你不知道刚合过 PR，在本地基于 Forgejo main 提交了 Commit B，并
   `git push forgejo main`。
3. Forgejo 的 `sync_on_commit` 立刻触发 push mirror 把 B 推 GitHub：GitHub 上有 A
   （不在 B 的历史里）→ **non-fast-forward 被拒**（push mirror 只记下 `last_error`，
   不会损坏数据）。到 10:10 cron 把 GitHub main 合并进 Forgejo main 才会解开；如果
   A 和 B 改了同一行，还会产生合并冲突，cron 失败，得人工解决。

### 最佳实践

- **在 GitHub 网页合完 PR 之后**：马上去 Woodpecker 手动运行 `sync-github-main`（只选
  这一个 workflow），等 Forgejo main 的 sha 变成 GitHub main 的 sha；或者等 ≤10 分钟
  再往 Forgejo 推代码。
- 推之前看一眼两边 main：
  `git ls-remote forgejo refs/heads/main` 与 `git ls-remote origin refs/heads/main`；
  如果 GitHub 的 sha 不在 `git log main` 里 → 先同步。
- 已经冲突时：在 Forgejo main 上 `git fetch origin main && git merge origin/main`，
  解决冲突、提交、推回 Forgejo —— **不要强推 GitHub**。
- 想更快可以调密 cron（别低于 1 分钟），或者以后接个 Cloudflare Worker / 隧道接收
  GitHub webhook 自动触发同步。个人/小团队 **10 分钟 cron + manual 兜底** 已够用，
  不必过度设计。

## 风险 2：Push Mirror 会同步 Tag —— 「空壳发布」窗口

### 已核实的行为（Forgejo 15.0.10 源码）

`services/mirror/mirror_push.go` 的 `addRemotePushRefSpecs()` 即使设置了
`branch_filter`，仍会无条件追加：

```text
+refs/tags/*:refs/tags/*
```

也就是说：

- `branch_filter=main` 只限制**分支**（只镜像 main）；该版本没有 `sync_tags` 之类的
  独立开关。
- **标签全部会同步**：你在 Forgejo 上 `git push v0.1.3`，push mirror 会立即把该 tag
  推到 GitHub —— 此时 Woodpecker 的 tag 构建（`macos-test-and-package` →
  `windows-test-and-package` → `release`）还没跑完，GitHub 上有 tag、还没有 Release。
- 另外该版本 push mirror 的 push 带 `Force + Mirror`，会修剪 GitHub 上 Forgejo 没有的
  分支（我们第一次同步时，GitHub-only 的 dependabot 分支就被清了）。**GitHub 只当
  镜像看，不要把它当第二主仓库写。**

### 最佳实践（现在的做法）

- **Tag 只推 Forgejo**（`git push forgejo vX.Y.Z`），不要另外推 GitHub；mirror 会带过去。
- **`release.yml` 在资产齐备前不创建可见的 GitHub Release**：
  - `packaging/release/publish_release.py` 先创建 **draft** GitHub Release →
    上传 3 个安装包 + `SHA256SUMS.txt` → 逐项校验（大小、SHA-256、资产集合）→
    最后 `PATCH draft=false` 才发布。
  - 于是「GitHub 有 tag 但还没 Release」是一个可见但**没有空壳 Release** 的窗口
    （GitHub 不会因为 tag 自动建 Release）。
  - Forgejo Release 是构建记录，允许短暂只有部分资产。
- **不要在自己的脚本里对 tag 自动建 Release**，也不要在 Forgejo 之外提前建 GitHub
  Release。
- 以后升级 Forgejo、或改 push mirror 配置时：重新确认 `addRemotePushRefSpecs` 是否
  仍然追加 tags refspec；若新版本提供了独立 `sync_tags` 开关，可关掉 tag 同步并让
  `release.yml` 在最后一步再推 tag。

## 附：两个可直接照做的操作清单

### 合完 GitHub PR 之后

1. Woodpecker → repo `huanghe/plugscribe` → Run pipeline → **只选** `sync-github-main`。
   （CLI：`woodpecker-cli --server … --token … pipeline create 4 --branch main --workflow sync-github-main`）
2. 等它成功；`git ls-remote forgejo refs/heads/main` 的 sha 应等于 GitHub main。
3. 然后再在本地开始新的改动。

### 打 tag 发版

1. `git tag vX.Y.Z <commit>` → `git push forgejo vX.Y.Z`（不要推 GitHub）。
2. Woodpecker tag 流水线：`macos-test-and-package` + `windows-test-and-package` →
   成功后 `release` 聚合。
3. `release` 把 GitHub Release 以 draft 建立 → 上传 4 个资产 → 校验 → publish →
   确认 GitHub 与 Forgejo 的 4 个资产一致 → 再让 0ma-release promote。
