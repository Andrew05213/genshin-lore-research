using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using static Lore.Distribution;

namespace Lore
{
    partial class Wizard
    {
        static Uri ModelsUrl(Uri endpoint)
        {
            string prefix = endpoint.AbsoluteUri.TrimEnd('/');
            if (endpoint.Host == "api.openai.com" && endpoint.AbsolutePath == "/") prefix += "/v1";
            return new Uri(prefix + "/models");
        }

        static string[] ModelIds(string json)
        {
            object rows;
            try { rows = Json.DeserializeObject(json); }
            catch (InvalidOperationException ex) { throw new FormatException("模型列表格式错误。", ex); }
            if (rows is Dictionary<string, object> body)
            {
                if (!body.TryGetValue("data", out rows)) body.TryGetValue("models", out rows);
            }
            if (!(rows is object[] entries)) throw new FormatException();
            var names = new HashSet<string>(StringComparer.Ordinal);
            foreach (var entry in entries)
            {
                object value = entry;
                if (entry is Dictionary<string, object> item) item.TryGetValue("id", out value);
                var id = (value as string)?.Trim();
                if (!string.IsNullOrEmpty(id) && !id.Any(char.IsControl)) names.Add(id);
            }
            return names.OrderBy(s => s, StringComparer.Ordinal).ToArray();
        }

        // Setup runs before Node is unpacked. Discovery needs only the service URL and key.
        static async Task<string[]> GetModels(Uri endpoint, string key, CancellationToken token)
        {
            using (var client = new HttpClient(new HttpClientHandler
            {
                AllowAutoRedirect = false, UseCookies = false, UseProxy = !endpoint.IsLoopback,
                SslProtocols = System.Security.Authentication.SslProtocols.None
            }) { Timeout = TimeSpan.FromSeconds(15), MaxResponseContentBufferSize = 2 * 1024 * 1024 })
            {
                client.DefaultRequestHeaders.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
                if (!string.IsNullOrWhiteSpace(key))
                    client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", key);
                using (var reply = await client.GetAsync(ModelsUrl(endpoint), token).ConfigureAwait(false))
                {
                    int status = (int)reply.StatusCode;
                    if (status == 401 || status == 403) throw new InvalidOperationException("请检查 API 密钥和访问权限。");
                    if (!reply.IsSuccessStatusCode) throw new InvalidOperationException($"模型列表请求失败（HTTP {status}）。");
                    return ModelIds(await reply.Content.ReadAsStringAsync().ConfigureAwait(false));
                }
            }
        }

        // The search box only narrows the candidates. Only an explicit choice changes the model.
        sealed class ModelPicker : Control
        {
            readonly Popup popup;
            readonly Button open;
            readonly TextBox editor, filter;
            readonly ListBox matches;
            readonly TextBlock count, hint, empty;
            string[] ids = Array.Empty<string>();
            public string Text { get => editor.Text; set => editor.Text = value; }

            public ModelPicker(ControlTemplate template, Options settings)
            {
                Name = "ModelPicker";
                Focusable = false;
                Template = template;
                ApplyTemplate();
                T Part<T>(string name) where T : class => (T)Template.FindName(name, this);
                popup = Part<Popup>("Choices");
                open = Part<Button>("OpenList");
                editor = Part<TextBox>("ModelName");
                filter = Part<TextBox>("ModelFilter");
                matches = Part<ListBox>("Matches");
                count = Part<TextBlock>("MatchCount");
                hint = Part<TextBlock>("FilterHint");
                empty = Part<TextBlock>("NoMatches");
                editor.Text = settings.model;
                editor.TextChanged += (_, __) => settings.model = editor.Text;
                editor.PreviewKeyDown += (_, e) =>
                {
                    if (ids.Length > 0 && (e.Key == Key.Down || e.Key == Key.F4 || e.SystemKey == Key.Down))
                    {
                        e.Handled = true;
                        Open();
                    }
                };
                open.Click += (_, __) => Open();
                filter.TextChanged += (_, __) => Filter();
                Part<Button>("ClearFilter").Click += (_, __) => { filter.Clear(); filter.Focus(); };
                popup.Opened += (_, __) => filter.Focus();
                popup.Child.PreviewKeyDown += Navigate;
                matches.PreviewMouseUp += (_, e) =>
                {
                    if (e.ChangedButton != MouseButton.Left) return;
                    var row = ItemsControl.ContainerFromElement(matches, e.OriginalSource as DependencyObject) as ListBoxItem;
                    if (row == null) return;
                    e.Handled = true;
                    Choose((string)row.Content);
                };
                SetList(null);
            }

