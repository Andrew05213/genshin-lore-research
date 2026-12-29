using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Markup;
using System.Threading.Tasks;
using System.Diagnostics;
using static Lore.Distribution;
using Forms = System.Windows.Forms;

namespace Lore
{
    partial class Wizard
    {
        readonly Window window;
        readonly StackPanel nav, page;
        readonly Button back, next, extra;
        readonly TextBlock heading, subtitle, kicker;
        readonly ScrollViewer scroll;

        string root, sessionKey = "", packPath = "";
        const string PackName = "Genshin-Lore-Research-7.3.glrpack";
        Options opt = new Options();
        bool installed, busy, editing;
        int step;
        Action previous, secondary;
        Func<Task> forward;
        readonly List<object> history = new List<object>();
        static readonly string[] Labels = { "使用方式", "研究数据", "客户端与模型", "确认安装" };
        static readonly string[] Modes = { "独立研究助手", "接入已有 AI 助手", "完整安装" };
        static readonly string[] Ids = { "desktop", "mcp", "both" };

        static Brush Ink(string color) => (Brush)new BrushConverter().ConvertFromString(color);
        T Find<T>(string name) where T : class => (T)window.FindName(name);
        bool Desktop => opt.mode != "mcp";
        bool Mcp => opt.mode != "desktop";
        static string Local => Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        static string Folder(string name) => Path.Combine(Local, "Genshin Lore Research", name);
        static bool Detected(string command) =>
            (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';').Any(d =>
            new[] { ".cmd", ".exe" }.Any(e => File.Exists(Path.Combine(d.Trim('"'), command + e))));

        public Wizard(bool smoke)
        {
            using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("Shell.xaml"))
                window = (Window)XamlReader.Load(s);
            nav = Find<StackPanel>("Nav"); page = Find<StackPanel>("Page");
            heading = Find<TextBlock>("Heading"); subtitle = Find<TextBlock>("Subtitle");
            kicker = Find<TextBlock>("Kicker"); scroll = Find<ScrollViewer>("Scroll");
            back = Find<Button>("Back"); next = Find<Button>("Next"); extra = Find<Button>("Extra");
            next.Click += async (_, __) => await Guard(async () => await forward());
            back.Click += (_, __) => previous?.Invoke();
            extra.Click += (_, __) => secondary?.Invoke();
            window.Loaded += (_, __) => StartMotion();
            window.AddHandler(Button.ClickEvent, new RoutedEventHandler(ButtonFeedback), true);
            window.Closing += (_, e) => { if (busy) { e.Cancel = true; Alert("操作尚未完成，请等待当前任务结束。"); } };
            window.MaxHeight = SystemParameters.WorkArea.Height;
            window.MaxWidth = SystemParameters.WorkArea.Width;
            root = Folder("App");
            opt.dataDir = Folder("Library");
            opt.project = "";
            if (!smoke)
            {
                if (Detected("codex")) opt.clients = new[] { "codex" };
                else if (Detected("claude")) opt.clients = new[] { "claude" };
            }
#if SETUP
            window.Title += "   ·   安装向导";
            var nearby = Path.Combine(Home, PackName);
            var ticket = Path.Combine(Home, AccessName);
            if (!smoke && File.Exists(ticket)) { accessPath = ticket; opt.dataMode = "quick"; }
            if (!smoke && File.Exists(nearby)) { packPath = nearby; opt.dataMode = "pack"; }
#else
            if (!smoke)
            {
                installed = editing = true;
                root = Home;
                var file = Path.Combine(root, Settings);
                if (File.Exists(file)) opt = Json.Deserialize<Options>(File.ReadAllText(file));
                else if (!File.Exists(Node(root))) opt.mode = "mcp";
                RestoreKey();
                if (Desktop && File.Exists(opt.config)) { Research(); return; }
            }
#endif
            ShowStep(0);
        }

