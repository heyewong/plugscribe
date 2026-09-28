# PlugScribe Windows 原生壳

这是仅包含源代码的 WinForms 壳（`.NET 8`），不包含打包脚本。运行时目录需要与壳同级放置 `backend/PlugScribeBackend.exe` 和 `assets/PlugScribe.ico`。

真机步骤：在 Windows 安装 .NET 8 SDK 与 WebView2 Runtime。安装布局应为 `{安装根目录}/shell/PlugScribe.Shell.exe`、`{安装根目录}/backend/PlugScribeBackend.exe`；图标位于 shell 输出的 `assets/PlugScribe.ico`。在本目录执行 `dotnet restore`、`dotnet run` 时，后端需放在本目录的父目录 `backend/` 下。壳会随机选择 loopback 端口、生成一次性令牌，并启动后端。若后端无法启动或健康检查超时，壳会显示错误并退出，不会打开失效地址。关闭窗口仅隐藏到托盘；从托盘退出会先请求后端优雅退出，活动任务时提供“停止并退出 / 后台运行 / 取消”三选项。
