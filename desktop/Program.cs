using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace PDMSIsoWorkbench
{
    internal static class Program
    {
        internal const string Title = "管道出图";

        [STAThread]
        private static void Main()
        {
            using (var instance = new Mutex(true, @"Local\NJNCC.PDMSIsoWorkbench", out var firstInstance))
            {
                if (!firstInstance)
                {
                    MessageBox.Show("工作台已经打开。", Title, MessageBoxButtons.OK, MessageBoxIcon.Information);
                    return;
                }
                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                Application.Run(new WorkbenchWindow());
            }
        }
    }

    internal sealed class WorkbenchWindow : Form
    {
        private readonly WebView2 browser = new WebView2 { Dock = DockStyle.Fill };
        private readonly string storageRoot = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "NJNCC", "PDMSIsoWorkbench");
        private Process backend;
        private TextWriter backendLog;
        private string logPath;
        private bool closing;

        internal WorkbenchWindow()
        {
            Text = Program.Title;
            ClientSize = new Size(1440, 900);
            MinimumSize = new Size(880, 600);
            AutoScaleMode = AutoScaleMode.Dpi;
            StartPosition = FormStartPosition.CenterScreen;
            browser.Visible = false;
            Controls.Add(browser);
            Controls.Add(new Label
            {
                Dock = DockStyle.Fill,
                TextAlign = ContentAlignment.MiddleCenter,
                Text = "正在启动工作台…"
            });
        }

        protected override async void OnShown(EventArgs e)
        {
            base.OnShown(e);
            try
            {
                var address = await StartBackend();
                if (closing)
                    return;

                var environment = await CoreWebView2Environment.CreateAsync(
                    userDataFolder: Path.Combine(storageRoot, "WebView2"));
                if (closing)
                    return;

                await browser.EnsureCoreWebView2Async(environment);
                if (closing)
                    return;

                var webview = browser.CoreWebView2;
                webview.Settings.AreDevToolsEnabled = false;
                webview.NavigationStarting += (_, args) => args.Cancel = !IsLocalAddress(args.Uri, address);
                webview.WebMessageReceived += (_, args) =>
                {
                    if (!IsLocalAddress(args.Source, address))
                        return;
                    const string request = "pick-pdms-folder:";
                    string message;
                    try { message = args.TryGetWebMessageAsString(); }
                    catch (ArgumentException) { return; }
                    if (message == null || !message.StartsWith(request, StringComparison.Ordinal) ||
                        !Guid.TryParseExact(message.Substring(request.Length), "D", out var id))
                        return;
                    using (var picker = new FolderBrowserDialog
                    {
                        Description = "选择包含 pdms.bat 的 PDMS 安装目录",
                        ShowNewFolderButton = false,
                    })
                    {
                        var folder = picker.ShowDialog(this) == DialogResult.OK ? picker.SelectedPath : "";
                        if (!closing)
                            webview.PostWebMessageAsString($"pdms-folder:{id:D}:{folder}");
                    }
                };
                webview.NewWindowRequested += (_, args) =>
                {
                    args.Handled = true;
                    if (IsLocalAddress(args.Uri, address))
                        webview.Navigate(args.Uri);
                };

                browser.Source = address;
                browser.Visible = true;
                browser.BringToFront();
            }
            catch (Exception error)
            {
                if (!closing)
                {
                    var details = logPath == null ? error.Message : $"{error.Message}\n\n启动日志\n{logPath}";
                    MessageBox.Show(this, details, Program.Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
                    Close();
                }
            }
        }

        private async Task<Uri> StartBackend()
        {
            var dataRoot = Environment.GetEnvironmentVariable("PDMS_ISO_DATA");
            dataRoot = string.IsNullOrWhiteSpace(dataRoot) ? Path.Combine(storageRoot, "data") : Path.GetFullPath(dataRoot);
            Directory.CreateDirectory(dataRoot);
            logPath = Path.Combine(dataRoot, "desktop.log");
            backendLog = TextWriter.Synchronized(new StreamWriter(logPath, false, Encoding.UTF8) { AutoFlush = true });

            var payload = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "versions", Application.ProductVersion);
            var startInfo = new ProcessStartInfo
            {
                FileName = Path.Combine(payload, "runtime", "python.exe"),
                Arguments = "-B -X utf8 -m app.desktop",
                WorkingDirectory = payload,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardInput = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                StandardErrorEncoding = Encoding.UTF8,
            };
            startInfo.EnvironmentVariables["PDMS_ISO_DATA"] = dataRoot;
            if (string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("PDMS_INSTALL")))
            {
                var pdms = FindPdmsInstallation();
                if (pdms != null)
                    startInfo.EnvironmentVariables["PDMS_INSTALL"] = pdms;
            }

            const string readyPrefix = "PDMS_ISO_PORT=";
            var ready = new TaskCompletionSource<int>(TaskCreationOptions.RunContinuationsAsynchronously);
            var log = backendLog;
            var process = new Process { StartInfo = startInfo, EnableRaisingEvents = true };
            process.OutputDataReceived += (_, args) =>
            {
                if (args.Data == null)
                    return;
                log.WriteLine(args.Data);
                if (args.Data.StartsWith(readyPrefix, StringComparison.Ordinal) &&
                    int.TryParse(args.Data.Substring(readyPrefix.Length), out var port) && port > 0 && port <= 65535)
                    ready.TrySetResult(port);
            };
            process.ErrorDataReceived += (_, args) =>
            {
                if (args.Data != null)
                    log.WriteLine(args.Data);
            };
            process.Exited += (_, __) => ready.TrySetException(new InvalidOperationException("本地服务启动失败。"));
            backend = process;
            process.Start();
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();

            if (await Task.WhenAny(ready.Task, Task.Delay(TimeSpan.FromSeconds(90))) != ready.Task)
                throw new TimeoutException("本地服务启动超时。");

            return new Uri($"http://127.0.0.1:{await ready.Task}/");
        }

        private static bool IsLocalAddress(string target, Uri address)
        {
            return Uri.TryCreate(target, UriKind.Absolute, out var uri) &&
                uri.Scheme == address.Scheme && uri.Host == address.Host && uri.Port == address.Port;
        }

        private static string FindPdmsInstallation()
        {
            var shellType = Type.GetTypeFromProgID("WScript.Shell");
            if (shellType == null)
                return null;
            var candidates = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            object shell = null;
            try
            {
                shell = Activator.CreateInstance(shellType);
                foreach (var folder in new[] { Environment.SpecialFolder.Programs, Environment.SpecialFolder.CommonPrograms })
                {
                    var shortcuts = Path.Combine(Environment.GetFolderPath(folder), "AVEVA Plant", "Design");
                    if (!Directory.Exists(shortcuts))
                        continue;
                    foreach (var path in Directory.EnumerateFiles(shortcuts, "Isodraft.lnk", SearchOption.AllDirectories))
                    {
                        object shortcut = ((dynamic)shell).CreateShortcut(path);
                        try
                        {
                            string target = ((dynamic)shortcut).TargetPath;
                            if (string.Equals(Path.GetFileName(target), "pdms.bat", StringComparison.OrdinalIgnoreCase) && File.Exists(target))
                                candidates.Add(Path.GetDirectoryName(target));
                        }
                        finally { if (shortcut != null) Marshal.ReleaseComObject(shortcut); }
                    }
                }
            }
            catch (Exception error) when (error is COMException || error is IOException || error is UnauthorizedAccessException)
            {
                return null;
            }
            finally { if (shell != null) Marshal.ReleaseComObject(shell); }
            if (candidates.Count == 1)
            {
                foreach (var folder in candidates)
                    return folder;
            }
            return null;
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            closing = true;
            browser.Dispose();
            if (backend != null)
            {
                try
                {
                    if (!backend.HasExited)
                    {
                        backend.StandardInput.Close();
                        if (!backend.WaitForExit(8000))
                            backend.Kill();
                    }
                    backend.WaitForExit();
                }
                catch (InvalidOperationException) { /* The process did not start or has already exited. */ }
                catch (Win32Exception) { /* The OS ended the process during shutdown. */ }
                finally
                {
                    backend.Dispose();
                }
            }
            backendLog?.Dispose();
            base.OnFormClosed(e);
        }
    }
}
