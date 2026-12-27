# 版本规范

PlugScribe 使用 [Semantic Versioning 2.0.0](https://semver.org/lang/zh-CN/)。

## 版本格式

```text
vMAJOR.MINOR.PATCH[-PRERELEASE][+BUILD]
```

- Git tag 带 `v` 前缀，例如 `v0.1.0-beta.11`。
- 安装包、更新清单和界面显示的版本不带 `v`，例如 `0.1.0-beta.11`。
- 预发布标识使用点分隔，例如 `beta.1`、`beta.11`、`rc.1`。
- 构建元数据（`+` 之后）可以出现在 tag 与解析器中，但不参与优先级比较，也不用于判断“是否有新版本”。

## 0.x 阶段

当前仍处于 `0.x` 公测阶段：

- `MINOR` 升级可能包含不兼容的配置或数据变更，发布说明必须写明迁移方式。
- `PATCH` 只用于向后兼容的修复。
- beta 之间按 `beta.1 < beta.2 < beta.11` 的数字顺序比较，不按字符串排序。
- 只有准备冻结公开 API 和配置格式时才进入 `1.0.0`。

## Tag 与更新通道

tag 的预发布标识同时决定更新通道：

| Tag | 清单通道 | 说明 |
| --- | --- | --- |
| `v1.1.0` | stable | 正式版 |
| `v1.1.0-beta.1` | beta | 测试版 |
| `v1.1.0-alpha.1` | alpha（未来） | 内部预览 |
| `v1.1.0-dev.1` | dev（未来） | 开发构建 |

清单路径为 `/meta/plugscribe/<channel>/desktop/latest.json`（旧客户端使用的
`/plugscribe/<channel>/...` 兼容别名继续保留）。客户端的通道链按稳定度排列：
`stable` 只读 stable；`beta` 读 stable + beta；未来 `alpha` 读
stable + beta + alpha。候选版本必须严格高于当前版本，按 SemVer 优先级取最高者。

因此 `1.1.0-beta.1` 会收到更高的 `1.1.0` 并自动转正；转正后本地通道切到
stable，不会被更高的 beta 再次拉回。新增通道只需增加 tag 与清单路径，
客户端不需要按通道名写分支。

### 公开通道

当前只公开两条通道：

| 通道 | 默认 | 面向对象 | 说明 |
| --- | --- | --- | --- |
| `stable` | 是 | 普通用户 | 下载页主入口，只接收正式版 |
| `beta` | 否 | 早期用户、真机验收 | 在关于页手动切换，先收到新功能 |

`alpha` / `dev` 只保留代码中的通道链，不公开清单、不在界面暴露、不进入下载页。
只有在出现持续维护者或明确的 nightly 使用者后才启用。

### 发布节奏

- 新功能先发 `X.Y.Z-beta.N`，至少完成一轮 CI、打包与真机走查后再 promote 同核心版本的
  `X.Y.Z` stable。
- beta 观察期建议 48 小时到 3–7 天；没有 P0/P1 问题、更新链路可用后才转正。
- 只有紧急修复可以跳过完整 beta 观察期直接发 stable patch，但仍必须通过 CI 和最小真机验证。
- 已发布 `X.Y.Z` stable 后，下一个预发布必须高于它：使用 `X.Y.(Z+1)-beta.N` 或
  `X.(Y+1).0-beta.N`。不要在 stable 之后补发同一核心版本的更低 beta。

### 未签名阶段

代码签名不是更新通道。当前所有公开构建都是“社区未签名构建”，`stable` 表示代码与验收
成熟度，不表示操作系统已信任发布者。

- 安装包继续通过系统安装向导打开，不做未签名静默替换。
- README、下载页和 Release 只用一句简短说明“安装包未签名，系统可能提示确认”。
- 更新清单继续使用 Ed25519 签名与 SHA-256 校验。
- 将来取得 Apple / Windows 代码签名证书后，仍在同一通道发布签名包，不新增通道，
  也不要求用户重装。

## 唯一版本来源

发布版本的唯一来源是 Git tag。构建脚本不写死版本号：

1. 显式传入 `--version` 或 `PLUGSCRIBE_VERSION`。
2. tag 流水线使用 `CI_COMMIT_TAG`。
3. 普通构建读取仓库中优先级最高的 SemVer tag。

没有可用 tag 时构建失败，不会用 `pyproject.toml` 里的开发基线冒充发布版本。

`pyproject.toml` 和 `plugscribe.__version__` 表示开发基线，不决定安装包版本。安装包实际版本来自 tag，并写入安装元数据、更新清单和界面。

## 一致性要求

同一个版本必须在三处一致：

- Git tag：`v0.1.0-beta.11`
- Release / 更新清单：`0.1.0-beta.11`
- 安装包文件名统一为 `PlugScribe-<version>-<platform>.<ext>`，版本前不带 `v`，例如：
  `PlugScribe-0.1.0-beta.11-macos-arm64.dmg`、
  `PlugScribe-0.1.0-beta.11-windows-x64.exe`

发布前检查：

```bash
python3 packaging/release_version.py --version 0.1.0-beta.11
python3 -m unittest tests.test_versioning tests.test_packaging_release_version tests.test_update_check -v
```

产物发布检查：

- Forgejo 与 GitHub 两个 Release 都有 `v<version>`，且资产集合一致：三份安装包加
  `SHA256SUMS.txt`，文件名、大小、SHA-256 与更新清单一致。
- GitHub 端是 Forgejo 产物的同字节镜像，不重新构建；预发布标为 prerelease。
- 任一远端缺失或字节不一致时，不得进入控制面 promote，也不得宣称版本已发布。

## 兼容性说明

- 更新检查按 SemVer 优先级比较，忽略 build metadata。
- macOS 的 `CFBundleShortVersionString` 使用 `MAJOR.MINOR.PATCH`；预发布版本把最后一个数字标识写入 `CFBundleVersion`。
- Windows 安装器直接使用完整 SemVer 字符串作为显示版本。
- 不要移动或复用已发布的 tag；需要修复时发布新的 `PATCH` 或新的预发布序号。