            public void SetList(string[] values)
            {
                popup.IsOpen = false;
                ids = values ?? Array.Empty<string>();
                open.Visibility = ids.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
                matches.Height = Math.Min(5, ids.Length) * 36;
                ResetFilter();
            }

            public void Open()
            {
                if (ids.Length == 0) return;
                ResetFilter();
                popup.IsOpen = true;
            }

            void ResetFilter()
            {
                if (filter.Text.Length == 0) Filter();
                else filter.Clear();
            }

            void Filter()
            {
                var terms = filter.Text.Split((char[])null, StringSplitOptions.RemoveEmptyEntries);
                var found = terms.Length == 0 ? ids : ids.Where(id =>
                    terms.All(term => id.IndexOf(term, StringComparison.OrdinalIgnoreCase) >= 0)).ToArray();
                matches.ItemsSource = found;
                count.Text = $"{found.Length} / {ids.Length}";
                hint.Visibility = filter.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
                empty.Visibility = found.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
                if (found.Length == 0) return;
                int index = terms.Length == 0 ? Array.IndexOf(found, Text) : -1;
                matches.SelectedIndex = Math.Max(0, index);
                matches.ScrollIntoView(matches.SelectedItem);
            }

            void Choose(string id)
            {
                if (id != null) Text = id;
                popup.IsOpen = false;
                editor.Focus();
                editor.CaretIndex = editor.Text.Length;
            }

            void Navigate(object sender, KeyEventArgs e)
            {
                switch (e.Key)
                {
                    case Key.Escape: Choose(null); break;
                    case Key.Enter:
                        if (matches.SelectedItem is string selected) Choose(selected);
                        break;
                    case Key.Up:
                    case Key.Down:
                        if (matches.Items.Count > 0)
                        {
                            int next = matches.SelectedIndex + (e.Key == Key.Down ? 1 : -1);
                            matches.SelectedIndex = Math.Max(0, Math.Min(next, matches.Items.Count - 1));
                            matches.ScrollIntoView(matches.SelectedItem);
                        }
                        break;
                    default: return;
                }
                e.Handled = true;
            }
        }

        void AddModelPicker(ModelPicker picker, TextBox address, PasswordBox key)
        {
            Add(Text("模型名称  ·  可下拉搜索或直接输入", 13, "#365857", true), 5);
            var row = Add(new DockPanel(), 6);
            var fetch = new Button { Name = "GetModels", Content = "获取模型列表", MinWidth = 120,
                Padding = new Thickness(12, 8, 12, 8), Margin = new Thickness(10, 0, 0, 0),
                Background = Ink("#E3EFEB"), Foreground = Ink("#126357"), FontWeight = FontWeights.SemiBold };
            DockPanel.SetDock(fetch, Dock.Right);
            row.Children.Add(fetch);
            row.Children.Add(picker);
            var status = Add(Text("", 13, "#516D6B"), 5);
            status.Name = "ModelsStatus";
            status.Visibility = Visibility.Collapsed;
            CancellationTokenSource pending = null;
            void Reset()
            {
                pending?.Cancel();
                pending = null;
                picker.SetList(null);
                fetch.Content = "获取模型列表";
                status.Visibility = Visibility.Collapsed;
            }
            address.TextChanged += (_, __) => Reset();
            key.PasswordChanged += (_, __) => Reset();
            picker.Unloaded += (_, __) => Reset();
            fetch.Click += async (_, __) =>
            {
                if (pending != null) { Reset(); return; }
                using (var request = new CancellationTokenSource())
                {
                    pending = request;
                    fetch.Content = "取消获取";
                    status.Visibility = Visibility.Visible;
                    status.Text = "正在获取模型列表…";
                    status.Foreground = Ink("#516D6B");
                    try
                    {
                        var ids = await GetModels(ValidateEndpoint(), sessionKey, request.Token);
                        if (request.IsCancellationRequested) return;
                        picker.SetList(ids);
                        status.Text = ids.Length == 0 ? "服务未返回模型，可直接输入模型名称。" : $"已获取 {ids.Length} 个模型。";
                        if (ids.Length > 0 && picker.IsLoaded && fetch.IsKeyboardFocusWithin)
                        {
                            picker.Open();
                        }
                    }
                    catch (Exception ex)
                    {
                        if (request.IsCancellationRequested) return;
                        string message = ex is OperationCanceledException ? "请求超时。" :
                            ex is HttpRequestException ? "无法连接服务，请检查地址和网络。" :
                            ex is InvalidOperationException ? ex.Message : "无法读取模型列表。";
                        status.Text = message + "也可手动填写模型名称。";
                        status.Foreground = Ink("#964722");
                    }
                    finally
                    {
                        if (pending == request) { pending = null; fetch.Content = "获取模型列表"; }
                    }
                }
            };
        }
    }
}
