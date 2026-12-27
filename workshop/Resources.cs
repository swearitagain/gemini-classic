using System;
using System.IO;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;

// Workshop edition. Use the files in the extracted directory directly.
internal sealed class RuntimeFiles : IDisposable {
    static readonly string Base = Path.GetDirectoryName(typeof(RuntimeFiles).Assembly.Location);
    internal readonly string Root = Base;
    internal string DefaultPack { get; private set; }

    internal RuntimeFiles() {
        if (IsLink(Base) || !Directory.Exists(Path.Combine(Base,"runtime")) ||
            IsLink(Path.Combine(Base,"runtime")))
            throw new InvalidDataException("请完整解压 Gemini皮肤 文件夹，再运行其中的管理器。");
        using (var sha=SHA256.Create()) {
            for (int i=0;i<Build.Files.GetLength(0);i++) {
                string name=Build.Files[i,0], path=Path.Combine(Base,name);
                if (!File.Exists(path) || IsLink(path))
                    throw new InvalidDataException("缺少或无法使用 "+name+"，请完整解压后再试。");
                using (var stream=File.OpenRead(path)) {
                    string actual=BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","");
                    if (actual!=Build.Files[i,1])
                        throw new InvalidDataException(name+" 与当前管理器版本不一致，请解压到新文件夹。");
                }
            }
        }
        string pack=Path.Combine(Base,"Gemini皮肤.gmpack");
        DefaultPack=File.Exists(pack)?pack:"";
    }

    static bool IsLink(string path) {
        return (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0;
    }

    internal static Stream Resource(string name) {
        string path=Path.Combine(Base,"Gemini皮肤.png");
        return name=="portrait.png" && File.Exists(path) && !IsLink(path) ? File.OpenRead(path) : null;
    }

    internal static string Notice() {
        var text=new StringBuilder();
        foreach (string name in new[]{"NOTICE.txt","HachiMic-录音许可.md","runtime/LICENSE.txt"}) {
            string path=Path.Combine(Base,name);
            if (File.Exists(path) && !IsLink(path))
                text.AppendLine(File.ReadAllText(path,Encoding.UTF8).TrimEnd()).AppendLine();
        }
        return text.ToString();
    }

    // These files belong to the user. No temporary program directory is created.
    public void Dispose() {}
}
