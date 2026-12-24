using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Freefall Remote")]
[assembly: AssemblyProduct("Freefall Remote")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class Program
{
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    private static extern IntPtr LoadLibrary(string name);
    [DllImport("user32.dll")]
    private static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    [STAThread]
    static void Main(string[] args)
    {
        try
        {
            SetProcessDpiAwarenessContext(new IntPtr(-4));
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            string runtime = Path.Combine(Startup.Root, @"desktop\runtime");
            AppDomain.CurrentDomain.AssemblyResolve += (sender, e) => {
                string name = new AssemblyName(e.Name).Name;
                if (name != "Microsoft.Web.WebView2.Core" && name != "Microsoft.Web.WebView2.WinForms") return null;
                return Assembly.LoadFrom(Path.Combine(runtime, name + ".dll"));
            };
            if (LoadLibrary(Path.Combine(runtime, "WebView2Loader.dll")) == IntPtr.Zero)
                throw new FileNotFoundException("缺少 desktop\\runtime 中的 WebView2 组件。");
            string temp = Path.Combine(Startup.Data, "desktop-temp");
            Directory.CreateDirectory(temp);
            Environment.SetEnvironmentVariable("TEMP", temp);
            Environment.SetEnvironmentVariable("TMP", temp);
            int port = Startup.Port();
            bool first;
            using (var signal = new EventWaitHandle(false, EventResetMode.AutoReset,
                @"Local\FreefallRemote-Window-" + port, out first))
            {
                if (!first) { signal.Set(); return; }
                Application.Run(new ConsoleWindow(signal, port, Array.IndexOf(args, "--tray") >= 0));
            }
        }
        catch (Exception e)
        {
            MessageBox.Show(e.Message, "Freefall Remote 启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
