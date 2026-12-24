using System;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.NetworkInformation;
using System.Linq;
using System.Threading;
using System.Web.Script.Serialization;
using System.Collections.Generic;
using Microsoft.Win32;

internal static class Startup
{
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static readonly string Data = Path.Combine(Root, "data");
    private const string Run = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string Name = "FreefallRemote";
    private static string Command { get { return "\"" + System.Windows.Forms.Application.ExecutablePath + "\" --tray"; } }

    internal static bool AutoStart
    {
        get { return (Registry.GetValue(@"HKEY_CURRENT_USER\" + Run, Name, null) as string) == Command; }
        set
        {
            using (var key = Registry.CurrentUser.CreateSubKey(Run))
            {
                if (value && key.GetValue(Name) != null && !AutoStart)
                    throw new InvalidOperationException("已有其他同名启动项，未覆盖。");
                if (value) key.SetValue(Name, Command);
                else if (AutoStart) key.DeleteValue(Name, false);
            }
        }
    }

    internal static int Port()
    {
        int port;
        if (!int.TryParse(Environment.GetEnvironmentVariable("FFR_PORT") ?? "18765", out port)
            || port < 1 || port > 65535) throw new InvalidOperationException("FFR_PORT 端口无效。");
        return port;
    }

    internal static bool Healthy(string url)
    {
        try
        {
            var req = (HttpWebRequest)WebRequest.Create(url + "api/health");
            req.Proxy = null;
            req.AllowAutoRedirect = false;
            req.Timeout = req.ReadWriteTimeout = 1200;
            using (var response = (HttpWebResponse)req.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream()))
            {
                var data = new JavaScriptSerializer { MaxJsonLength = 2048 }
                    .Deserialize<Dictionary<string,object>>(reader.ReadToEnd());
                return response.StatusCode == HttpStatusCode.OK && (bool)data["ok"]
                    && (string)data["service"] == "freefall-remote";
            }
        }
        catch (Exception) { return false; }
    }

    private static string ResolvePython()
    {
        string[] candidates = {
            Environment.GetEnvironmentVariable("ATROL_PYTHON"),
            Environment.GetEnvironmentVariable("FFR_PYTHON"),
            Path.Combine(Root, @".venv\Scripts\python.exe"),
            @"D:\Freefall\brain\python\python.exe",
        };
        foreach (string item in candidates)
        {
            if (!string.IsNullOrWhiteSpace(item) && File.Exists(item)) return item;
        }
        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string dir in pathEnv.Split(';'))
        {
            if (string.IsNullOrWhiteSpace(dir)) continue;
            string probe = Path.Combine(dir.Trim(), "python.exe");
            if (File.Exists(probe)) return probe;
        }
        throw new FileNotFoundException("未找到可用的 Python 3.11+ 环境，请先运行 setup.cmd 或设置 ATROL_PYTHON。");
    }

    private static Process Launch(string args)
    {
        string python = ResolvePython();
        var info = new ProcessStartInfo(python, "-B -X utf8 " + args)
        {
            WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true
        };
        info.EnvironmentVariables["TEMP"] = info.EnvironmentVariables["TMP"] = Path.Combine(Data, "desktop-temp");
        info.EnvironmentVariables["PYTHONUTF8"] = "1";
        foreach (var pair in new[] { "FFR_ALLOW_REGISTER=0", "FFR_AUTO_PUBLIC=1" })
        {
            var parts = pair.Split('=');
            if (string.IsNullOrEmpty(info.EnvironmentVariables[parts[0]])) info.EnvironmentVariables[parts[0]] = parts[1];
        }
        return Process.Start(info);
    }

    // 嵌入式 Python 忽略当前目录，必须显式指定应用目录。只接管已通过健康检查的服务。
    internal static void EnsureReady(string url, int port)
    {
        if (!File.Exists(Path.Combine(Root, @"web\dist\index.html")) || !File.Exists(Path.Combine(Root, @"server\app.py")))
            throw new FileNotFoundException("请从 FreefallRemote 项目目录启动，保留 server、agent 和 web/dist。");
        if (!Healthy(url))
        {
            if (IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(e => e.Port == port))
                throw new InvalidOperationException("端口 " + port + " 已被占用或服务尚未就绪，未打开未知网页。");
            using (var server = Launch("-m uvicorn server.app:app --app-dir \"" + Root.TrimEnd('\\')
                + "\" --host 0.0.0.0 --port " + port + " --log-level warning --ws-ping-timeout 35 --proxy-headers --forwarded-allow-ips=127.0.0.1"))
            {
                for (int i = 0; i < 40 && !server.HasExited; i++)
                {
                    Thread.Sleep(350);
                    if (Healthy(url)) break;
                }
                if (server.HasExited || !Healthy(url))
                    throw new InvalidOperationException("中心服务未就绪，请检查端口和 Freefall 环境后重试。");
            }
        }
        EnsureAgent();
    }

    private static bool HasAgent(string id)
    {
        Mutex mutex;
        if (!Mutex.TryOpenExisting(@"Local\FreefallRemote-" + id, out mutex)) return false;
        mutex.Dispose();
        return true;
    }

    internal static string LocalDeviceId { get; private set; }

    private static void EnsureAgent()
    {
        string file = Path.Combine(Data, "agent-credential.json");
        LocalDeviceId = null;
        if (!File.Exists(file)) return;
        var cred = new JavaScriptSerializer().Deserialize<Dictionary<string,object>>(File.ReadAllText(file));
        string id = (string)cred["device_id"];
        LocalDeviceId = id;
        if (HasAgent(id)) return;
        using (var agent = Launch("\"" + Path.Combine(Root, "run_agent.py") + "\" run"))
        {
            if (agent.WaitForExit(1300) && !HasAgent(id))
                throw new InvalidOperationException("本机 Agent 启动失败，请检查本机配对信息和 Freefall 安装。");
        }
    }
}
