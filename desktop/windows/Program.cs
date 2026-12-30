using System;
using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using static Lore.Distribution;

namespace Lore
{
    partial class Wizard
    {
        [STAThread]
        static int Main(string[] args)
        {
            try
            {
#if SMOKE
                if (args.Length==2 && args[0]=="--render") {
                    var demo=new Wizard(true);
                    demo.root=@"C:\Apps\Genshin Lore Research";
                    demo.opt.project=@"D:\Research";
                    demo.opt.dataDir=@"D:\Lore";
                    demo.opt.config=@"D:\Lore\rebuilt-7.3-v2\runtime-config.json";
                    demo.ShowStep(0);
                    demo.Snapshot(args[1],"mode");
                    demo.opt.mode="both";
                    demo.opt.clients=new[]{"codex"};
                    demo.opt.dataMode="build";
                    demo.ShowStep(1);demo.Snapshot(args[1],"data");
                    demo.opt.dataMode="pack";
                    demo.packPath=Path.Combine(@"D:\Research", PackName);
                    demo.ShowStep(1);demo.Snapshot(args[1],"offline");
                    demo.opt.dataMode="quick";
                    demo.accessPath=Path.Combine(@"D:\Research", AccessName);
                    demo.sampleTicket=Utf8.GetBytes(Json.Serialize(new {
                        format="glr-quick-7.3-v1", key=new string('0',64),
                        @base="https://files.example.com/library/7.3", basicBytes=3135358015L, extraBytes=428712369L
                    }));
                    demo.ShowStep(1);
                    Require(demo.opt.semantic && demo.accessHash.Length==64,"Quick access preview");
                    demo.Snapshot(args[1],"quick");
                    demo.Validate(1);
                    Require(demo.opt.config.EndsWith(@"quick-7.3\runtime-config.json"), "Complete quick config");
                    demo.ShowStep(3);demo.Snapshot(args[1],"quick-review");
                    demo.quickSemantic=false;
                    demo.ShowStep(1);demo.Validate(1);
                    Require(!demo.opt.semantic && demo.opt.config.EndsWith(@"quick-7.3-basic\runtime-config.json"), "Basic quick config");
                    demo.sampleTicket=null;
                    demo.opt.config=@"D:\Lore\rebuilt-7.3-v2\runtime-config.json";
                    demo.LogPage("正在安装", "可以最小化窗口，程序会继续准备数据。", out var update);
                    demo.pauseDownload.Visibility=Visibility.Visible;
                    update("GLR_PROGRESS=42 下载加密资料  ·  1.50 / 3.56 GB");
                    update("GLR_RATE=6.25 MB/s  ·  下载剩余约 05:30");
                    demo.Snapshot(args[1],"quick-download");
                    demo.pauseDownload.Visibility=Visibility.Collapsed;
                    update("GLR_PHASE=解压并核验离线资料");
                    update("GLR_PROGRESS=62 解压并核验离线资料");
                    demo.Snapshot(args[1],"progress");
                    update("GLR_PHASE=构建并核验来源库  ·  4 路构建");
                    foreach (string worker in new[] { "r0", "quest_sources", "core", "narrative" })
                        update("STARTED independent worker " + worker + " 1");
                    update("QUALIFIED narrative 1 15");
                    update("STARTED independent worker event_sources 2");
                    demo.Snapshot(args[1],"sources");
                    demo.opt.dataMode="build";
                    update("GLR_SEARCH_READY");
                    demo.Snapshot(args[1],"early-search");
                    demo.opt.ai=true;
                    demo.ShowStep(2);demo.Snapshot(args[1],"clients");
                    demo.ShowStep(3);demo.Snapshot(args[1],"review");
                    demo.Research();demo.Snapshot(args[1],"research");
                    demo.opt = Json.Deserialize<Options>("{\"baseUrl\":\"https://api.openai.com/v1\",\"ai\":true}");
                    demo.ShowStep(2);
                    System.Windows.Controls.RadioButton ProtocolButton(string name) =>
                        (System.Windows.Controls.RadioButton)LogicalTreeHelper.FindLogicalNode(demo.page, name);
                    Require(ProtocolButton("ResponsesProtocol").IsChecked == true, "Legacy OpenAI default");
                    var address = (System.Windows.Controls.TextBox)LogicalTreeHelper.FindLogicalNode(demo.page, "ModelAddress");
                    address.Text = "https://gateway.example/v1";
                    Require(ProtocolButton("ChatProtocol").IsChecked == true, "Custom default");
                    demo.keyBox.Password = "test-only";
                    ProtocolButton("ResponsesProtocol").IsChecked = true;
                    ProtocolButton("ChatProtocol").IsChecked = true;
                    Require(demo.opt.apiProtocol == Options.Chat, "Explicit Chat Completions");
                    ProtocolButton("ResponsesProtocol").IsChecked = true;
                    Require(demo.sessionKey == "test-only" && demo.opt.baseUrl == address.Text, "Protocol changed credentials");
                    address.Text = "https://gateway.example/api/v1";
                    Require(demo.sessionKey == "" && demo.opt.apiProtocol == Options.Responses, "Address change");
                    demo.opt.model = "example-model";
                    demo.opt = Json.Deserialize<Options>(Json.Serialize(demo.opt));
                    demo.ShowStep(2);
                    Require(ProtocolButton("ResponsesProtocol").IsChecked == true, "Saved protocol");
                    demo.Snapshot(args[1],"protocol");
                    Require(ModelsUrl(new Uri("https://api.openai.com")).AbsolutePath == "/v1/models", "OpenAI models path");
                    Require(ModelsUrl(new Uri(demo.opt.baseUrl)).AbsolutePath == "/api/v1/models", "Gateway models path");
                    var picker = (ModelPicker)LogicalTreeHelper.FindLogicalNode(demo.page, "ModelPicker");
                    var ids = ModelIds("{\"data\":[{\"id\":\"z\"},{\"id\":\"a\"},{\"id\":\"a\"},{\"id\":\" \"},null,{}]}");
                    Require(ids.Length == 2 && ids[0] == "a" && ids[1] == "z", "Invalid model list");
                    Require(ModelIds("{\"data\":[]}").Length == 0, "Empty models");
                    var editor = (System.Windows.Controls.TextBox)picker.Template.FindName("ModelName", picker);
                    var filter = (System.Windows.Controls.TextBox)picker.Template.FindName("ModelFilter", picker);
                    var matches = (System.Windows.Controls.ListBox)picker.Template.FindName("Matches", picker);
                    var many = new string[500];
                    for (int i = 0; i < many.Length; i++) many[i] = "demo-" + i;
                    many[497] = "Provider/Atlas-4-Mini";
                    many[499] = "other/atlas-large";
                    picker.SetList(many);
                    filter.Text = "ATLAS";
                    Require(matches.Items.Count == 2, "Case-insensitive filtering");
                    filter.Text = "  MINI   atlas ";
                    Require(matches.Items.Count == 1 && (string)matches.SelectedItem == many[497], "Multi-term filtering");
                    filter.Text = "nothing";
                    Require(matches.Items.Count == 0 && demo.opt.model == "example-model", "Filter overwrote the model");
                    filter.Clear();
                    Require(matches.Items.Count == 500, "Clear filter");
                    editor.Text = "my/private-model";
                    Require(demo.opt.model == editor.Text, "Typed model not applied");
                    demo.keyBox.Password = "new-fixture";
                    Require(matches.Items.Count == 0 && demo.opt.model == "my/private-model", "Stale list or lost text");
                    picker.SetList(ids);
                    ((System.Windows.Controls.TextBox)LogicalTreeHelper.FindLogicalNode(demo.page, "ModelAddress")).Text = "http://localhost:12345/v1";
                    Require(matches.Items.Count == 0 && demo.sessionKey == "" && demo.opt.model == "my/private-model", "Service switch");
                    demo.ValidateModel();
                    return 0;
                }
                if(args.Length==2 && args[0]=="--timed-online-install") {
                    // Explicit network smoke only. No personal project, model key or shortcut.
                    var dir=Path.GetFullPath(args[1]);
                    Require(!Directory.Exists(dir) && !File.Exists(dir), "New trial directory required");
                    Directory.CreateDirectory(dir);
                    var appDir=Path.Combine(dir,"app");
                    var dataDir=Path.Combine(dir,"library");
                    var demo=new Wizard(true);
                    demo.root=appDir;
                    demo.opt=new Options { mode="both",project=appDir,dataDir=dataDir,shortcut=false,
                        clients=new[]{"generic"},dataMode="build",semantic=true,
                        config=Path.Combine(dataDir,@"rebuilt-7.3-v2\runtime-config.json") };
                    var frame=new System.Windows.Threading.DispatcherFrame();
                    Exception failure=null;
                    demo.window.Dispatcher.BeginInvoke(new Action(async ()=>{
                        try {
                            await demo.Install();
                            Require(demo.heading.Text=="研究数据已就绪",demo.heading.Text);
                            Console.WriteLine("Ready in seconds: "+demo.installWatch.Elapsed.TotalSeconds);
                        } catch(Exception e) { failure=e; }
                        finally {frame.Continue=false;}
                    }));
                    System.Windows.Threading.Dispatcher.PushFrame(frame);
                    if(failure!=null) throw failure;
                    return 0;
                }
                if(args.Length==3 && args[0]=="--unpack") {
                    var demo=new Wizard(true);
                    demo.root=args[1];
                    demo.opt=new Options{mode=args[2],project=args[1],dataDir=args[1],shortcut=false,clients=new[]{"generic"}};
                    if (demo.Desktop)
                    {
                        demo.opt.ai = true;
                        demo.opt.baseUrl = "http://127.0.0.1:12345/custom/v1";
                        demo.opt.apiProtocol = Options.Responses;
                    }
                    var frame=new System.Windows.Threading.DispatcherFrame();
                    Exception failure=null;
                    demo.window.Dispatcher.BeginInvoke(new Action(async ()=>{
                        try {
                            demo.ShowStep(0);
                            for(int i=0;i<4;i++) await demo.forward();
                            Require(demo.heading.Text=="程序已就绪",demo.heading.Text);
                        } catch(Exception e) { failure=e; }
                        finally {frame.Continue=false;}
                    }));
                    System.Windows.Threading.Dispatcher.PushFrame(frame);
                    if(failure!=null) throw failure;
                    var o=Json.Deserialize<Options>(File.ReadAllText(Path.Combine(args[1],Settings)));
                    Require(o.mode==args[2] && o.config=="" && File.Exists(Node(args[1]))==(o.mode!="mcp"),"Mode mismatch");
                    if (demo.Desktop) Require(o.ai && o.Protocol() == Options.Responses && o.baseUrl == demo.opt.baseUrl, "Lost custom protocol");
                    var sample=new {action="preview",dataMode="existing",config=Path.Combine(args[1],"fixture.json"),
                        o.project,o.dataDir,semantic=false,clients=new[]{"generic"}};
                    bool ok=false;
                    Run(args[1],false,sample,s=>{
                        if(s.StartsWith("GLR_RESULT=") && s.Contains("serve_dialogue.py")) ok=true;
                    }).GetAwaiter().GetResult();
                    Require(ok,"No MCP preview returned");
                    var check=new Options();
                    check.secret=check.Encode("fixture-key");
                    Require(check.Decode()=="fixture-key" && !Json.Serialize(check).Contains("fixture-key"),"Key protection failed");
                    check.baseUrl="https://example.invalid";
                    try {
                        check.Decode();
                        throw new Exception("Key is not bound to the endpoint");
                    } catch(System.Security.Cryptography.CryptographicException) {}
                    return 0;
                }
                if(args.Length==3 && args[0]=="--probe-early") {
                    var result=SearchDuringSetup(args[1], args[2], "往生堂", 0, System.Threading.CancellationToken.None)
                        .GetAwaiter().GetResult();
                    Require(result.hits.Length>0 && Array.TrueForAll(result.hits,
                        hit=>hit.text.Contains("往生堂") && hit.source.StartsWith("TextMap/")), "Early search");
                    Console.WriteLine("Verified early matches = "+result.hits.Length+" at "+result.commit);
                    return 0;
                }
                if(args.Length==3 && args[0]=="--probe") {
                    var request=new {action="search",config=args[2],query="胡桃",python=Python(args[1])};
                    using(var stop=new System.Threading.CancellationTokenSource()) {
                        try {
                            Run(args[1],true,request,line=>stop.Cancel(),stop.Token).GetAwaiter().GetResult();
                            throw new Exception("Cancellation did not stop the request");
                        } catch(OperationCanceledException) { Console.WriteLine("Cancellation passed"); }
                    }
                    int count=0;
                    Run(args[1],true,request,s=>{
                        var reply=Json.Deserialize<System.Collections.Generic.Dictionary<string,string>>(s);
                        if(reply["type"]=="source" && reply["text"].Length>2 && reply["ref"].Length>0) count++;
                        else if(reply["type"]=="error") Console.Error.WriteLine(reply["text"]);
                    }).GetAwaiter().GetResult();
                    Require(count>0,"No verified bodies");
                    Console.WriteLine("Verified body count = "+count);
                    return 0;
                }
                throw new ArgumentException("Expected --render DIR or --unpack DIR both|mcp");
#else
                var app = new Application();
                return app.Run(new Wizard(false).window);
#endif
            }
            catch (Exception e)
            {
#if SMOKE
                Console.Error.WriteLine(e);
#else
                MessageBox.Show(e.Message, "Genshin Lore Research", MessageBoxButton.OK, MessageBoxImage.Error);
#endif
                return 1;
            }
        }
#if SMOKE
        void Snapshot(string dir,string name) {
            Directory.CreateDirectory(dir);
            var view=(FrameworkElement)window.Content;
            var size=new Size(910,620);
            view.Measure(size);view.Arrange(new Rect(size));view.UpdateLayout();
            var bitmap=new RenderTargetBitmap(910,620,96,96,PixelFormats.Pbgra32);
            bitmap.Render(view);
            var encoder=new PngBitmapEncoder();
            encoder.Frames.Add(BitmapFrame.Create(bitmap));
            using(var stream=File.Create(Path.Combine(dir,name+".png"))) encoder.Save(stream);
        }
#endif
    }
}
