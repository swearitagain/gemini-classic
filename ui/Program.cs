using System;
using System.IO;
using System.Linq;
using System.Diagnostics;
using System.Threading;
using System.Windows.Forms;

internal static class Program {
    [STAThread] static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        bool first;
        using (var gate=new Mutex(true,@"Local\GeminiClassic.OfflineInstaller",out first)){
            if(!first){
                MessageBox.Show("安装器正在运行。请回到已打开的窗口。","Gemini 皮肤安装器");
                return 1;
            }
            try {
                using(var files=new RuntimeFiles()){
                    Core.Root=files.Root;
                    var file=args.FirstOrDefault(a=>a.EndsWith(".gmpack",StringComparison.OrdinalIgnoreCase)&&File.Exists(a));
                    var pack=file==null?files.DefaultPack:Path.GetFullPath(file);
                    var app=args.Where(a=>Directory.Exists(a)||File.Exists(a)).Select(Core.FindApp).FirstOrDefault(a=>a.Length>0)??Core.Guess();
                    if(args.Contains("--launch-guard")&&app.Length>0&&pack.Length>0) {
                        var check=Core.Invoke("check",app,false,pack);
                        if(check.ok&&!check.writeBlocked&&!check.canInstall&&!check.canRepair&&check.status=="已安装"){
                            Process.Start(new ProcessStartInfo(Path.Combine(app,"NightreignModLauncher.exe")){
                                WorkingDirectory=app,UseShellExecute=false});
                            return 0;
                        }
                    }
                    using(var form=new Installer(app,pack,files.DefaultPack)) Application.Run(form);
                }
                return 0;
            } catch(Exception e) {
                MessageBox.Show("无法打开安装器。\r\n"+e.Message,"Gemini 皮肤安装器",MessageBoxButtons.OK,MessageBoxIcon.Error);
                return 1;
            } finally {gate.ReleaseMutex();}
        }
    }
}
