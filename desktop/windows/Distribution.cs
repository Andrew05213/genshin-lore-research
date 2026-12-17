using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Web.Script.Serialization;
using System.Diagnostics;
using System.Threading.Tasks;
using System.Threading;

[assembly: AssemblyTitle("Genshin Lore Research")]
[assembly: AssemblyProduct("Genshin Lore Research")]
[assembly: AssemblyVersion("0.2.0.0")]

namespace Lore
{
    public sealed class Options
    {
        public string mode = "desktop", dataMode = "later", config = "", dataDir = "", project = "";
        public bool semantic, shortcut = true;
        public string[] clients = new string[0];
        public string baseUrl = "https://api.deepseek.com", secret = "";
        public string model { get; set; } = "deepseek-flash";
        // Missing in older preferences. Keep following the address until the user chooses.
        public string apiProtocol;
        public const string Responses = "responses", Chat = "chat-completions";
        public string Protocol() => apiProtocol ??
            (Uri.TryCreate(baseUrl, UriKind.Absolute, out var uri) && uri.Host == "api.openai.com" ? Responses : Chat);
        public bool ai;
        public string Encode(string input) => Convert.ToBase64String(ProtectedData.Protect(
            Encoding.UTF8.GetBytes(input), Encoding.UTF8.GetBytes(baseUrl), DataProtectionScope.CurrentUser));
        public string Decode() => secret == "" ? "" : Encoding.UTF8.GetString(
            ProtectedData.Unprotect(Convert.FromBase64String(secret), Encoding.UTF8.GetBytes(baseUrl), DataProtectionScope.CurrentUser));
    }

    static class Distribution
    {
        public const string AppName = "Genshin Lore Research.exe";
        public const string Settings = "preferences.json";
        public static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
        public static JavaScriptSerializer Json => new JavaScriptSerializer { MaxJsonLength = 4194304 };
        public static readonly string Home = AppDomain.CurrentDomain.BaseDirectory;
        public static string Python(string root) => Path.Combine(root, @"python\python.exe");
        public static string Node(string root) => Path.Combine(root, "node.exe");

        public static void Save(string root, Options state)
        {
            string path = Path.Combine(root, Settings), tmp = path + "." + Guid.NewGuid().ToString("N");
            File.WriteAllText(tmp, Json.Serialize(state), Utf8);
            if (File.Exists(path)) File.Replace(tmp, path, null);
            else File.Move(tmp, path);
        }

        public static void CreateShortcut(string root)
        {
            string dir = Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
            string file = Path.Combine(dir, "Genshin Lore Research.lnk");
            if (File.Exists(file)) throw new IOException("桌面已有同名快捷方式，已保留。可从安装目录打开程序。");
            dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true));
            dynamic link = shell.CreateShortcut(file);
            link.TargetPath = Path.Combine(root, AppName);
            link.WorkingDirectory = root;
            link.Save();
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        static extern bool CreateDirectoryW(string path, IntPtr security);

