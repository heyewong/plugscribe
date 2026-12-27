using System.Diagnostics;
using System.Net;
using System.Net.Http.Json;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.Web.WebView2.WinForms;

namespace PlugScribe.Shell;

internal static class Program
{
    [STAThread]
    static void Main()
    {
        using var mutex = new Mutex(true, "Local\\PlugScribe.Windows.Shell", out var owner);
        if (!owner) { try { using var signal = EventWaitHandle.OpenExisting("Local\\PlugScribe.Windows.Shell.Activate"); signal.Set(); } catch { } return; }
        using var activation = new EventWaitHandle(false, EventResetMode.AutoReset, "Local\\PlugScribe.Windows.Shell.Activate");
        ApplicationConfiguration.Initialize();
        Application.Run(new ShellForm(activation, mutex));
    }
}

internal sealed class ShellForm : Form
{
    readonly EventWaitHandle activation; readonly Mutex mutex; readonly NotifyIcon tray = new();
    readonly WebView2 web = new(); readonly HttpClient http = new();
    readonly string token = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
    Process? backend; bool closing; int port; string? lastLaunchError;
    readonly System.Windows.Forms.Timer languageTimer = new() { Interval = 1000 };
    ContextMenuStrip? trayMenu; ToolStripMenuItem? trayOpen; ToolStripMenuItem? trayQuit;
    Icon? trayStateIcon; string trayState = ""; string localTrayState = "";
    bool english;
    string OpenText => english ? "Open Library" : "打开录音库";
    string QuitText => english ? "Quit PlugScribe" : "退出 PlugScribe";
    string BaseUrl => $"http://127.0.0.1:{port}";
    public ShellForm(EventWaitHandle activation, Mutex mutex)
    {
        this.activation = activation; this.mutex = mutex;
        english = TryUsesEnglish(out var initialEnglish) && initialEnglish;
        Text = "PlugScribe"; Width = 1200; Height = 800; StartPosition = FormStartPosition.CenterScreen;
        var iconPath = Path.Combine(AppContext.BaseDirectory, "assets", "PlugScribe.ico");
        if (File.Exists(iconPath)) Icon = new Icon(iconPath);
        web.Dock = DockStyle.Fill; Controls.Add(web);
        // The window icon stays the fallback: a missing or unreadable state icon
        // must never keep the shell from reaching the tray.
        tray.Icon = Icon ?? SystemIcons.Application; tray.Text = "PlugScribe"; tray.Visible = true;
        localTrayState = "starting";
        SetTrayState("starting");
        trayMenu = new ContextMenuStrip();
        trayOpen = new ToolStripMenuItem(OpenText, null, (_, _) => ShowWindow());
        trayQuit = new ToolStripMenuItem(QuitText, null, async (_, _) => await ExitAsync());
        trayMenu.Items.Add(trayOpen); trayMenu.Items.Add(new ToolStripSeparator()); trayMenu.Items.Add(trayQuit);
        tray.ContextMenuStrip = trayMenu; tray.DoubleClick += (_, _) => ShowWindow();
        languageTimer.Tick += (_, _) =>
        {
            if (closing || !TryUsesEnglish(out var current) || current == english) return;
            english = current;
            if (trayOpen is not null) trayOpen.Text = OpenText;
            if (trayQuit is not null) trayQuit.Text = QuitText;
        };
        languageTimer.Start();
        Shown += async (_, _) => await StartAsync(); FormClosing += OnClosing;
        _ = Task.Run(() => { while (!closing) { if (activation.WaitOne(500) && !closing) BeginInvoke((Action)ShowWindow); } });
    }
    void ShowWindow() { Show(); WindowState = FormWindowState.Normal; Activate(); }
    // Tray state icons live in assets\tray next to the shell executable. The
    // icon instance is owned by this form so it can be disposed when the state
    // changes; NotifyIcon does not take ownership of the icon it is given.
    static Icon? LoadTrayIcon(string state)
    {
        try
        {
            var path = Path.Combine(AppContext.BaseDirectory, "assets", "tray", state + ".ico");
            return File.Exists(path) ? new Icon(path) : null;
        }
        catch { return null; }
    }
    string TrayTooltip(string state)
    {
        var text = state switch
        {
            "starting" => english ? "Starting" : "正在启动",
            "idle" => english ? "Idle" : "空闲",
            "processing" => english ? "Processing" : "处理中",
            "disconnected" => english ? "Disconnected" : "连接中断",
            "stopped" => english ? "Stopped" : "已停止",
            "restarting" => english ? "Restarting service" : "正在重启服务",
            "quitting" => english ? "Quitting" : "正在退出",
            "startup_failed" => english ? "Startup failed" : "启动失败",
            "gave_up" => english ? "Stopped (auto-restart gave up)" : "已停止（自动重启已放弃）",
            _ => "PlugScribe",
        };
        // NotifyIcon.Text is capped at 63 characters by the shell.
        return text.Length <= 63 ? text : text[..63];
    }
    // Must run on the UI thread: NotifyIcon and Icon disposal are not
    // thread safe.
    void SetTrayState(string state)
    {
        if (closing || IsDisposed) return;
        if (state == trayState) return;
        var next = LoadTrayIcon(state);
        if (next is null) return;
        trayState = state;
        var previous = trayStateIcon;
        trayStateIcon = next;
        tray.Icon = next;
        previous?.Dispose();
        tray.Text = TrayTooltip(state);
    }
    // Mirrors the macOS menu bar: the service reports whether work is running,
    // the shell reports its own lifecycle, and the shell lifecycle wins.
    async Task PollTrayStateAsync()
    {
        while (!closing)
        {
            var observed = "stopped";
            if (backend is { HasExited: false })
            {
                try
                {
                    var response = await http.GetAsync(BaseUrl + "/api/status");
                    if (!response.IsSuccessStatusCode) observed = "disconnected";
                    else
                    {
                        var body = await response.Content.ReadFromJsonAsync<JsonElement>();
                        var active = 0;
                        if (body.ValueKind == JsonValueKind.Object && body.TryGetProperty("summary", out var summary)
                            && summary.ValueKind == JsonValueKind.Object && summary.TryGetProperty("active", out var value)
                            && value.TryGetInt32(out var count)) active = count;
                        observed = active > 0 ? "processing" : "idle";
                    }
                }
                catch { observed = "disconnected"; }
            }
            var state = localTrayState.Length > 0 ? localTrayState : observed;
            OnUi(() => SetTrayState(state));
            try { await Task.Delay(2000); } catch { break; }
        }
    }
    static int FreePort() { using var l = new TcpListener(IPAddress.Loopback, 0); l.Start(); return ((IPEndPoint)l.LocalEndpoint).Port; }
    static string SupportDirectory() { var d = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "PlugScribe"); Directory.CreateDirectory(d); return d; }
    static string ConfigPath() => Path.Combine(SupportDirectory(), "config.json");
    static bool TryUsesEnglish(out bool value)
    {
        value = false;
        try
        {
            using var stream = new FileStream(ConfigPath(), FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            using var document = JsonDocument.Parse(stream);
            if (!document.RootElement.TryGetProperty("ui_language", out var language) || language.ValueKind != JsonValueKind.String) return false;
            var text = language.GetString();
            if (text is null) return false;
            value = text.StartsWith("en", StringComparison.OrdinalIgnoreCase);
            return true;
        }
        catch { return false; }
    }
    static string UserExitMarker() => Path.Combine(SupportDirectory(), "user-exit.json");
    async Task<bool> LaunchBackend()
    {
        port = FreePort();
        var shellDirectory = new DirectoryInfo(Path.TrimEndingDirectorySeparator(AppContext.BaseDirectory));
        var installRoot = shellDirectory.Parent?.FullName ?? shellDirectory.FullName;
        var exe = Path.Combine(installRoot, "backend", "PlugScribeBackend.exe");
        lastLaunchError = null;
        try
        {
            backend = Process.Start(new ProcessStartInfo(exe, $"--config \"{ConfigPath()}\" --port {port} --auth-token {token}") { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = installRoot, Environment = { ["PLUGSCRIBE_DESKTOP_EXE"] = Application.ExecutablePath } });
            if (backend is null) return false;
        }
        catch (Exception error) { lastLaunchError = error.Message; return false; }
        if (!http.DefaultRequestHeaders.Contains("X-PlugScribe-Token")) http.DefaultRequestHeaders.Add("X-PlugScribe-Token", token);
        for (var i = 0; i < 300; i++)
        {
            try { if ((await http.GetAsync(BaseUrl + "/api/runtime")).IsSuccessStatusCode) return true; }
            catch { }
            if (backend?.HasExited == true) return false;
            await Task.Delay(100);
        }
        return false;
    }
    void StopBackend()
    {
        try { if (backend is { HasExited: false }) backend.Kill(entireProcessTree: true); } catch { }
    }
    void Shutdown() { if (closing) return; closing = true; tray.Visible = false; Close(); }
    void OnUi(Action action)
    {
        if (closing || IsDisposed) return;
        try { BeginInvoke(action); } catch (ObjectDisposedException) { } catch (InvalidOperationException) { }
    }
    // The shell owns what a backend exit means: an explicit user exit ends the
    // app, an in-place update leaves a swap marker and ends the app, and anything
    // else is treated as a crash the shell retries.
    void WatchBackend()
    {
        var current = backend;
        if (current is null) return;
        current.WaitForExit();
        if (closing) return;
        var marker = UserExitMarker();
        if (File.Exists(marker))
        {
            try { File.Delete(marker); } catch { }
            OnUi(Shutdown);
            return;
        }
        for (var attempt = 1; attempt <= 5 && !closing; attempt++)
        {
            Thread.Sleep(Math.Min(2000 * attempt, 10000));
            if (closing) return;
            if (!LaunchBackend().GetAwaiter().GetResult()) continue;
            localTrayState = "";
            OnUi(() => { if (!closing) web.Source = new Uri(BaseUrl + "/"); });
            _ = Task.Run(WatchBackend);
            return;
        }
        localTrayState = "gave_up";
        OnUi(() => SetTrayState("gave_up"));
    }
    async Task StartAsync()
    {
        if (!await LaunchBackend())
        {
            var detail = lastLaunchError is null
                ? (english ? "The PlugScribe backend did not become ready in time. Check backend\\PlugScribeBackend.exe and the configuration file." : "PlugScribe 后端未能在规定时间内就绪。请检查 backend\\PlugScribeBackend.exe 和配置文件。")
                : (english ? $"Could not start the PlugScribe backend:\n{lastLaunchError}" : $"无法启动 PlugScribe 后端：\n{lastLaunchError}");
            StopBackend();
            localTrayState = "startup_failed";
            SetTrayState("startup_failed");
            MessageBox.Show(detail, "PlugScribe", MessageBoxButtons.OK, MessageBoxIcon.Error);
            Shutdown();
            return;
        }
        try
        {
            await web.EnsureCoreWebView2Async();
            web.CoreWebView2.NavigationStarting += (_, navigation) =>
            {
                if (!Uri.TryCreate(navigation.Uri, UriKind.Absolute, out var destination)) { navigation.Cancel = true; return; }
                if (destination.Scheme == "http" && destination.Host == "127.0.0.1" && destination.Port == port) return;
                navigation.Cancel = true;
                if (destination.Scheme is "https" or "http")
                    Process.Start(new ProcessStartInfo(destination.AbsoluteUri) { UseShellExecute = true });
            };
            web.Source = new Uri(BaseUrl + "/");
        }
        catch (Exception error)
        {
            localTrayState = "startup_failed";
            SetTrayState("startup_failed");
            MessageBox.Show(english ? $"Could not initialize the built-in browser:\n{error.Message}" : $"无法初始化内置浏览器：\n{error.Message}", "PlugScribe", MessageBoxButtons.OK, MessageBoxIcon.Error);
            StopBackend();
            Shutdown();
            return;
        }
        localTrayState = "";
        _ = PollTrayStateAsync();
        _ = Task.Run(WatchBackend);
    }
    void OnClosing(object? sender, FormClosingEventArgs e) { if (closing) return; e.Cancel = true; Hide(); }
    async Task ExitAsync()
    {
        if (closing) return;
        localTrayState = "quitting";
        SetTrayState("quitting");
        try
        {
            using var first = await http.PostAsJsonAsync(BaseUrl + "/api/lifecycle/exit", new { confirm = false });
            if ((int)first.StatusCode == 409)
            {
                var choice = MessageBox.Show(english ? "A task is still active. Stop it and quit?\nChoose No to keep running in the background." : "仍有任务活动。是否停止任务并退出？\n选择“否”将继续后台运行。", "PlugScribe", MessageBoxButtons.YesNoCancel, MessageBoxIcon.Warning);
                if (choice == DialogResult.Cancel) return;
                if (choice == DialogResult.No) { Hide(); return; }
                using var confirmed = await http.PostAsJsonAsync(BaseUrl + "/api/lifecycle/exit", new { confirm = true });
                if (!confirmed.IsSuccessStatusCode) return;
            }
        }
        catch { }
        closing = true; tray.Visible = false;
        if (backend is { HasExited: false }) { if (!backend.WaitForExit(8000)) StopBackend(); }
        Close();
    }
    protected override void Dispose(bool disposing) { if (disposing) { closing = true; languageTimer.Stop(); languageTimer.Dispose(); trayMenu?.Dispose(); trayStateIcon?.Dispose(); tray.Dispose(); web.Dispose(); http.Dispose(); activation.Dispose(); mutex.ReleaseMutex(); mutex.Dispose(); } base.Dispose(disposing); }
}
