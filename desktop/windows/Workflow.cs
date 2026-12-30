using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using static Lore.Distribution;

namespace Lore
{
    partial class Wizard
    {
        Stopwatch installWatch;
        Button pauseDownload;
        CancellationTokenSource downloadCancel;
        static readonly Dictionary<string, string> StageNames = new Dictionary<string, string> {
            { "core", "准备基础资料与词条" }, { "character", "核验角色资料" },
            { "narrative", "整理对白和叙述" }, { "simple", "整理文档、邮件与提示" },
            { "quest", "核验任务和对话来源" }, { "codex", "整理图鉴与任务条目" },
            { "r0", "核对来源文件和记录" }, { "readable", "整理书籍和字幕" },
            { "events", "核验活动资料" }, { "native", "整理其余文本与来源" },
            { "index", "建立研究索引并独立核对原文" }, { "semantic", "生成语义检索文件并核验" }
        };
        static readonly Dictionary<string, string> SourceNames = new Dictionary<string, string> {
            { "r0", "来源归档" }, { "quest_sources", "任务对白" }, { "core", "基础词条" },
            { "narrative", "剧情文本" }, { "event_sources", "活动资料" }, { "simple", "邮件文档" },
            { "character", "角色资料" }, { "quest_followup", "任务补充" }, { "readable", "书籍字幕" },
            { "native_high_value", "其他文本" }, { "codex", "图鉴" }, { "native_successor", "扩展资料" },
            { "native_base", "其他资料" }, { "talk_physical", "对白出处" }, { "event_quest", "活动任务" }
        };
        void LogSetup(string path, Action<string> display, string line)
        {
            var stamp = installWatch.Elapsed.ToString(@"hh\:mm\:ss\.fff");
            File.AppendAllText(path, $"[{stamp}] {line}" + Environment.NewLine, Utf8);
            display(line);
        }
        async Task<string> SetupTask(string action, Action<string> log, string targetPack = null,
                                     CancellationToken token = default)
        {
            string result = null;
            var request = new
            {
                action,
                opt.dataMode,
                opt.config,
                opt.dataDir,
                package = action == "export" ? targetPack : opt.dataMode == "pack" ? packPath : null,
                accessFile = opt.dataMode == "quick" ? accessPath : null,
                accessHash = opt.dataMode == "quick" ? accessHash : null,
                cachedOnly = action == "prepare" && opt.dataMode == "quick",
                opt.semantic,
                willConfigure = Mcp,
                opt.clients,
                project = action != "export" && Mcp && opt.clients.Any(c => c != "generic") ? opt.project : root
            };
            await Run(root, false, request, line =>
            {
                if (line.StartsWith("GLR_RESULT="))
                {
                    var value = Json.Deserialize<Dictionary<string, string>>(line.Substring(11));
                    if (!String.Equals(Path.GetFullPath(value["config"]), Path.GetFullPath(opt.config),
                        StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("数据库配置路径不匹配。");
                    result = value["text"];
                }
                else log(line);
            }, token);
            Require(result != null, "未收到数据服务的完成回执。");
            return result;
        }
        async Task ExportPack()
        {
            Require(Absolute(opt.config) && File.Exists(opt.config), "请先选择本机生成的运行配置。");
            var save = new Microsoft.Win32.SaveFileDialog { FileName = PackName,
                Filter = "个人离线包 (*.glrpack)|*.glrpack", DefaultExt = ".glrpack" };
            if (save.ShowDialog(window) != true) return;
            Require(!File.Exists(save.FileName), "离线包不会覆盖已有文件，请使用新文件名。");
            LogPage("制作个人离线包", "仅供个人换机和重装使用。请勿公开上传。", out var display);
            try
            {
                await SetupTask("export", display, save.FileName);
                Title("离线包已导出", "下次安装时，可在「研究数据」中选择这个文件。", "个人离线包");
                Hint(save.FileName);
                Hint("将默认文件名的离线包放在安装程序旁，安装向导会自动找到它。");
                Buttons("", null, "返回研究数据", () => { ShowStep(1); return Task.CompletedTask; });
            }
            catch (Exception e) { ShowStep(1); Alert(e.Message); }
        }
        ProgressBar LogPage(string title, string subtitleText, out Action<string> log, Stopwatch session = null)
        {
            Title(title, subtitleText, "GENSHIN LORE RESEARCH");
            var track = new StackPanel();
            var row = new DockPanel();
            var number = Text("", 15, "#216B5E", true);
            DockPanel.SetDock(number, Dock.Right);
            row.Children.Add(number);
            var status = Text("正在准备…", 16, "#17463F", true);
            row.Children.Add(status);
            track.Children.Add(row);
            var progress = new ProgressBar { Height = 7, Maximum = 1, IsIndeterminate = MotionEnabled,
                BorderThickness = new Thickness(0), Background = Ink("#D9E6E0"), Foreground = Ink("#237062"),
                Margin = new Thickness(0, 19, 0, 15) };
            track.Children.Add(progress);
            var clock = session ?? Stopwatch.StartNew();
            string Duration() => $"已用时  {(int)clock.Elapsed.TotalMinutes:00}:{clock.Elapsed.Seconds:00}";
            var elapsed = Text(Duration(), 13, "#516D6B");
            var tick = new System.Windows.Threading.DispatcherTimer { Interval = TimeSpan.FromSeconds(1) };
            tick.Tick += (_, __) => elapsed.Text = Duration();
            elapsed.Loaded += (_, __) => tick.Start();
            elapsed.Unloaded += (_, __) => tick.Stop();
            var details = new DockPanel();
            var running = new List<string>();
            var activity = Text("", 13, "#516D6B");
            activity.TextAlignment = TextAlignment.Right;
            activity.Margin = new Thickness(12, 0, 0, 0);
            details.Children.Add(elapsed);
            details.Children.Add(activity);
            track.Children.Add(details);
            Add(new Border { Background = Ink("#EDF4F0"), CornerRadius = new CornerRadius(16),
                Padding = new Thickness(22, 22, 22, 19), Child = track }, 18);
            var minimize = Btn("最小化到任务栏", () => window.WindowState = WindowState.Minimized);
            var controls = Add(new WrapPanel(), 15);
            controls.Children.Add(minimize);
            pauseDownload = Btn("暂停下载", () => {
                pauseDownload.IsEnabled = false;
                downloadCancel?.Cancel();
            });
            pauseDownload.Name = "PauseDownload";
            pauseDownload.Margin = new Thickness(10, 0, 0, 0);
            pauseDownload.Visibility = Visibility.Collapsed;
            controls.Children.Add(pauseDownload);
            var early = Add(EarlySearchPanel(), 14);
            var box = new TextBox { IsReadOnly = true, Height = 200, TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            Add(new Expander { Header = "查看详细记录", Content = box });
            void Phase(string label)
            {
                running.Clear();
                activity.Text = "";
                status.Text = label;
                number.Text = "";
                progress.BeginAnimation(ProgressBar.ValueProperty, null);
                progress.Value = 0;
                progress.IsIndeterminate = MotionEnabled;
            }
            void Count(string label, int done, int total, string caption)
            {
                if (total <= 0 || done < 0 || done > total) return;
                double previous = progress.IsIndeterminate ? 0 : progress.Value;
                status.Text = label;
                number.Text = caption;
                progress.IsIndeterminate = false;
                progress.Value = (double)done / total;
                if (MotionEnabled)
                    progress.BeginAnimation(ProgressBar.ValueProperty, Tween(previous, (double)done / total, Quick));
            }
            bool inIndex = false;
            log = s => window.Dispatcher.Invoke(() =>
            {
                if (s.Length == 0) return;
                if (s == "GLR_SEARCH_READY" && opt.dataMode == "build")
                    early.Visibility = Visibility.Visible;
                else if (s.StartsWith("SOURCE_SLOTS ")) status.Text = "构建并核验来源库  ·  最多 " + s.Substring(13) + " 路";
                else if (s.StartsWith("GLR_PHASE=")) Phase(s.Substring("GLR_PHASE=".Length));
                else if (s.StartsWith("GLR_RATE=")) activity.Text = s.Substring("GLR_RATE=".Length);
                else if (s.StartsWith("GLR_PROGRESS="))
                {
                    string[] pair = s.Substring("GLR_PROGRESS=".Length).Split(new[] { ' ' }, 2);
                    if (pair.Length == 2 && int.TryParse(pair[0], out int percent))
                        Count(pair[1], percent, 100, percent + "%");
                }
                else if (s.StartsWith("STARTED independent worker "))
                {
                    string[] fields = s.Split(' ');
                    if (fields.Length == 5 && SourceNames.TryGetValue(fields[3], out var name))
                    {
                        running.Add(name);
                        activity.Text = string.Join("  ·  ", running);
                    }
                }
                else if (s.StartsWith("QUALIFIED "))
                {
                    string[] fields = s.Split(' ');
                    if (fields.Length == 4 && int.TryParse(fields[2], out int count) && int.TryParse(fields[3], out int total))
                    {
                        if (SourceNames.TryGetValue(fields[1], out var name)) running.Remove(name);
                        activity.Text = string.Join("  ·  ", running);
                        Count("已核验的来源组", count, total, $"{count} / {total}");
                    }
                }
                else if (s.StartsWith("STAGE ") && StageNames.TryGetValue(s.Substring(6), out var stageName))
                {
                    inIndex = s == "STAGE index";
                    Phase(stageName);
                }
                else if (s.StartsWith("{\"stage\": \"embedding\","))
                {
                    var item = Json.Deserialize<Dictionary<string, object>>(s);
                    int done = Convert.ToInt32(item["inferred"]), total = Convert.ToInt32(item["unique_inference_windows"]);
                    if (done == total) Phase(inIndex ? "核验研究索引和原文" : StageNames["semantic"]);
                    else Count(inIndex ? "核验索引，同时生成文本向量" : "生成文本向量", done, total, $"{done:N0} / {total:N0}");
                }
                else if (s.StartsWith("正在校验安装文件")) status.Text = s;
                box.AppendText(s + "\r\n");
                if (box.Text.Length > 36000) box.Text = box.Text.Substring(box.Text.Length - 24000);
                box.ScrollToEnd();
            });
            Buttons("", null, "请稍候…", () => Task.CompletedTask);
            return progress;
        }
        async Task Install(string resumeLog = null)
        {
            if (resumeLog == null) installWatch = Stopwatch.StartNew();
            else installWatch.Start();
            var progress = LogPage(resumeLog != null ? "正在继续安装" : installed ? "正在应用设置" : "正在安装",
                "可以最小化窗口，程序会继续准备数据。", out var display, installWatch);
            string logPath = null;
            try
            {
                if (!installed)
                {
                    progress.IsIndeterminate = false;
                    await Task.Run(() => Unpack(root, Desktop, (count, total) => window.Dispatcher.Invoke(() =>
                    {
                        double value = (double)count / total;
                        double previous = progress.Value;
                        progress.Value = value;
                        if (MotionEnabled)
                            progress.BeginAnimation(ProgressBar.ValueProperty, Tween(previous, value, Quick));
                        display($"正在校验安装文件     {count:N0} / {total:N0}");
                    })));
                    if (MotionEnabled) await Task.Delay(Quick);
                    progress.IsIndeterminate = MotionEnabled;
                    progress.Value = 0;
                    installed = true;
                    Save(root, new Options { mode = opt.mode, dataDir = opt.dataDir, project = opt.project, clients = opt.clients });
                    if (opt.shortcut)
                    {
                        try { CreateShortcut(root); }
                        catch (Exception e) { Alert("未创建快捷方式。\n" + e.Message); }
                    }
                }
                logPath = resumeLog ?? Path.Combine(root, "setup-" + Guid.NewGuid().ToString("N") + ".log");
                void Log(string s) => LogSetup(logPath, display, s);
                if (opt.dataMode != "later")
                {
                    if (opt.dataMode == "quick")
                    {
                        // Only the cache writer may be interrupted. Decryption, activation
                        // and project changes run in separate, non-cancellable processes.
                        using (downloadCancel = new CancellationTokenSource())
                        {
                            pauseDownload.Visibility = Visibility.Visible;
                            try { await SetupTask("download", Log, token: downloadCancel.Token); }
                            catch (OperationCanceledException) when (downloadCancel.IsCancellationRequested)
                            {
                                installWatch.Stop();
                                Log("GLR_PHASE=下载已暂停");
                                Title("下载已暂停", "已下载的分块保留在资料目录，继续时会先检查本机进度。", "在线快速安装");
                                Hint(opt.dataDir);
                                Hint("也可以退出。下次打开已安装的程序，重新选择此凭证和资料目录即可继续。");
                                Buttons("退出", window.Close, "继续下载", () => Install(logPath));
                                Other("修改设置", () => ShowStep(1));
                                return;
                            }
                            finally { pauseDownload.Visibility = Visibility.Collapsed; }
                        }
                        downloadCancel = null;
                    }
                    if (opt.dataMode != "existing" || !Mcp)
                    {
                        Log("GLR_PHASE=正在准备研究数据");
                        await SetupTask("prepare", Log);
                        opt.dataMode = "existing";
                    }
                    if (Mcp)
                    {
                        string draft = await SetupTask("preview", Log);
                        if (opt.clients.Any(c => c != "generic"))
                        {
                            installWatch.Stop();
                            Title("确认项目配置", "请核对项目路径和服务命令。已有文件会备份，冲突时保留原文件。", "MCP    /    配置预览");
                            Readonly(draft, 350);
                            Buttons("返回修改", () => ShowStep(2), "确认写入", () => Connect(logPath));
                            return;
                        }
                        await Connect(logPath); return;
                    }
                }
                Finish("");
            }
            catch (Exception e) { Failure(e, logPath); }
        }
        async Task Connect(string logPath)
        {
            installWatch.Start();
            LogPage("正在验证连接", "校验来源并启动真实 MCP 子进程，完成后再应用项目设置。", out var display, installWatch);
            try
            {
                var result = await SetupTask("configure", s => LogSetup(logPath, display, s));
                Finish(result);
            }
            catch (Exception e) { Failure(e, logPath); }
        }
        void Failure(Exception e, string logPath)
        {
            Title(installed ? "设置尚未完成" : "安装未完成", "已有数据、失败记录和客户端配置不会被自动清理。", "需要处理");
            Add(Text(e.Message, 15, "#964D32", true));
            if (logPath != null && File.Exists(logPath))
            {
                Readonly(string.Join("\n", File.ReadLines(logPath).Reverse().Take(14).Reverse()), 240);
                Hint("完整日志   " + logPath);
            }
            if (installed) Hint("程序已安装到 " + root + "，也可以稍后重新打开设置。");
            if (installed && opt.dataMode == "quick" && !File.Exists(opt.config))
            {
                Hint("重试时会先核验现有缓存。若凭证或地址有误，请选择「修改设置」。");
                Other("修改设置", () => ShowStep(1));
                Buttons("退出", window.Close, "重试下载", () => Install());
                return;
            }
            Buttons("退出", () => window.Dispatcher.BeginInvoke(new Action(window.Close)), "修改设置", () =>
            {
                ShowStep(installed ? 1 : 0); return Task.CompletedTask;
            });
        }
        void Finish(string details)
        {
            installWatch?.Stop();
            opt.ai = Desktop && opt.ai;
            opt.secret = opt.ai && sessionKey != "" ? opt.Encode(sessionKey) : "";
            Save(root, opt); history.Clear(); editing = true;
            bool ready = opt.config != "";
            Title(ready ? "研究数据已就绪" : "程序已就绪",
                ready ? "已核验数据来源和本地 MCP 连接。" : "尚未连接数据库。可以现在准备，或下次打开程序时再设置。",
                "GENSHIN LORE RESEARCH    /    完成");
            CompletionMark();
            if (installWatch != null)
                Hint($"处理用时  {(int)installWatch.Elapsed.TotalMinutes:00}:{installWatch.Elapsed.Seconds:00}    ·    不含等待确认的时间");
            Add(Text("程序位置", 15, "#1F4C43", true));
            Hint(root);
            if (details != "")
            {
                Hint("在目标项目中打开客户端，按客户端提示信任并重启连接。通用 JSON 需手动复制。");
                Readonly(details, 210);
            }
            if (opt.ai)
            {
                Hint("模型尚未在本次设置中验证。测试会向所选服务发送简短请求，可能产生费用。");
                Other("测试连接", () => { _ = Guard(TestModel); });
            }
            Buttons("调整设置", () => ShowStep(ready ? 0 : 1), ready && Desktop ? "开始研究" : "完成", () =>
            {
                if (ready && Desktop) Research();
                else window.Dispatcher.BeginInvoke(new Action(window.Close));
                return Task.CompletedTask;
            });
            window.Title = "Genshin Lore Research";
        }
        async Task TestModel()
        {
            ValidateModel();
            string response = null;
            try
            {
                await Run(root, true, new { action = "test", opt.baseUrl, opt.model, apiProtocol = opt.Protocol(), apiKey = sessionKey }, line =>
                {
                    var msg = Json.Deserialize<Dictionary<string, string>>(line);
                    if (msg["type"] != "progress") response = msg["text"];
                });
            }
            catch when (response != null) { Alert(response); return; }
            Alert(response ?? "未收到测试结果。");
        }
        void Research()
        {
            Title("剧情研究", opt.ai ? "AI 研究会将问题、近期对话和必要原文发给所选模型。可单独切换为本地检索。" :
                "输入角色名、地名或一句台词，查找来源并回读原文。", "GENSHIN LORE RESEARCH    /    研究室");
            nav.Children.Add(Text("本地证据库", 15, "#F5DEAC", true));
            var info = Text(Path.GetFileName(Path.GetDirectoryName(opt.config)), 13, "#C9DFD8");
            info.Margin = new Thickness(0, 8, 8, 18); nav.Children.Add(info);
            nav.Children.Add(Text(opt.ai ? opt.model : "仅本机检索", 14, "#C9DFD8"));
            var query = Add(new Grid(), 12);
            var input = new TextBox { MinHeight = 56, MaxHeight = 160, TextWrapping = TextWrapping.Wrap, MaxLength = 4000,
                Padding = new Thickness(46, 11, 13, 11), VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            var search = Symbol("M2,10 A8,8 0 1 0 18,10 A8,8 0 1 0 2,10 M16,16 L22,22", Ink("#457469"));
            search.HorizontalAlignment = HorizontalAlignment.Left;
            search.Margin = new Thickness(15, 0, 0, 0);
            search.RenderTransform = new ScaleTransform(.84, .84);
            search.IsHitTestVisible = false;
            var placeholder = Text("", 14, "#59746E");
            placeholder.Margin = new Thickness(49, 0, 13, 0);
            placeholder.VerticalAlignment = VerticalAlignment.Center;
            placeholder.IsHitTestVisible = false;
            query.Children.Add(input); query.Children.Add(search); query.Children.Add(placeholder);
            input.TextChanged += (_, __) => placeholder.Visibility = input.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
            void QueryMode(bool offline)
            {
                next.Content = offline ? "查找原文" : "提问";
                placeholder.Text = offline ? "输入角色名、地名或台词" : "你想了解哪段剧情？";
                System.Windows.Automation.AutomationProperties.SetName(input, placeholder.Text);
            }
            QueryMode(!opt.ai);
            var local = Add(Check("仅关键词检索，不发送给模型", !opt.ai, QueryMode, true));
            local.IsEnabled = opt.ai;
            var status = Add(Text("可以尝试「胡桃」或「终北祷歌」。", 13, "#477068"));
            var results = Add(new StackPanel());
            Buttons("设置", () => ShowStep(0), opt.ai ? "提问" : "查找原文", async () =>
            {
                string q = input.Text.Trim(); Require(q != "", "请输入关键词或问题。");
                bool ask = local.IsChecked != true;
                string answer = null, error = null;
                var block = new StackPanel();
                results.Children.Insert(0, block);
                block.Children.Add(Text(q, 17, "#1A413D", true));
                status.Text = "正在启动本地服务…";
                input.IsEnabled = local.IsEnabled = false;
                var request = new
                {
                    action = ask ? "ask" : "search",
                    query = q,
                    python = Python(root),
                    opt.config,
                    baseUrl = ask ? opt.baseUrl : "",
                    apiProtocol = ask ? opt.Protocol() : null,
                    model = ask ? opt.model : "",
                    apiKey = ask ? sessionKey : "",
                    history = ask ? history.ToArray() : Array.Empty<object>()
                };
                using (var cancel = new CancellationTokenSource())
                {
                    Other("停止研究", () => cancel.Cancel());
                    extra.IsEnabled = true;
                    try
                    {
                        await Run(root, true, request, line =>
                        {
                            var msg = Json.Deserialize<Dictionary<string, string>>(line);
                            string text = msg["text"];
                            window.Dispatcher.Invoke(() =>
                            {
                                switch (msg["type"])
                                {
                                    case "progress": status.Text = text; break;
                                    case "error": error = text; break;
                                    case "source":
                                        var source = new Expander
                                        {
                                            Header = Text(msg["title"] + "  ·  已核验出处", 14, "#256056", true),
                                            Margin = new Thickness(0, 6, 0, 6),
                                            IsExpanded = !ask
                                        };
                                        source.Content = new TextBox
                                        {
                                            Text = text + "\r\n\r\n" + msg["ref"],
                                            IsReadOnly = true,
                                            TextWrapping = TextWrapping.Wrap,
                                            MaxHeight = 210,
                                            VerticalScrollBarVisibility = ScrollBarVisibility.Auto
                                        };
                                        block.Children.Add(source); break;
                                    case "answer": answer = text; break;
                                }
                            });
                        }, cancel.Token);
                        Require(!string.IsNullOrEmpty(answer), "未收到研究结果。");
                        block.Children.Insert(1, new TextBox
                        {
                            Text = answer,
                            IsReadOnly = true,
                            TextWrapping = TextWrapping.Wrap,
                            Background = Brushes.Transparent,
                            BorderThickness = new Thickness(0),
                            Padding = new Thickness(0, 8, 0, 10)
                        });
                        if (ask)
                        {
                            history.Add(new { role = "user", content = q }); history.Add(new { role = "assistant", content = answer });
                            if (history.Count > 20) history.RemoveRange(0, 2);
                        }
                        status.Text = ask ? "回答由模型生成，引用核验仅确认来源。" : "本次查询仅在本机运行。";
                        input.Clear();
                    }
                    catch (Exception e) { status.Text = cancel.IsCancellationRequested ? "本次研究已停止。" : error ?? e.Message; }
                    finally
                    {
                        input.IsEnabled = true; local.IsEnabled = opt.ai; input.Focus();
                        Other("新会话", () => { history.Clear(); Research(); });
                    }
                }
            });
            Other("新会话", () => { history.Clear(); Research(); });
            input.Focus();
        }
    }
}
