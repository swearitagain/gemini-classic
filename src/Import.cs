using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using NightreignModLauncher.Infrastructure;
using NightreignModLauncher.Infrastructure.Services;
class Import {
 public static int Main(string[] args) {
   try {
    var dir=Path.GetFullPath(args[0]);
    if(!File.Exists(Path.Combine(dir,".gm-stage")) || Path.GetFileName(dir)!="Data" || !Directory.GetParent(dir).Name.StartsWith("Gemini-stage-"))throw new Exception("Not an isolated fixture");
    var svc=new SkinService(new DataPaths(dir));
    var file=args[1];var game=args[2];int slot=int.Parse(args[3]);
    if(slot<0 || slot>=30)throw new Exception("目标位置超出自制衣柜范围。");
    var inspect=JsonSerializer.SerializeToElement(svc.UserInspect(file,game));
    var f=inspect.GetProperty("sets").EnumerateArray().Single();
    if(f.GetProperty("status").GetString()!="ok" || !f.GetProperty("face").GetBoolean() || f.GetProperty("hero").GetInt32()!=-1 || f.GetProperty("model").GetInt32()!=7165 || new[]{"badMaterials","faceProblems","noteProblems","programs"}.Any(x=>inspect.GetProperty(x).GetArrayLength()>0))
     throw new Exception("皮肤没有通过基米的正常导入检查。");
    var name=f.GetProperty("name").GetString();
    if(name!="Gemini皮肤")throw new Exception("皮肤名称不同");
    svc.UserImport(file,new[]{new ValueTuple<string,string>(f.GetProperty("key").GetString(),name)},game);
    var list=JsonSerializer.SerializeToElement(svc.UserList());
    var entry=list.GetProperty("skins").EnumerateArray().Single(x=>x.GetProperty("slot").GetInt32()==slot);
    if(!entry.GetProperty("face").GetBoolean() || entry.GetProperty("name").GetString()!=name || entry.GetProperty("model").GetInt32()!=7900+slot)throw new Exception("导入结果或位置不符。");
    Console.WriteLine(entry);
    return 0;
   }catch(Exception ex){Console.Error.WriteLine(ex.Message);return 2;}
 }
}
