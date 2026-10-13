# 更新清单（Update Manifest）

本文件定义 PlugScribe 桌面客户端读取的更新源格式，以及发布流水线如何产出它。这是"官方分发成熟：官方页 + 应用内更新入口（自持）"的工作，不依赖仓库开源。

## 边界

- 更新源由官方自持（`0ma.ai` 路径，可落在对象存储上），**不以 GitHub 作为客户端更新入口**。
- 只有下载地址、版本号和校验信息；清单本身不含源码，也不要求开放仓库。
- 载荷防篡改先用 SHA-256；`signature` 字段保留给 Ed25519 更新签名，密钥由维护者本地生成，私钥不进仓库。

## 格式

`plugscribe.update-manifest/1`：

```json
{
  "schema": "plugscribe.update-manifest/1",
  "channel": "beta",
  "version": "0.1.0-beta.6",
  "build": 6,
  "published_at": "2026-10-13T18:00:00+00:00",
  "notes": null,
  "entries": [
    {
      "platform": "macos",
      "arch": "arm64",
      "min_os": "13.0",
      "url": "https://0ma.ai/plugscribe/downloads/0.1.0-beta.6/PlugScribe-unsigned-arm64.dmg",
      "size": 50055705,
      "sha256": "60374d82…",
      "signature": null
    }
  ],
  "signature": null
}
```

字段约定：

- `build`：客户端比较用的单调整数。`0.1.0-beta.6` 推导为 `6`，正式版为 `0`；可显式覆盖。展示用 `version`，比较只用 `build`。
- `channel`：`beta` / `stable`，由版本后缀推导。
- `entries[].platform`：`macos`（`arm64` / `x86_64`）或 `windows`（`x64`）。
- `entries[].url`：必须是 `https://` 的直链，指向本版安装包。
- `entries[].size` / `sha256`：安装包精确字节数与 SHA-256，客户端下载后校验，失败则不更新。
- `signature`：预留的 Ed25519 签名（清单级与条目级），当前为 `null`。

## 产出方式

工具：`packaging/release/update_manifest.py`（仅标准库）。

发布作业各自产出自己平台的**片段**（只描述本次构建的产物）：

```sh
python packaging/release/update_manifest.py render \
  --version 0.1.0-beta.6 \
  --base-url https://0ma.ai/plugscribe/downloads/0.1.0-beta.6 \
  --artifact platform=macos,arch=arm64,file=…/PlugScribe-unsigned-arm64.dmg,min_os=13.0 \
  --artifact platform=macos,arch=x86_64,file=…/PlugScribe-unsigned-x86_64.dmg,min_os=13.0 \
  --output update-manifest-macos.json
```

- macOS 流水线（`packaging/macos/ci.sh`）产出 `update-manifest-macos.json`。
- Windows 流水线（`packaging/windows/ci.ps1`）产出 `update-manifest-windows.json`。
- 下载基址可用 `PLUGSCRIBE_UPDATE_BASE_URL` 覆盖，默认 `https://0ma.ai/plugscribe/downloads/<version>`。

发布时把两个片段合成对外清单：

```sh
python packaging/release/update_manifest.py merge \
  --input update-manifest-macos.json --input update-manifest-windows.json \
  --output manifest.json
python packaging/release/update_manifest.py validate manifest.json
```

`merge` 要求片段版本与通道一致，按 `platform/arch` 去重，同一目标 SHA-256 冲突即失败。合并后的 `manifest.json` 上传到自持下载入口；后续把下载基址换到对象存储时，重新生成即可。

## 客户端行为（后续步骤）

1. 读取清单，比较 `build` 与本地 `release_version`。
2. 有新版时在"关于"页展示版本与更新说明，提供下载按钮。
3. 下载后校验 `size` 与 `sha256`（接入签名后加 `signature`），校验失败保持当前版本可用。
4. Windows 交给 Inno Setup 安装器覆盖安装并退出；macOS 打开 DMG 提示拖拽替换。两者都不触碰用户数据目录。

## 测试

`tests/test_update_manifest.py` 覆盖推导、渲染、校验、合并与命令行。任何字段语义变化都要同步更新 schema 文档与本清单。
