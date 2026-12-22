## 本地与跨端访问配置（`http://plugscribe.internal`）

`http://plugscribe.internal` 是逻辑占位域名，**永不在公网 DNS 注册**。为了让 Obsidian、Notion、浏览器或手机点击该永久链接时能无缝跳转到本机或局域网（如 Tailscale）运行的 PlugScribe 实例，需在客户端配置本地请求拦截与重写规则。

> 以下示例默认本机端口为 `8765`；若部署在 NAS 或通过 Tailscale 跨设备访问，请将目标地址 `127.0.0.1:8765` 替换为对应的内网 IP 或 Tailscale IP（如 `100.x.y.z:8765`）。

---

### 一、 桌面端浏览器扩展（推荐：零系统代理侵入）

适用于日常在桌面浏览器中打开链接，无需接管全局系统流量。

#### 1. Redirector（Chrome / Edge / Firefox）
安装 [Redirector](https://github.com/einaregilsson/Redirector) 扩展后，新增一条规则（或直接导入以下 JSON）：

* **Description**: `PlugScribe Permalink`
* **Example URL**: `http://plugscribe.internal/v/v_7Q2M9X4TKA/r/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`
* **Include pattern**: `^http://plugscribe\.internal/(.*)$`
* **Redirect to**: `http://127.0.0.1:8765/$1`
* **Pattern type**: `Regular Expression`
* **Apply to**: `Main window (address bar)`

<details>
<summary>点击展开 Redirector 一键导入 JSON</summary>

```json
{
  "createdBy": "Redirector v3.5.3",
  "createdAt": "2026-12-23T00:00:00.000Z",
  "redirects": [
    {
      "description": "PlugScribe Permalink",
      "exampleUrl": "http://plugscribe.internal/v/v_7Q2M9X4TKA/r/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "exampleResult": "http://127.0.0.1:8765/v/v_7Q2M9X4TKA/r/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "error": null,
      "includePattern": "^http://plugscribe\\.internal/(.*)$",
      "excludePattern": "",
      "patternDesc": "Route plugscribe.internal to local PlugScribe instance",
      "redirectUrl": "http://127.0.0.1:8765/$1",
      "patternType": "R",
      "processMatches": "noProcessing",
      "disabled": false,
      "grouped": false,
      "appliesTo": [
        "main_frame"
      ]
    }
  ]
}
```
</details>

#### 2. Header Editor（Chrome / Edge / Firefox）
安装 [Header Editor](https://github.com/FirefoxBar/HeaderEditor) 后，新建规则：

* **规则名称**: `PlugScribe Permalink`
* **规则类型**: `重定向请求（Redirect request）`
* **匹配类型**: `正则表达式（Regular Expression）`
* **匹配规则**: `^http://plugscribe\.internal/(.*)$`
* **执行类型**: `常规（Normal）`
* **重定向至**: `http://127.0.0.1:8765/$1`

---

### 二、 系统级代理 / 移动端（全局生效，支持 App 内直接点击）

当你在 **Obsidian 桌面端/移动端** 直接点击链接，或在第三方客户端调用链接时，请求可能绕过浏览器插件。通过系统代理软件接管可实现全系统无缝跳转。

> **关键原理**：必须同时配置 **`[Host]` 假 IP 占位** 与 **`URL Rewrite` 重写**。因为系统代理在收到 HTTP 请求前，部分客户端（如 iOS 系统 WebView）会先校验域名是否可解析，配置 `127.0.0.1` 占位可防止直接报 DNS 失败。

#### 1. Surge（macOS / iOS）
在当前使用的 `.conf` 配置文件中补充以下两段：

```ini
[Host]
# 为虚拟域名提供 DNS 占位，防止系统层直接拦截 NXDOMAIN
plugscribe.internal = 127.0.0.1

[URL Rewrite]
# 302 重定向至真实实例地址（跨设备请替换为 Tailscale/局域网 IP）
^http://plugscribe\.internal/(.*) http://127.0.0.1:8765/$1 302
```

#### 2. Quantumult X（iOS / macOS）
在配置文件的对应区块中添加：

```ini
[host]
plugscribe.internal = 127.0.0.1

[rewrite_local]
^http://plugscribe\.internal/(.*) url 302 http://127.0.0.1:8765/$1
```

#### 3. Clash Verge / Mihomo（macOS / Windows / Android）
Mihomo 内核原生不支持直接改写非标准端口的 URL 路径，推荐以下两种方案之一：

* **方案 A（推荐）：配合本机 `hosts` + 反向代理（如 Caddy / Nginx）监听 80 端口**
  1. 系统 `hosts` 添加：`127.0.0.1 plugscribe.internal`
  2. 本机 Caddy 配置一行反向代理：
     ```caddyfile
     http://plugscribe.internal {
         reverse_proxy 127.0.0.1:8765
     }
     ```
  3. Clash 规则确保内网直连（若当前规则会把该域名送进代理，可添加下面这条）：
     ```yaml
     rules:
       - DOMAIN,plugscribe.internal,DIRECT
     ```
* **方案 B：使用 Clash 覆写脚本（Script / Sub-Store）或搭配浏览器 Redirector 扩展**（若仅在电脑浏览器打开，直接用第一节的 Redirector 最省事，无需改动 Clash 配置）。

---

### 三、 连通性测试

配置完成后，在浏览器地址栏打开一条带 `/v/` 的永久链接：应看到 `302` 跳到 `/#recording=...` 并打开工作台；打开 `http://plugscribe.internal` 应看到工作台页面。

`curl` 不走浏览器扩展。仅配置了 Redirector 时，终端里 `curl -I "http://plugscribe.internal"` 解析失败是正常的；若使用 Surge / Clash 等系统级改写或 hosts + 反向代理，可在终端验证：

```bash
curl -I "http://plugscribe.internal"
```

若返回 `HTTP/1.1 200 OK`（工作台根地址），或 `302 Found`（带 `/v/` 的链接，Location 指向 `/#recording=...`），说明全链路已打通。