        // Reserve a new folder exclusively. Publish the launcher only after checking every file.
        public static void Unpack(string root, bool agent, Action<int, int> progress)
        {
            root = Path.GetFullPath(root);
            if (Directory.Exists(root) || File.Exists(root))
                throw new IOException("安装目录已存在，请指定一个新的子目录。若已安装，请直接打开其中的程序。");
            string pending = Path.Combine(root, "launcher.pending");
            var asm = Assembly.GetExecutingAssembly();
            using (Stream input = asm.GetManifestResourceStream("payload.zip"))
            using (var archive = new ZipArchive(input, ZipArchiveMode.Read))
            using (var hash = SHA256.Create())
            {
                var manifest = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                using (var reader = new StreamReader(asm.GetManifestResourceStream("files.sha256")))
                {
                    string line;
                    while ((line = reader.ReadLine()) != null) manifest.Add(line.Substring(66), line.Substring(0, 64));
                }
                Directory.CreateDirectory(Path.GetDirectoryName(root));
                if (!CreateDirectoryW(root, IntPtr.Zero))
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                bool Included(string name) => agent || !(name == "node.exe" || name.StartsWith("desktop/agent/"));
                int count = 0, total = archive.Entries.Count(e => Included(e.FullName));
                progress(count, total);
                foreach (var entry in archive.Entries)
                {
                    string name = entry.FullName;
                    if (!manifest.TryGetValue(name, out var expected) || name.Contains(":") ||
                        name.Contains("\\") || name.Split('/').Any(p => p == "" || p == "." || p == ".."))
                        throw new InvalidDataException("安装包目录异常");
                    manifest.Remove(name);
                    if (!Included(name)) continue;
                    string target = name == AppName ? pending : Path.Combine(root, name);
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    using (var file = new FileStream(target, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None))
                    using (var source = entry.Open())
                    {
                        source.CopyTo(file);
                        file.Position = 0;
                        if (BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "") != expected)
                            throw new InvalidDataException("文件校验失败  " + name);
                    }
                    if (++count % 64 == 0 || count == total) progress(count, total);
                }
                if (manifest.Count != 0 || !File.Exists(Python(root)) || !File.Exists(pending) ||
                    (agent && !File.Exists(Node(root)))) throw new InvalidDataException("安装包内容不完整");
            }
            File.Move(pending, Path.Combine(root, AppName));
        }

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr CreateJobObjectW(IntPtr attributes, IntPtr name);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
        [DllImport("kernel32.dll")]
        static extern bool TerminateJobObject(IntPtr job, uint exitCode);
        [DllImport("kernel32.dll")]
        static extern bool CloseHandle(IntPtr handle);

        public static Task Run(string root, bool agent, object request, Action<string> output,
                               CancellationToken token = default)
        {
            return Task.Run(() =>
            {
                var start = new ProcessStartInfo
                {
                    FileName = agent ? Node(root) : Python(root),
                    Arguments = agent ? "desktop/agent/main.mjs" : "-X utf8 -u desktop/backend/setup.py",
                    WorkingDirectory = root,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardInput = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    StandardOutputEncoding = Utf8,
                    StandardErrorEncoding = Utf8
                };
                foreach (var key in new[] { "NODE_OPTIONS", "NODE_PATH", "PYTHONHOME", "PYTHONPATH" }) start.EnvironmentVariables.Remove(key);
                start.EnvironmentVariables["PYTHONUTF8"] = "1";
                start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                using (var process = Process.Start(start))
                {
                    // Both bridges wait for stdin. Bind the process tree before sending work.
                    IntPtr job = CreateJobObjectW(IntPtr.Zero, IntPtr.Zero);
                    try
                    {
                        if (job == IntPtr.Zero || !AssignProcessToJobObject(job, process.Handle))
                        {
                            process.StandardInput.Close();
                            throw new InvalidOperationException("无法创建独立的任务进程组。");
                        }
                        using (var registration = token.Register(() => TerminateJobObject(job, 1)))
                        {
                            token.ThrowIfCancellationRequested();
                            var errors = process.StandardError.ReadToEndAsync();
                            var bytes = Utf8.GetBytes(Json.Serialize(request) + "\n");
                            process.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
                            process.StandardInput.Close();
                            string line;
                            while ((line = process.StandardOutput.ReadLine()) != null) output(line);
                            process.WaitForExit();
                            string stderr = errors.GetAwaiter().GetResult();
                            token.ThrowIfCancellationRequested();
                            if (process.ExitCode != 0)
                            {
                                if (!agent && stderr.Length > 0) output(stderr);
                                throw new InvalidOperationException(agent ? "研究请求未完成，请检查数据和模型设置。" :
                                    "操作未完成，请查看日志。已有文件会保留。");
                            }
                        }
                    }
                    finally
                    {
                        if (job != IntPtr.Zero) { TerminateJobObject(job, 1); CloseHandle(job); }
                    }
                }
            });
        }
    }
}
