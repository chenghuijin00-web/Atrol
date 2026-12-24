using System;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class ConsoleWindow : Form
{
    private WebView2 view;
    private readonly NotifyIcon tray = new NotifyIcon();
    private readonly Timer activation = new Timer { Interval = 300 };
    private readonly Label hint = new Label { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter };
    private readonly Button retry = new Button { Dock = DockStyle.Bottom, Text = "重新连接", Height = 48, Visible = false };
    private readonly ToolStripMenuItem auto = new ToolStripMenuItem("登录 Windows 后自动启动");
    private readonly int port;
    private readonly string url;
    private bool exiting, loading, initialized, notified;

    internal ConsoleWindow(System.Threading.EventWaitHandle signal, int port, bool hidden)
    {
        this.port = port;
        url = "http://127.0.0.1:" + port + "/";
        Text = "Freefall Remote";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Microsoft YaHei UI", 10);
        BackColor = Color.White;
        StartPosition = FormStartPosition.CenterScreen;
        Size = new Size(Math.Min(1360, Screen.PrimaryScreen.WorkingArea.Width),
                        Math.Min(900, Screen.PrimaryScreen.WorkingArea.Height));
        MinimumSize = new Size(650, 480);
        Controls.AddRange(new Control[] { hint, retry });
        retry.Click += async (s, e) => await Connect();
        ConfigureTray();
        activation.Tick += (s, e) => { if (signal.WaitOne(0)) Restore(); };
        activation.Start();
        Resize += (s, e) => { if (WindowState == FormWindowState.Minimized) ToTray(); };
        if (hidden) { ShowInTaskbar = false; Opacity = 0; }
        Shown += async (s, e) => {
            if (hidden) Hide();
            await Connect();
        };
    }

    private void ConfigureTray()
    {
        tray.Text = "Freefall Remote · 双击打开控制台";
        tray.Icon = Icon;
        var menu = new ContextMenuStrip();
        menu.Items.Add("打开控制台", null, (s, e) => Restore());
        menu.Items.Add("重新连接", null, async (s, e) => { Restore(false); await Connect(); });
        auto.Checked = Startup.AutoStart;
        auto.Click += (s, e) => {
            try
            {
                Startup.AutoStart = !auto.Checked;
                auto.Checked = Startup.AutoStart;
            }
            catch (Exception err) { MessageBox.Show(err.Message, Text); }
        };
        menu.Items.Add(auto);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("退出面板（保留远程服务）", null, (s, e) => { exiting = true; Close(); });
        tray.ContextMenuStrip = menu;
        tray.DoubleClick += (s, e) => Restore();
        tray.Visible = true;
    }

    private async void Restore(bool connect = true)
    {
        ShowInTaskbar = true;
        Opacity = 1;
        Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
        SetMemoryTarget(false);
        if (connect && !initialized && !retry.Visible) await Connect();
    }

    private void ToTray()
    {
        Hide();
        SetMemoryTarget(true);
        if (notified) return;
        notified = true;
        tray.ShowBalloonTip(2500, Text, "远程服务继续运行。双击托盘图标恢复，右键设置开机自启。", ToolTipIcon.Info);
    }

    private void SetMemoryTarget(bool low)
    {
        if (!initialized || view.CoreWebView2 == null) return;
        try
        {
            view.CoreWebView2.MemoryUsageTargetLevel = low
                ? CoreWebView2MemoryUsageTargetLevel.Low : CoreWebView2MemoryUsageTargetLevel.Normal;
        }
        catch (NotImplementedException) { } // 旧版 WebView2 不支持此提示。
    }

    // 只允许嵌入本机控制台，不接管浏览器登录态，不向网页暴露原生对象。
    private async Task InitBrowser()
    {
        if (initialized) return;
        var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Startup.Data, "desktop-profile"));
        if (IsDisposed || exiting || !Visible) return;
        if (view == null)
        {
            view = new WebView2 { Dock = DockStyle.Fill, Visible = false };
            Controls.Add(view);
        }
        await view.EnsureCoreWebView2Async(env);
        if (IsDisposed || exiting) return;
        var browser = view.CoreWebView2;
        browser.Settings.AreHostObjectsAllowed = false;
        browser.Settings.IsWebMessageEnabled = false;
        browser.Settings.AreDevToolsEnabled = false;
        browser.Settings.IsPasswordAutosaveEnabled = false;
        browser.Settings.UserAgent += " FreefallDesktop/1.0";
        browser.NewWindowRequested += (s, e) => e.Handled = true;
        browser.NavigationStarting += (s, e) => {
            if (!e.Uri.StartsWith(url, StringComparison.OrdinalIgnoreCase)) e.Cancel = true;
        };
        browser.NavigationCompleted += (s, e) => {
            if (!e.IsSuccess && e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                Failed("控制台加载失败，请重新连接。");
        };
        // 只传本机公开设备编号，供面板跳过自身画面回传。绝不传递配对令牌。
        if (!string.IsNullOrEmpty(Startup.LocalDeviceId))
        {
            var json = new System.Web.Script.Serialization.JavaScriptSerializer();
            await browser.AddScriptToExecuteOnDocumentCreatedAsync(
                "if(window === top && location.origin === " + json.Serialize(url.TrimEnd('/')) +
                ") window.atrolLocalDeviceId = " + json.Serialize(Startup.LocalDeviceId) + ";");
        }
        initialized = true;
    }

    private async Task Connect()
    {
        if (loading) return;
        loading = true;
        retry.Visible = false;
        if (view != null) view.Visible = false;
        hint.Text = "正在连接本机服务…";
        hint.Visible = true;
        try
        {
            await Task.Run(() => Startup.EnsureReady(url, port));
            // 托盘自启只确保服务和 Agent 可用，首次打开面板再加载浏览器。
            if (IsDisposed || exiting || !Visible) return;
            await InitBrowser();
            if (IsDisposed || exiting) return;
            if (!initialized) return;
            SetMemoryTarget(!Visible);
            hint.Visible = false;
            view.Visible = true;
            view.CoreWebView2.Navigate(url);
        }
        catch (Exception ex) { Failed(ex.Message); }
        finally { loading = false; }
    }

    private void Failed(string message)
    {
        if (IsDisposed || exiting) return;
        hint.Text = message;
        if (view != null) view.Visible = false;
        retry.Visible = hint.Visible = true;
        if (!Visible) tray.ShowBalloonTip(4000, Text, "连接失败，双击托盘图标查看。", ToolTipIcon.Warning);
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        if (!exiting && e.CloseReason == CloseReason.UserClosing)
        {
            e.Cancel = true;
            ToTray();
            return;
        }
        exiting = true;
        activation.Dispose();
        tray.Visible = false;
        tray.Dispose();
        base.OnFormClosing(e);
    }
}
