// Inspect the compiled application without opening windows, executing its entry point, or touching a game.
using System;
using System.IO;
using System.Text;
using System.Drawing;
using System.Threading;
using System.Reflection;
using System.Windows.Forms;
using System.Drawing.Imaging;
using System.Web.Script.Serialization;

class Inspect {
    const BindingFlags Instance = BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
    const BindingFlags Static = BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
    static object Construct(Type type,params object[] args){return Activator.CreateInstance(type,Instance,null,args,null);}
    [STAThread]
    public static int Main(string[] args) {
        try { Test(args);return 0; }
        catch(Exception e) { Console.Error.WriteLine(e.ToString());return 1; }
    }
    static void Test(string[] args){
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
        Application.ThreadException+=(s,e)=>{Console.Error.WriteLine(e.Exception.Message+"\n"+e.Exception.StackTrace);Environment.Exit(2);};
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var file=Path.GetFullPath(args[0]);
        var dest=Path.GetFullPath(args[1]);
        Directory.CreateDirectory(dest);
        var app=Assembly.LoadFrom(file);
        var identity=app.GetName().Version;
        if(identity.ToString()!="1.0.4.0")throw new Exception("Unexpected assembly version "+identity);
        var type=app.GetType("RuntimeFiles",true);var ui=app.GetType("Installer",true);
        var report=app.GetType("Report",true);var core=app.GetType("Core",true);
        var json=new JavaScriptSerializer();
        var resources=app.GetManifestResourceNames();
        Console.WriteLine(String.Join(", ",resources));
        bool full=Array.IndexOf(resources,"skin.gmpack")>=0;
        bool workshop=Array.IndexOf(resources,"program.zip")<0;
        if(workshop&&resources.Length!=0)throw new Exception("Workshop must not embed any managed resources");
        if(!full&&Array.IndexOf(resources,"portrait.png")>=0)throw new Exception("Private image in framework");
        string root;
        using(var process=(IDisposable)Construct(type)) {
            root=(string)type.GetField("Root",Instance).GetValue(process);
            core.GetField("Root",Static).SetValue(null,root);
            var pack=(string)type.GetProperty("DefaultPack",Instance).GetValue(process,null);
            if(full&&!File.Exists(pack))throw new Exception("Missing package");
            if(workshop) {
                if(root!=Path.GetDirectoryName(file)||pack!=Path.Combine(root,"Gemini皮肤.gmpack")||!File.Exists(pack))
                    throw new Exception("Workshop did not use the adjacent package");
                var notice=(string)type.GetMethod("Notice",Static).Invoke(null,null);
                if(!notice.Contains("HachiMic")||!notice.Contains("PYTHON SOFTWARE FOUNDATION"))
                    throw new Exception("Missing licenses");
            } else if(!full&&File.Exists(pack))throw new Exception("Test from a directory with no adjacent pack");
            if(!workshop)foreach(var f in Directory.GetFiles(root,"*",SearchOption.AllDirectories)){
                string to=Path.Combine(dest,"decoded",f.Substring(root.Length+1));
                Directory.CreateDirectory(Path.GetDirectoryName(to));File.Copy(f,to,false);
            }
            foreach(string name in new[]{"ready","update","blocked","missing","installed","repair","register","upgradeAndRegister","conflict"}){
                var r=Construct(report);
                Action<string,object> set=(k,v)=>report.GetProperty(k).SetValue(r,v,null);
                set("ok",name!="conflict");set("canInstall",name=="ready"||name=="update"||name=="blocked"||name=="upgradeAndRegister");
                set("canUninstall",name=="repair"||name=="installed");set("canRepair",name=="repair"||name=="register"||name=="upgradeAndRegister");
                set("registrationOnly",name=="register"||name=="upgradeAndRegister");
                set("writeBlocked",name=="blocked");set("packageVersion",identity.ToString(3));set("gameVersion","2.8.2 beta13");
                set("slot",name=="ready"?"可用第 1 格 · 7900":"第 10 格 · 7909");
                set("installedVersion",name=="ready"?"未安装":name=="update"||name=="upgradeAndRegister"?"1.0.1":identity.ToString(3));
                set("status",name=="installed"?"已安装":name=="conflict"?"存在冲突":name=="repair"?"需修复":"未安装");
                set("voiceAvailable",true);
                set("heightMode",name=="installed"?"fixed":"keep");
                set("heightText",name=="installed"?"跟随英雄的 Gemini 搭配改为 99%":"保留现有搭配");
                set("heightKey",name=="installed"?new string('c',64):"");
                set("message",name=="register"?"仅补回已有的姿态登记，保留原外观、语音和版本。":name=="conflict"?"同名皮肤来自其他来源，请核对后重试。":"检测到基米更新重置了姿态登记表，点击「修复」恢复本套姿态。");
                using(var window=(Form)Construct(ui,name=="missing"?"":@"D:\Games\HajimiMod",pack,pack)){
                    window.Icon=Icon.ExtractAssociatedIcon(file);
                    if(name!="missing")ui.GetMethod("Present",Instance).Invoke(window,new[]{r});
                    string actual=(string)ui.GetField("verb",Instance).GetValue(window);
                    string expected=!(full||workshop)?"pack":name=="missing"?"browse":name=="ready"||name=="update"||name=="upgradeAndRegister"?"install":name=="repair"||name=="register"?"repair":"check";
                    if(actual!=expected)throw new Exception("Unexpected action "+actual);
                    if((full||workshop) && name=="installed"){
                        if(ui.GetField("heightChoice",Instance)!=null)throw new Exception("Unexpected install-time switch");
                        if(ui.GetMethod("ShowLighting",Instance)==null)throw new Exception("Missing lighting diagnostic");
                        if(ui.GetMethod("HeightAvailable",Instance)==null)throw new Exception("Missing optional preset");
                        if(!(bool)ui.GetMethod("HeightAvailable",Instance).Invoke(window,null))throw new Exception("Height menu unavailable");
                    }
                    foreach(float s in new[]{1f,1.5f,2f}){
                        ui.GetMethod("ApplyScale",Instance).Invoke(window,new object[]{s});
                        var panel=window.RectangleToScreen(window.ClientRectangle);
                        var outer=window.Bounds;
                        foreach(Control ctl in window.Controls)if(!window.ClientRectangle.Contains(ctl.Bounds))throw new Exception("Overflow: "+ctl.Text);
                        using(var bmp=new Bitmap(outer.Width,outer.Height)){
                            window.DrawToBitmap(bmp,new Rectangle(Point.Empty,bmp.Size));
                            // A form that has never been shown does not paint its child HWNDs in WM_PRINT.
                            foreach(Control ctl in window.Controls){
                                if(Environment.GetEnvironmentVariable("INSPECT_TRACE")=="1")Console.WriteLine(name+" "+s+" "+ctl.GetType().Name);
                                IntPtr handle=ctl.Handle;
                                ctl.DrawToBitmap(bmp,new Rectangle(panel.X-outer.X+ctl.Left,panel.Y-outer.Y+ctl.Top,ctl.Width,ctl.Height));
                            }
                            using(var crop=bmp.Clone(new Rectangle(panel.X-outer.X,panel.Y-outer.Y,panel.Width,panel.Height),PixelFormat.Format32bppArgb))
                                crop.Save(Path.Combine(dest,name+"-"+(int)(s*100)+".png"),ImageFormat.Png);
                        }
                    }
                }
                if(!full&&!workshop)break;
            }
            if(args.Length>2&&(full||workshop)){
                var target=Path.GetFullPath(args[2]);
                if(!File.Exists(Path.Combine(target,".gemini-test")))throw new Exception("Fixture only");
                Environment.SetEnvironmentVariable("LOCALAPPDATA",Path.Combine(dest,"state"));
                var result=core.GetMethod("Invoke",Static).Invoke(null,new object[]{"check",target,true,pack});
                Console.WriteLine("Read-only "+report.GetProperty("status").GetValue(result,null)+" blocked="+report.GetProperty("writeBlocked").GetValue(result,null));
                if(!(bool)report.GetProperty("ok").GetValue(result,null))throw new Exception("Check failed");
            }
        }
        if(workshop){
            if(!File.Exists(Path.Combine(root,"manager.py")))throw new Exception("Workshop files were removed");
            Console.WriteLine("Workshop managed resources empty. Adjacent files retained.");
        }else{
            if(Directory.Exists(root))throw new Exception("Temporary runtime left behind");
            Console.WriteLine("Runtime cleanup passed.");
        }
    }
}
