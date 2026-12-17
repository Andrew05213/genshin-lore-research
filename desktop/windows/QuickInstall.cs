using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using static Lore.Distribution;

namespace Lore
{
    partial class Wizard
    {
        const string AccessName = "Genshin-Lore-Research-7.3.glrkey";
        string accessPath = "", accessHash = "", accessBase = "";
        long basicBytes, extraBytes;
        bool? quickSemantic;
#if SMOKE
        byte[] sampleTicket;
#endif

        // Only keep the fields needed to preview the download. The setup backend
        // independently validates the file and matches its hash before connecting.
        bool AccessPreview()
        {
            accessHash = accessBase = "";
            basicBytes = extraBytes = 0;
            try
            {
                if (!Absolute(accessPath) || !accessPath.EndsWith(".glrkey", StringComparison.OrdinalIgnoreCase))
                    return false;
                byte[] bytes;
#if SMOKE
                if (sampleTicket != null) bytes = sampleTicket;
                else
#endif
                using (var stream = File.OpenRead(accessPath))
                {
                    if (stream.Length == 0 || stream.Length > 4096) return false;
                    using (var reader = new BinaryReader(stream)) bytes = reader.ReadBytes((int)stream.Length);
                }
                var ticket = Json.Deserialize<Dictionary<string, object>>(Utf8.GetString(bytes).TrimStart('\uFEFF'));
                if ((string)ticket["format"] != "glr-quick-7.3-v1" ||
                    !Regex.IsMatch((string)ticket["key"], @"\A[0-9a-f]{64}\z")) return false;
                var origin = (string)ticket["base"];
                if (origin.Length > 1024 || !Regex.IsMatch(origin, @"\A[A-Za-z0-9:/._~\[\]-]+\z") ||
                    !Uri.TryCreate(origin, UriKind.Absolute, out var uri) || uri.UserInfo != "" ||
                    uri.Query != "" || uri.Fragment != "" || uri.Port == 0 ||
                    !(uri.Scheme == "https" || (uri.Scheme == "http" && (uri.Host == "127.0.0.1" || uri.Host == "[::1]"))))
                    return false;
                long basic = Convert.ToInt64(ticket["basicBytes"]), more = Convert.ToInt64(ticket["extraBytes"]);
                if (basic <= 0 || basic > (64L << 30) || more < 0 || more > (64L << 30)) return false;
                using (var sha = SHA256.Create())
                    accessHash = BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
                accessBase = origin;
                basicBytes = basic;
                extraBytes = more;
                return true;
            }
            // Parser messages can quote the input. Never display or log them.
            catch (Exception) { return false; }
        }

        string DownloadSize() => $"完整下载量  {(basicBytes + (opt.semantic ? extraBytes : 0)) / 1e9:F2} GB";

        void QuickFields()
        {
            var access = Field("下载凭证  ·  请使用可信来源单独提供的 .glrkey", accessPath, s => accessPath = s, "access");
            access.Name = "AccessFile";
            Field("资料与下载缓存目录", opt.dataDir, s => opt.dataDir = s, "folder");
            var row = Add(new DockPanel(), 5);
            var size = Text("", 14, "#17695F", true);
            size.VerticalAlignment = VerticalAlignment.Center;
            size.TextAlignment = TextAlignment.Right;
            var more = Check("一并下载语义索引和模型", false, b => {
                quickSemantic = opt.semantic = b;
                size.Text = DownloadSize();
            }, true);
            more.Name = "QuickSemantic";
            row.Children.Add(more);
            row.Children.Add(size);
            var note = Add(Text("", 13, "#516D6B"), 0);
            void Refresh()
            {
                bool valid = AccessPreview();
                more.IsEnabled = valid && extraBytes > 0;
                more.IsChecked = opt.semantic = more.IsEnabled && (quickSemantic ?? true);
                size.Text = valid ? DownloadSize() : "";
                note.Text = !valid ? (accessPath.Length == 0 ?
                    "还没有凭证？可选择本机构建、使用已有资料，或稍后准备。" :
                    "暂时无法读取此凭证，请检查文件和版本。") :
                    (extraBytes == 0 ? "此凭证仅含基础资料。" : "") +
                    "下载自 " + new Uri(accessBase).Authority + "  ·  凭证仅在本机读取";
            }
            access.TextChanged += (_, __) => Refresh();
            Refresh();
        }

        void ValidateQuick()
        {
            string previous = accessHash;
            Require(AccessPreview() && previous == accessHash, "请检查下载凭证。文件变更后需要重新选择。");
            Require(!opt.semantic || extraBytes > 0, "此凭证仅包含基础资料，请关闭语义检索。");
            Require(Absolute(opt.dataDir), "请指定本地资料目录。");
            var location = Path.Combine(opt.dataDir, opt.semantic ? "quick-7.3" : "quick-7.3-basic");
            Require(!Directory.Exists(location) && !File.Exists(location),
                "此目录已有快速安装资料，请使用已有数据库或另选目录。");
            opt.config = Path.Combine(location, "runtime-config.json");
        }
    }
}