        async Task Guard(Func<Task> action)
        {
            if (busy) return;
            busy = true;
            next.IsEnabled = back.IsEnabled = extra.IsEnabled = false;
            try { await action(); }
            catch (Exception ex) { Alert(ex.Message); }
            finally { busy = false; next.IsEnabled = back.IsEnabled = extra.IsEnabled = true; }
        }
        void Alert(string msg) => MessageBox.Show(window, msg, "Genshin Lore Research", MessageBoxButton.OK, MessageBoxImage.Information);
        TextBlock Text(string s, int size = 14, string color = "#254242", bool bold = false) =>
            new TextBlock
            {
                Text = s,
                TextWrapping = TextWrapping.Wrap,
                FontSize = size,
                FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
                Foreground = Ink(color)
            };
        T Add<T>(T c, int bottom = 9) where T : FrameworkElement
        {
            c.Margin = new Thickness(0, 0, 0, bottom);
            page.Children.Add(c); return c;
        }
        void Title(string title, string subtitleText, string label = null)
        {
            EnterPage(title, label == null);
            page.Children.Clear(); nav.Children.Clear(); scroll.ScrollToTop();
            heading.Text = title; subtitle.Text = subtitleText;
            kicker.Text = label ?? $"安装向导     /     {step + 1:00}  —  04";
            if (label == null) for (int i = 0; i < 4; i++)
                {
                    string s = i == 3 && installed ? "确认设置" : Labels[i];
                    var t = Text((i < step ? "✓ " : $"0{i + 1}") + "     " + s, 15,
                        i == step ? "#F5DEAC" : i < step ? "#A9D6C8" : "#C5D4D4", i == step);
                    t.Height = StepHeight; nav.Children.Add(t);
                }
            extra.Visibility = Visibility.Collapsed;
            back.Visibility = Visibility.Visible;
        }
        void Buttons(string left, Action prev, string right, Func<Task> run)
        {
            back.Content = left; previous = prev; next.Content = right; forward = run;
            back.Visibility = prev == null ? Visibility.Collapsed : Visibility.Visible;
        }
        void Other(string label, Action action)
        {
            extra.Content = label; secondary = action; extra.Visibility = Visibility.Visible;
        }
        Button Btn(string s, Action fn)
        {
            var b = new Button { Content = s }; b.Click += (_, __) => fn(); return b;
        }
        CheckBox Check(string s, bool initial, Action<bool> change, bool toggle = false)
        {
            var b = new CheckBox { Content = Text(s), IsChecked = initial, Tag = toggle ? "switch" : null };
            System.Windows.Automation.AutomationProperties.SetName(b, s);
            b.Click += (_, __) => change(b.IsChecked == true); return b;
        }
        void Hint(string s) => Add(Text(s, 13, "#516D6B"), 13);
        static System.Windows.Shapes.Path Symbol(string geometry, Brush stroke) =>
            new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse(geometry), Stroke = stroke, StrokeThickness = 1.65,
                StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round,
                StrokeLineJoin = PenLineJoin.Round, Width = 24, Height = 24,
                VerticalAlignment = VerticalAlignment.Center, HorizontalAlignment = HorizontalAlignment.Center
            };
        void Choice(string title, string desc, bool active, string glyph, Action select, bool recommended = false, Panel group = null)
        {
            var grid = new Grid();
            foreach (double w in new[] { group == null ? 57.0 : 46, 0, 24 }) grid.ColumnDefinitions.Add(new ColumnDefinition
            {
                Width = w == 0 ? new GridLength(1, GridUnitType.Star) : new GridLength(w)
            });
            grid.Children.Add(new Border
            {
                Width = group == null ? 41 : 36, Height = group == null ? 41 : 36,
                CornerRadius = new CornerRadius(11), HorizontalAlignment = HorizontalAlignment.Left,
                Background = Ink(active ? "#17695F" : "#EFF3EF"),
                Child = Symbol(glyph, active ? Brushes.White : Ink("#496B66"))
            });
            var body = new StackPanel();
            var label = new WrapPanel();
            label.Children.Add(Text(title, 16, "#183C3A", true));
            if (recommended) label.Children.Add(new Border
            {
                Background = Ink("#F7EACB"), CornerRadius = new CornerRadius(5),
                Padding = new Thickness(7, 1, 7, 2), Margin = new Thickness(9, 1, 0, 0),
                Child = Text("推荐", 12, "#785622", true)
            });
            body.Children.Add(label);
            var note = Text(desc, 13, "#4C6766"); note.Margin = new Thickness(0, 5, 4, 0);
            body.Children.Add(note); Grid.SetColumn(body, 1); grid.Children.Add(body);
            var check = new Border
            {
                Width = 20, Height = 20, CornerRadius = new CornerRadius(10),
                BorderBrush = Ink(active ? "#14665D" : "#B6C7C0"), BorderThickness = new Thickness(1),
                Background = active ? Ink("#14665D") : Brushes.Transparent,
                Child = active ? new System.Windows.Shapes.Path {
                    Data = Geometry.Parse("M4,9 L8,13 14,5.5"), Stroke = Brushes.White, StrokeThickness = 2,
                    StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round, StrokeLineJoin = PenLineJoin.Round
                } : null
            };
            Grid.SetColumn(check, 2); grid.Children.Add(check);
            var b = Btn("", select); b.Content = grid; b.HorizontalContentAlignment = HorizontalAlignment.Stretch;
            b.Tag = "choice";
            b.Padding = group == null ? new Thickness(16, 14, 16, 14) : new Thickness(13, 13, 11, 13);
            b.Background = Ink(active ? "#E8F3ED" : "#FFFFFF"); b.BorderBrush = Ink(active ? "#378579" : "#DCE4DF");
            System.Windows.Automation.AutomationProperties.SetName(b, title + (active ? "，已选中" : ""));
            if (group == null) Add(b, 10);
            else { b.Margin = new Thickness(5); group.Children.Add(b); }
            if (active && samePage && MotionEnabled) SelectChoice(b, check);
        }
        TextBox Field(string name, string value, Action<string> change, string browse = "")
        {
            Add(Text(name, 13, "#365857", true), 5);
            var line = new DockPanel();
            var box = new TextBox { Text = value };
            System.Windows.Automation.AutomationProperties.SetName(box, name);
            box.TextChanged += (_, __) => change(box.Text.Trim());
            if (browse != "")
            {
                Add(new Border { Style = (Style)window.FindResource("FieldFrame"), Child = line }, 12);
                box.Background = Brushes.Transparent;
                box.BorderThickness = new Thickness(0);
                box.Padding = new Thickness(8, 6, 8, 6);
                bool useFile = browse == "file" || browse == "pack" || browse == "access";
                var icon = Symbol(useFile
                    ? "M6,3 H14 L19,8 V21 H6 Z M14,3 V8 H19 M9,12 H16 M9,16 H14"
                    : "M2,7 Q2,5 4,5 H10 L12,7 H20 Q22,7 22,9 V18 Q22,20 20,20 H4 Q2,20 2,18 Z M2,10 H22", Ink("#527B72"));
                icon.Margin = new Thickness(12, 0, 0, 0);
                icon.RenderTransformOrigin = new Point(.5, .5);
                icon.RenderTransform = new ScaleTransform(.8, .8);
                line.Children.Add(icon);
                var b = Btn("浏览", () =>
                {
                    if (useFile)
                    {
                        var d = new Microsoft.Win32.OpenFileDialog { Filter = browse == "access"
                            ? "快速安装凭证 (*.glrkey)|*.glrkey" : browse == "pack"
                            ? "个人离线包 (*.glrpack)|*.glrpack" : "运行配置 (*.json)|*.json" };
                        if (d.ShowDialog(window) == true) box.Text = d.FileName;
                    }
                    else using (var d = new Forms.FolderBrowserDialog { Description = name, ShowNewFolderButton = true })
                        {
                            if (d.ShowDialog() == Forms.DialogResult.OK)
                                box.Text = browse == "install" ? Path.Combine(d.SelectedPath, "Genshin Lore Research") : d.SelectedPath;
                        }
                });
                b.Tag = "compact"; b.FontSize = 13;
                b.Background = Ink("#E8F0EC"); b.Foreground = Ink("#1A6158");
                b.Padding = new Thickness(15, 4, 15, 4);
                DockPanel.SetDock(b, Dock.Right); b.Margin = new Thickness(0, 5, 5, 5); line.Children.Add(b);
            }
            else Add(line, 12);
            line.Children.Add(box); return box;
        }
        TextBox Readonly(string text, int height) => Add(new TextBox
        {
            IsReadOnly = true,
            Text = text,
            TextWrapping = TextWrapping.Wrap,
            VerticalContentAlignment = VerticalAlignment.Top,
            MaxHeight = height,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        });
        void ShowStep(int n)
        {
            step = n;
            Buttons(n == 0 ? (editing && Desktop && File.Exists(opt.config) ? "返回研究" : "退出") : "上一步",
                () => { if (n != 0) ShowStep(n - 1); else if (editing && Desktop && File.Exists(opt.config)) Reload(); else window.Close(); },
                n == 3 ? (installed ? "保存并应用" : "开始安装") : "下一步  →", async () =>
                {
                    Validate(n);
                    if (n == 3) await Install(); else ShowStep(n + 1);
                });
            if (n == 0) ModePage();
            if (n == 1) DataPage();
            if (n == 2) ClientPage();
            if (n == 3) ReviewPage();
            if (samePage && MotionEnabled && (n == 1 || n == 2))
            {
                // Keep existing choices fixed while their dependent fields appear.
                int start = n == 1 ? 1 : (Mcp ? 5 : 1);
                for (int i = start; i < page.Children.Count; i++)
                    Reveal((FrameworkElement)page.Children[i], 0, 9, 230);
            }
        }
        void Reload()
        {
            opt = Json.Deserialize<Options>(File.ReadAllText(Path.Combine(root, Settings)));
            RestoreKey(); Research();
        }
        void RestoreKey()
        {
            try { sessionKey = opt.Decode(); }
            catch
            {
                sessionKey = opt.secret = ""; opt.ai = false;
                MessageBox.Show("无法用当前账户和服务地址解密密钥，已切换为本地检索。请在设置中重新填写。");
            }
        }
        void ModePage()
        {
            Title("你想怎样研究剧情？", "三种方式共用本地证据库。安装后也可以重新设置。");
            string[] notes = {"在独立窗口里查原文、看出处，也可以接入 AI 提问。",
                "用 Codex、Claude Code 或其他 MCP 客户端调用本地工具。",
                "同时使用独立研究窗口和已有客户端，只需准备一份数据。"};
            string[] icons = {
                "M12,6 Q7,3 2,5 V19 Q7,17 12,20 Q17,17 22,19 V5 Q17,3 12,6 V20",
                "M9,15 L15,9 M8,10 L5,13 A4.25,4.25 0 0 0 11,19 L14,16 M10,8 L13,5 A4.25,4.25 0 0 1 19,11 L16,14",
                "M2,7 L12,2 22,7 12,12 Z M2,12 L12,17 22,12 M2,17 L12,22 22,17"
            };
            for (int i = 0; i < 3; i++)
            {
                int index = i;
                if (installed && !File.Exists(Node(root)) && i != 1) continue;
                Choice(Modes[i], notes[i], opt.mode == Ids[i], icons[i],
                    () => { opt.mode = Ids[index]; ShowStep(0); }, i == 0);
            }
            if (!installed)
            {
                Field("安装到新目录", root, s => root = s, "install");
                Add(Check("在桌面创建快捷方式", opt.shortcut, b => opt.shortcut = b));
            }
            else Hint("当前目录   " + root + (File.Exists(Node(root)) ? "" : "\n需要独立助手时，请用安装包另选新目录。"));
        }
        void DataPage()
        {
            Title("准备研究数据", "程序与资料可以分开存放。确认安装后才会开始下载。");
            var group = Add(new System.Windows.Controls.Primitives.UniformGrid { Columns = 2 });
            group.Margin = new Thickness(-5, -5, -5, 11);
            void DataChoice(string id, string title, string desc, string glyph) =>
                Choice(title, desc, opt.dataMode == id, glyph, () => { opt.dataMode = id; ShowStep(1); }, group: group);
            DataChoice("build", "本机构建 7.3", "按清单下载，在本机建库。",
                "M3,7 L12,3 21,7 12,11 Z M3,12 L12,16 21,12 M3,17 L12,21 21,17");
            DataChoice("existing", "使用已有数据库", "核验并连接本机资料。",
                "M4,6 A8,3 0 1 0 20,6 A8,3 0 1 0 4,6 V18 A8,3 0 0 0 20,18 V6 M4,12 A8,3 0 0 0 20,12");
            DataChoice("quick", "在线快速安装", "加密下载，支持断点续传。",
                "M6,17 H5 A4,4 0 0 1 5,9 A7,7 0 0 1 18.5,8 A4.6,4.6 0 0 1 19,17 H18 M12,10 V21 M8.5,17.5 L12,21 15.5,17.5");
            DataChoice("pack", "导入个人离线包", "从本地文件恢复，无需联网。",
                "M3,8 L12,3 21,8 12,13 Z M3,8 V17 L12,22 21,17 V8 M12,13 V22 M7,6 L16,11");
            if (opt.dataMode == "later")
                Choice("稍后准备", "仅安装程序，暂时无法查询，也不会修改客户端配置。", true,
                    "M3,12 A9,9 0 1 0 21,12 A9,9 0 1 0 3,12 M12,6 V12 L16,14", () => { });
            else Other("稍后准备", () => { opt.dataMode = "later"; ShowStep(1); });
            if (opt.dataMode == "quick") QuickFields();
            if (opt.dataMode == "pack")
            {
                Field("个人离线包  ·  仅选择自己制作的可信文件", packPath, s => packPath = s, "pack");
                Field("资料存放目录", opt.dataDir, s => opt.dataDir = s, "folder");
                Hint("将在所选目录中新建 offline-7.3 文件夹，已有资料不会被覆盖。");
            }
            if (opt.dataMode == "existing")
            {
                Field("运行配置", opt.config, s => opt.config = s, "file");
                if (installed)
                {
                    Add(Btn("导出个人离线包", () => { _ = Guard(ExportPack); }));
                    Hint("仅支持新版程序在本机完整核验过的构建。离线包含原文和本地构建路径，请勿公开分享。");
                }
            }
            if (opt.dataMode == "build")
            {
                if (!Detected("git"))
                {
                    Hint("未检测到 Git。请安装 Git for Windows 后重新打开程序，再开始构建。");
                    Add(Btn("打开 Git 官方下载页", () => Process.Start("https://git-scm.com/downloads/win")));
                }
                Field("数据与缓存目录", opt.dataDir, s => opt.dataDir = s, "folder");
                Add(Check("额外下载并校验向量模型，构建语义索引", opt.semantic, b => opt.semantic = b, true));
                Add(Text("完整构建建议预留 39 GB。关闭时仅构建基础库，默认按字面检索。", 13, "#516D6B"), 0);
            }
        }
        static Border Segments(params RadioButton[] choices)
        {
            var grid = new System.Windows.Controls.Primitives.UniformGrid { Rows = 1, Columns = choices.Length };
            foreach (var choice in choices) grid.Children.Add(choice);
            return new Border { Child = grid, Background = Ink("#E5EBE7"), Padding = new Thickness(4),
                CornerRadius = new CornerRadius(10) };
        }
        void ModelFields()
        {
            var presets = new[] {
                (name: "DeepSeek", url: "https://api.deepseek.com", model: "deepseek-flash"),
                (name: "OpenAI", url: "https://api.openai.com/v1", model: "gpt-4.1-mini"),
                (name: "本机接口", url: "http://127.0.0.1:11434/v1", model: ""),
                (name: "自定义", url: "", model: "")
            };
            var tabs = presets.Select(p => new RadioButton { Content = p.name }).ToArray();
            var chat = new RadioButton { Name = "ChatProtocol", Content = "Chat Completions" };
            var responses = new RadioButton { Name = "ResponsesProtocol", Content = "Responses" };
            int SelectedPreset()
            {
                var index = Array.FindIndex(presets, p => p.url == opt.baseUrl.TrimEnd('/'));
                return index < 0 ? presets.Length - 1 : index;
            }
            void RefreshSelection()
            {
                tabs[SelectedPreset()].IsChecked = true;
                chat.IsChecked = opt.Protocol() == Options.Chat;
                responses.IsChecked = opt.Protocol() == Options.Responses;
            }
            Add(Segments(tabs), 12);
            var model = new ModelPicker((ControlTemplate)window.FindResource("ModelList"), opt);
            var address = Field("服务地址  ·  填写基础地址，无需追加协议路径", opt.baseUrl, s =>
            {
                if (s != opt.baseUrl) { sessionKey = ""; keyBox?.Clear(); }
                opt.baseUrl = s;
                RefreshSelection();
            });
            address.Name = "ModelAddress";
            var row = Add(new DockPanel(), 12);
            var label = Text("接口协议", 13, "#365857", true);
            label.VerticalAlignment = VerticalAlignment.Center;
            label.Margin = new Thickness(0, 0, 16, 0);
            row.Children.Add(label);
            row.Children.Add(Segments(chat, responses));
            chat.Checked += (_, __) => { if (opt.Protocol() != Options.Chat) opt.apiProtocol = Options.Chat; };
            responses.Checked += (_, __) => { if (opt.Protocol() != Options.Responses) opt.apiProtocol = Options.Responses; };
            Add(Text("API 密钥  ·  仅保存在当前 Windows 账户下，修改服务地址后需重新填写", 13), 5);
            keyBox = Add(new PasswordBox { Password = sessionKey });
            System.Windows.Automation.AutomationProperties.SetName(keyBox, "API 密钥");
            keyBox.PasswordChanged += (_, __) => sessionKey = keyBox.Password;
            AddModelPicker(model, address, keyBox);
            for (int i = 0; i < tabs.Length; i++)
            {
                int index = i;
                tabs[i].Checked += (_, __) =>
                {
                    if (index == SelectedPreset()) return;
                    var preset = presets[index];
                    opt.apiProtocol = null;
                    address.Text = preset.url;
                    model.Text = preset.model;
                    if (preset.url == "") address.Focus();
                };
            }
            RefreshSelection();
        }
        void ClientPage()
        {
            Title(Desktop && Mcp ? "连接助手与模型" : Desktop ? "研究模式" : "选择客户端",
                "设置保存在本机。仅选择 AI 研究时才向模型服务发送问题、会话与检索材料。");
            if (Mcp)
            {
                Add(Text("项目级连接", 15, "#193C39", true));
                var row = Add(new WrapPanel());
                foreach (var c in new[] { "codex", "claude", "generic" })
                {
                    var label = c == "codex" ? "Codex" : c == "claude" ? "Claude Code" : "通用 JSON";
                    if (c != "generic" && Detected(c)) label += " · 已检测";
                    row.Children.Add(Check(label, opt.clients.Contains(c), b =>
                    {
                        opt.clients = b ? opt.clients.Concat(new[] { c }).ToArray() : opt.clients.Where(t => t != c).ToArray();
                    }));
                }
                Field("目标项目目录", opt.project, s => opt.project = s, "folder");
                Hint("只修改所选项目，写入前可预览。已有文件会备份，同名冲突会停止。通用 JSON 供手动复制。");
            }
            if (Desktop)
            {
                Add(Check("启用 AI 研究", opt.ai, b => { opt.ai = b; ShowStep(2); }, true));
                if (!opt.ai) Hint("无需密钥。支持关键词检索、回读和出处核验，随时可以在设置中启用 AI。");
                else
                {
                    ModelFields();
                    Hint(installed ? "测试会向所填接口发送一条简短请求，可能产生费用。" : "安装完成后可以测试模型连接。");
                    if (installed) Other("测试连接", () => { _ = Guard(TestModel); });
                }
            }
        }
        PasswordBox keyBox;
        static void Require(bool ok, string error) { if (!ok) throw new InvalidOperationException(error); }
        static bool Absolute(string path) => path.Length >= 3 && path[1] == ':' && (path[2] == '\\' || path[2] == '/');
        void Validate(int n)
        {
            if (n == 0 && !installed)
            {
                Require(Absolute(root), "请指定本地磁盘上的新安装目录。");
                root = Path.GetFullPath(root).TrimEnd('\\');
                Require(!Directory.Exists(root) && !File.Exists(root) && root.Length > 3, "请选择尚未使用的新目录。");
            }
            if (n == 1)
            {
                if (opt.dataMode == "build")
                {
                    Require(Detected("git"), "请先安装 Git for Windows，或选择稍后准备。");
                    Require(Absolute(opt.dataDir), "请指定本地数据目录。");
                    opt.config = Path.Combine(opt.dataDir, @"rebuilt-7.3-v2\runtime-config.json");
                }
                else if (opt.dataMode == "quick") ValidateQuick();
                else if (opt.dataMode == "pack")
                {
                    Require(Absolute(packPath) && File.Exists(packPath) &&
                        String.Equals(Path.GetExtension(packPath), ".glrpack", StringComparison.OrdinalIgnoreCase),
                        "请选择自己导出的 .glrpack 文件。");
                    Require(Absolute(opt.dataDir), "请指定本地资料目录。");
                    var location = Path.Combine(opt.dataDir, "offline-7.3");
                    Require(!Directory.Exists(location) && !File.Exists(location),
                        "此目录已有离线资料，请直接连接已有数据库或另选目录。");
                    opt.config = Path.Combine(location, "runtime-config.json");
                }
                else if (opt.dataMode == "existing") Require(Absolute(opt.config) && File.Exists(opt.config), "请选择有效的运行配置文件。");
                else opt.config = "";
            }
            if (n == 2)
            {
                if (Mcp)
                {
                    if(opt.dataMode=="later" && opt.clients.Length==0) opt.clients=new[]{"generic"};
                    Require(opt.clients.Length > 0, "请至少选择一个客户端或通用 JSON。");
                    if (opt.dataMode!="later" && opt.clients.Any(c => c != "generic"))
                        Require(Absolute(opt.project) && Directory.Exists(opt.project), "请指定已有的项目目录。");
                }
                if (Desktop && opt.ai) ValidateModel();
            }
        }
        Uri ValidateEndpoint()
        {
            Require(Uri.TryCreate(opt.baseUrl, UriKind.Absolute, out var url) && url.UserInfo == "" &&
                url.Query == "" && url.Fragment == "" && !opt.baseUrl.Contains("\\"),
                "请填写服务基础地址，不要包含凭据、查询参数或片段。");
            bool local = url.Host == "localhost" || url.Host == "127.0.0.1" || url.Host == "[::1]";
            Require(url.Scheme == "https" || (local && url.Scheme == "http"), "请填写 HTTPS 或本机 HTTP 服务地址。");
            Require(local || !string.IsNullOrWhiteSpace(sessionKey), "请先填写 API 密钥。");
            return url;
        }
        void ValidateModel()
        {
            ValidateEndpoint();
            Require(opt.Protocol() == Options.Chat || opt.Protocol() == Options.Responses, "请选择接口协议。");
            Require(!string.IsNullOrWhiteSpace(opt.model), "请填写模型名称。");
            opt.model = opt.model.Trim();
        }
        void ReviewPage()
        {
            Title(installed ? "确认设置" : "准备安装", "核对以下选择，程序与研究数据可以分别存放。");
            Add(Text(Modes[Array.IndexOf(Ids, opt.mode)], 16, "#16483F", true)); Hint(root);
            Add(Text(opt.dataMode == "later" ? "稍后准备数据" : opt.dataMode == "existing" ? "核验已有数据库" :
                opt.dataMode == "quick" ? "在线快速安装  ·  " + (opt.semantic ? "基础资料与语义检索" : "仅基础资料") :
                opt.dataMode == "pack" ? "导入并核验个人离线包" :
                opt.semantic ? "下载来源和模型，构建基础库与语义索引" : "下载来源并构建基础库", 15, "#16483F", true));
            if (opt.dataMode == "quick")
            {
                Hint(DownloadSize() + "     ·     " + accessBase);
                Hint("建议预留 22 GB。已有的分块会先核验，无需重复下载。资料只在本机解密。");
            }
            if (opt.dataMode == "pack") Hint(packPath);
            Hint(opt.config == "" ? "本次不会下载数据或修改客户端。" : opt.config);
            if (Desktop)
            {
                Add(Text(opt.ai ? "AI 研究  ·  " + opt.model : "本地检索", 15, "#16483F", true));
                Hint(opt.ai ? opt.baseUrl + "  ·  " + (opt.Protocol() == Options.Responses ? "Responses" : "Chat Completions")
                            : "不会调用外部模型。");
            }
            if (Mcp)
            {
                Add(Text("项目连接  ·  " + string.Join(" / ", opt.clients), 15, "#16483F", true));
                Hint((opt.clients.Any(c => c != "generic") ? opt.project : "通用 JSON 仅供复制") +
                    (opt.config == "" ? "\n数据就绪后再连接。" : "\n程序只会写入你确认的项目配置。"));
            }
            Hint("项目源码采用 Apache-2.0 许可。第三方依赖、游戏数据和模型各自适用原许可。");
        }
    }
}
