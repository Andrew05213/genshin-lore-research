using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using static Lore.Distribution;

namespace Lore
{
    partial class Wizard
    {
        public sealed class EarlyHit
        {
            public string source { get; set; }
            public string text { get; set; }
        }
        public sealed class EarlyPage
        {
            public EarlyHit[] hits { get; set; }
            public bool more { get; set; }
            public string commit { get; set; }
        }

        static async Task<EarlyPage> SearchDuringSetup(string app, string dataDir, string query,
                                                        int offset, CancellationToken token)
        {
            EarlyPage result = null;
            // A separate local process keeps both query and results out of the setup log.
            await Run(app, false, new { action = "earlySearch", dataDir, query, offset }, line =>
            {
                if (line.StartsWith("GLR_RESULT="))
                    result = Json.Deserialize<EarlyPage>(line.Substring(11));
            }, token);
            if (result?.hits == null || result.commit?.Length != 40)
                throw new InvalidDataException("未收到本地检索结果。");
            return result;
        }

        Border EarlySearchPanel()
        {
            var content = new StackPanel();
            var card = new Border { Child = content, Visibility = Visibility.Collapsed,
                BorderBrush = Ink("#CFDED7"), BorderThickness = new Thickness(1),
                Background = Ink("#FCFDFC"), CornerRadius = new CornerRadius(14),
                Padding = new Thickness(19, 15, 19, 13) };
            content.Children.Add(Text("安装中也能查原文", 16, "#17463F", true));
            content.Children.Add(Text("搜索简中 TextMap 中的字词。对白上下文、关联和 MCP 将在安装完成后开放。", 13, "#516D6B"));
            var row = new DockPanel { Margin = new Thickness(0, 12, 0, 8) };
            content.Children.Add(row);
            var input = new TextBox { MaxLength = 100, Name = "EarlyKeyword" };
            System.Windows.Automation.AutomationProperties.SetName(input, "搜索简中原文");
            var submit = new Button { Content = "查原文", Margin = new Thickness(9, 0, 0, 0),
                Background = Ink("#186B5E"), Foreground = Ink("#FFFFFF") };
            DockPanel.SetDock(submit, Dock.Right);
            row.Children.Add(submit);
            row.Children.Add(input);
            var info = Text("试试「往生堂」或「风花节」", 13, "#516D6B");
            content.Children.Add(info);
            var results = new StackPanel();
            content.Children.Add(results);
            var pages = new WrapPanel { Visibility = Visibility.Collapsed };
            var prev = new Button { Content = "上一页" };
            var more = new Button { Content = "下一页", Margin = new Thickness(9, 0, 0, 0) };
            pages.Children.Add(prev);
            pages.Children.Add(more);
            content.Children.Add(pages);
            int offset = 0, after = 0;
            string previousQuery = null;
            CancellationTokenSource pending = null;
            card.Unloaded += (_, __) => pending?.Cancel();
            async Task Search(int start)
            {
                if (pending != null) return;
                string query = input.Text.Trim();
                if (query.Length == 0) { input.Focus(); return; }
                if (query != previousQuery) start = 0;
                pending = new CancellationTokenSource();
                submit.IsEnabled = input.IsEnabled = false;
                info.Text = "正在核对来源并搜索…";
                pages.Visibility = Visibility.Collapsed;
                results.Children.Clear();
                try
                {
                    var data = await SearchDuringSetup(root, opt.dataDir, query, start, pending.Token);
                    offset = start;
                    after = offset + data.hits.Length;
                    previousQuery = query;
                    info.Text = after == offset ? "当前简中原文中没有匹配项。" :
                        $"第 {offset + 1}–{after} 条   ·   7.3   /   {data.commit.Substring(0, 8)}   ·   按来源位置排列";
                    foreach (var hit in data.hits)
                    {
                        results.Children.Add(new Border { BorderBrush = Ink("#DEE8E3"),
                            BorderThickness = new Thickness(0, 1, 0, 0), Margin = new Thickness(0, 10, 0, 4),
                            Padding = new Thickness(0, 10, 0, 0), Child = Text(hit.text) });
                        results.Children.Add(Text(hit.source, 12, "#516D6B"));
                    }
                    prev.IsEnabled = start > 0;
                    more.IsEnabled = data.more;
                    if (prev.IsEnabled || more.IsEnabled) pages.Visibility = Visibility.Visible;
                }
                catch (OperationCanceledException) { }
                catch (Exception) { info.Text = "暂时无法核验或读取简中原文。安装仍会继续。"; }
                finally
                {
                    pending.Dispose();
                    pending = null;
                    submit.IsEnabled = input.IsEnabled = true;
                }
            }
            submit.Click += async (_, __) => await Search(0);
            input.KeyDown += async (_, e) =>
            {
                if (e.Key == Key.Enter) { e.Handled = true; await Search(0); }
            };
            prev.Click += async (_, __) => await Search(Math.Max(0, offset - 8));
            more.Click += async (_, __) => await Search(after);
            return card;
        }
    }
}
