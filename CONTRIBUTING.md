# 贡献指南

感谢你愿意改进 PlugScribe。这个项目首先是一个可靠的录音导入与转录工具，任何改动都应保护用户原始录音和本地数据。

## 开始之前

- 使用 Python 3.11+ 与 Node.js 20+。
- 音频处理需要 FFmpeg；本机 Whisper 需要 `whisper-cli` 与 GGML 模型。
- 不要在 issue、测试、截图或提交中加入真实录音、API Key、Token、Cookie、个人路径或内网地址。

## 开发环境

```bash
python3 -m pip install -e .
python3 -m unittest discover -s tests -v

cd frontend
npm ci
npm run lint
npm run build
```

只改后端时至少运行相关测试；改前端时同时运行 lint 与生产构建。新增行为应有对应测试，修复缺陷应优先补一个能复现问题的回归测试。

## 设计约束

- 设备原件只读：不得新增删除、移动、重命名设备文件的入口或后台清理逻辑。
- 导入完成必须以内容哈希校验为准；不能用“复制完成”代替“内容一致”。
- 云端失败不能破坏本地副本、已有转录或任务状态。
- API Key 只从钥匙串或受限本地文件读取，不写入配置、日志、快照或仓库。
- 输出保持普通文件优先，不把用户内容锁进专有服务。
- 新依赖必须说明用途与许可证，并更新 `THIRD_PARTY_NOTICES.md`。

## 提交与 Pull Request

1. 从 `main` 新建分支，名称建议 `fix/...`、`feat/...` 或 `docs/...`。
2. 一个 PR 聚焦一个问题，避免混入无关格式化或重构。
3. 说明改动、验证方式、用户可见影响和回滚方式。
4. 界面改动附截图；涉及导入、转录或更新流程时说明失败路径。
5. 保持提交信息可读，例如 `fix: reject half-written device files`。

提交即表示你同意以 [Apache License 2.0](LICENSE) 授权你的贡献，并同意遵守 [行为准则](CODE_OF_CONDUCT.md)。

## 版本与发布

版本遵循 [SemVer 2.0](docs/VERSIONING.md)。不要自行创建发布 tag、修改已发布 tag 或手动改安装包版本；发布由维护者按 `docs/product/` 中的门槛执行。

## 安全问题

不要为安全漏洞开公开 issue。请按 [SECURITY.md](SECURITY.md) 私下报告。

## GitHub PR 与 CI

- GitHub Actions 的 `CI` 现在只支持手动触发（`workflow_dispatch`），不再随 push / PR 自动运行：Actions → CI → Run workflow，或 `gh workflow run CI`。合并前请在本地运行测试、lint 与 build。
- GitHub 只是镜像仓库：PR 合并到 GitHub `main` 后，内网的定时同步会把 GitHub main 合回 Forgejo 主仓库，再由 push mirror 镜像回来。
- 请不要在 PR 里修改 `.woodpecker/`、发布脚本或 GitHub Actions workflow；这类改动需要维护者另行审查。
