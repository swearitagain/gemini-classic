using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text;
using System.Linq;

// The executable only loads its own bundled program. Picked .gmpack files are data
// and are always checked against the embedded publisher key by manager.py.
internal sealed class RuntimeFiles : IDisposable {
    readonly List<string> owned = new List<string>();
    internal readonly string Root;
    internal string DefaultPack {get;private set;}
    static readonly Assembly Self = typeof(RuntimeFiles).Assembly;
    internal static Stream Resource(string name) { return Self.GetManifestResourceStream(name); }

    internal RuntimeFiles() {
        Root = Path.Combine(Path.GetTempPath(), "Gemini-" + Guid.NewGuid().ToString("N"));
        if (Directory.Exists(Root)) throw new IOException("临时目录已被占用。");
        Directory.CreateDirectory(Root);
        try {
            using (var raw = Resource("program.zip")) {
                if (raw == null) throw new InvalidDataException("没有找到安装组件。");
                using (var sha = SHA256.Create()) {
                    var actual = BitConverter.ToString(sha.ComputeHash(raw)).Replace("-","");
                    if (actual != Build.ProgramHash) throw new InvalidDataException("安装组件不完整，请重新下载。");
                }
                raw.Position=0;
                using(var zip = new ZipArchive(raw,ZipArchiveMode.Read)) {
                    foreach(var item in zip.Entries) {
                        var path=item.FullName.Split('/');
                        if(path.Length>2 || (path.Length==2 && path[0]!="runtime") ||
                           path.Any(s=>s=="" || s=="." || s==".." || s.IndexOfAny(Path.GetInvalidFileNameChars())>=0))
                            throw new InvalidDataException("安装组件路径无效。");
                        using(var input=item.Open()) Store(item.FullName,input);
                    }
                }
            }
            using(var file=Resource("skin.gmpack")) {
                if(file!=null) DefaultPack=Store("Gemini皮肤.gmpack",file);
            }
            if (DefaultPack==null) {
                var beside=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"Gemini皮肤.gmpack");
                DefaultPack = File.Exists(beside)?beside:"";
            }
        } catch { Dispose(); throw; }
    }
    string Store(string rel,Stream input) {
        string path=Path.GetFullPath(Path.Combine(Root,rel));
        if (!path.StartsWith(Root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))
            throw new IOException("组件路径超出解压目录。");
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        using(var file=new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
            owned.Add(path);
            input.CopyTo(file,131072);
        }
        return path;
    }
    internal static string Notice() {
        var txt = new StringBuilder();
        foreach(string name in new[]{"about.txt","voice.txt","python.txt"}) {
            using(var file=Resource(name))if(file!=null)
            using(var rd=new StreamReader(file,Encoding.UTF8))
                txt.AppendLine(rd.ReadToEnd().Replace("\r\n","\n").Replace("\n","\r\n")).AppendLine();
        }
        return txt.ToString();
    }
    public void Dispose(){
        // Never traverse a folder to clean it. Keep unrelated files untouched.
        try {
            if (!Directory.Exists(Root) || (File.GetAttributes(Root)&FileAttributes.ReparsePoint)!=0) return;
            string run=Path.Combine(Root,"runtime");
            if(Directory.Exists(run) && (File.GetAttributes(run)&FileAttributes.ReparsePoint)!=0)return;
            foreach (var path in owned) { try { File.Delete(path); } catch (IOException) {} }
            if (Directory.Exists(run)) Directory.Delete(run,false);
            Directory.Delete(Root,false);
        } catch(IOException){} catch(UnauthorizedAccessException){}
    }
}
