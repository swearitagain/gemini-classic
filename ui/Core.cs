using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Diagnostics;
using System.Web.Script.Serialization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Collections.Generic;

[assembly:AssemblyTitle("Gemini 皮肤安装器")]
[assembly:AssemblyProduct("Gemini皮肤")]
[assembly:AssemblyVersion(Build.Version+".0")]
[assembly:AssemblyFileVersion(Build.Version+".0")]

internal class Row {
    public string name {get;set;}
    public string state {get;set;}
    public string detail {get;set;}
}
internal class Report {
    public bool ok {get;set;}
    public string message {get;set;}
    public string app {get;set;}
    public string gameVersion {get;set;}
    public string installedVersion {get;set;}
    public string packageVersion {get;set;}
    public string status {get;set;}
    public string slot {get;set;}
    public bool voice {get;set;}
    public bool voiceAvailable {get;set;}
    public string heightMode {get;set;}
    public string heightText {get;set;}
    public string heightKey {get;set;}
    public string gpuMode {get;set;}
    public string gpuKey {get;set;}
    public bool writeBlocked {get;set;}
    public bool canInstall {get;set;}
    public bool canRepair {get;set;}
    public bool registrationOnly {get;set;}
    public bool canUninstall {get;set;}
    public bool canUndo {get;set;}
    public Row[] items {get;set;}
    public string[] logs {get;set;}
}
internal static class Core {
    internal static string Root;
    internal static string FindApp(string seed) {
        if (String.IsNullOrWhiteSpace(seed)) return "";
        try {
            string p = Path.GetFullPath(seed.Trim(' ', '"'));
            if(File.Exists(p)) p=Path.GetDirectoryName(p);
            foreach (string rel in new[]{".", "Launcher\\App", "App"}) {
                string candidate=Path.GetFullPath(Path.Combine(p,rel));
                if(File.Exists(Path.Combine(candidate,"NightreignModLauncher.exe")) &&
                   File.Exists(Path.Combine(candidate,@"Data\Runtime\release-version.json"))) return candidate;
            }
        } catch (Exception) {}
        return "";
    }
    internal static string Guess() {
        var info = new DirectoryInfo(AppDomain.CurrentDomain.BaseDirectory);
        for (int i=0;info!=null && i<5;i++,info=info.Parent) {
            string local=FindApp(info.FullName);
            if(local.Length!=0) return local;
        }
        // A portable launcher is often placed beside the game shortcut.
        var desktop=Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory);
        if (!String.IsNullOrWhiteSpace(desktop)) {
            foreach(string rel in new[]{"Hajimi-Nightreign","黑夜君临","HajimiMod"}) {
                string found=FindApp(Path.Combine(desktop,rel));
                if(found.Length>0) return found;
            }
        }
        foreach (var drive in DriveInfo.GetDrives()) {
            try {
                if(drive.DriveType!=DriveType.Fixed || !drive.IsReady)continue;
                foreach(string rel in new[]{@"games\jimi\黑夜君临", @"HajimiMod", @"games\HajimiMod", @"games\Hajimi-Nightreign", @"Hajimi-Nightreign", @"黑夜君临"}){
                    string result=FindApp(Path.Combine(drive.RootDirectory.FullName,rel));
                    if(result.Length>0)return result;
                }
            } catch(IOException) {} catch(UnauthorizedAccessException) {}
        }
        return "";
    }
    static string Q(string p) {
        if (p.IndexOfAny(new[]{'"','\0','\r','\n'})>=0) throw new ArgumentException("路径中有非法字符。");
        return "\""+p+new string('\\',p.Length-p.TrimEnd('\\').Length)+"\"";
    }
    internal static Report Invoke(string action, string path, bool withVoice, string pack) {
        return InvokeConfirmed(action,path,withVoice,pack,null);
    }
    internal static Report InvokeConfirmed(string action, string path, bool withVoice, string pack, Report approved) {
        var py=Path.Combine(Root,@"runtime\python.exe");
        var main=Path.Combine(Root,"manager.py");
        if (!File.Exists(py)||!File.Exists(main)) throw new FileNotFoundException("安装文件不完整。请重新下载完整的安装器。");
        var args="-I -B -X utf8 "+Q(main)+" "+action+" --app "+Q(path)+" --voice "+(withVoice?"1":"0");
        if(!String.IsNullOrEmpty(pack)) args+=" --pack "+Q(pack);
        if(action=="height" && approved!=null)
            args+=" --height "+Q(approved.heightMode)+" --height-key "+Q(approved.heightKey);
        if((action=="low"||action=="reset") && approved!=null)
            args+=" --gpu-key "+Q(approved.gpuKey);
        var psi=new ProcessStartInfo(py,args){
            WorkingDirectory=Root,UseShellExecute=false,CreateNoWindow=true,
            RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
        };
        using(var p=Process.Start(psi)){
            var stdout=p.StandardOutput.ReadToEndAsync(); var stderr=p.StandardError.ReadToEndAsync();
            p.WaitForExit();
            string outtext=stdout.GetAwaiter().GetResult().Trim('\r','\n',' ','\t','\ufeff');
            string err=stderr.GetAwaiter().GetResult().Trim();
            int pos=outtext.LastIndexOf('\n')+1;
            string json=outtext.Substring(pos).Trim('\ufeff',' ','\t');
            Report rep;
            try { rep=new JavaScriptSerializer(){MaxJsonLength=4*1024*1024}.Deserialize<Report>(json); }
            catch {rep=null;}
            if(rep==null){
                return new Report{status="检测中断",message="未能读取结果。请查看操作记录后重新检测。",logs=new[]{outtext,err}};
            }
            rep.ok=rep.ok && p.ExitCode==0;
            var log=new List<string>();
            if(pos>0) log.Add(outtext.Substring(0,pos).Trim());
            if(rep.logs!=null)log.AddRange(rep.logs);
            if(err!="")log.Add(err);
            rep.logs=log.ToArray();
            return rep;
        }
    }
}
