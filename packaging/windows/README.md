# Windows beta.3 packaging

Build only on a Windows x64 runner (PowerShell 5+, Python 3.11+, Node.js/npm,
PyInstaller, .NET 8 SDK, and Inno Setup). The runner must have the locked
Python/npm dependencies available and must receive `third_party/ffmpeg/ffmpeg.exe`,
`ffprobe.exe`, `LICENSES.txt`, plus the official x64 offline WebView2 Runtime
installer at `third_party/webview2/MicrosoftEdgeWebView2RuntimeInstallerX64.exe`.
The script does not
download these files. Run `./packaging/windows/build.ps1`; it runs the frontend
`npm ci`/build, creates the backend one-dir bundle, publishes the self-contained
win-x64 shell, builds `PlugScribe-<version>-windows-x64.exe`, and performs the
offline audit.

The build also runs `PlugScribeMCP.spec` and places the console-mode stdio
entrypoint at `backend/mcp/PlugScribeMCP.exe` beside the main backend. The in-app
MCP settings page uses that path in its generated client configuration.

## Windows 真机验收

On a clean Windows 10 LTSC x64 test machine with no Python, Node, or FFmpeg,
install the unsigned beta installer. Verify the offline WebView2 Runtime path, the
native window and tray lifecycle, MiniMax/STT Hub credential persistence, USB
recording import/deduplication, short and long remote transcription, playback
after eject, and upgrade preservation of recordings and credentials. Search the
installed package and user-facing settings for Whisper/CUDA terms. Keep package
and user data separate: `%LOCALAPPDATA%\PlugScribe` and Documents data must
survive uninstall and upgrade. Do not tag or publish until all gates pass.

Woodpecker runs `prepare_dependencies.ps1` first. It reads
`%PLUGSCRIBE_WORK_ROOT%\cache\build-deps` (default `%USERPROFILE%\plugscribe-work\cache\build-deps`;
or `PLUGSCRIBE_BUILD_DEPS`), verifies `dependency_manifest.json`, and stages only
verified dependencies. Push, manual, and tag jobs create a local candidate installer,
hash, and audit report; they never publish or create a source archive.
