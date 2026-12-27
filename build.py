"""Build the portable Windows x64 installer, with optional pre-signed data. Never signs or installs anything."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from xml.etree import ElementTree
import zipfile

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
VERSION = "1.0.2"
RUNTIME = ("LICENSE.txt python.exe python3.dll python314.dll python314.zip python314._pth "
           "select.pyd unicodedata.pyd libcrypto-3-x64.dll libffi-8.dll vcruntime140.dll "
           "vcruntime140_1.dll zlib1.dll _bz2.pyd _ctypes.pyd _decimal.pyd _hashlib.pyd "
           "_lzma.pyd _queue.pyd _socket.pyd _zstd.pyd").split()
REFS = ("System.Private.CoreLib System.Runtime System.Console System.Collections System.Text.Json "
        "NightreignModLauncher.Core NightreignModLauncher.Infrastructure System.IO System.Memory "
        "System.Runtime.Extensions System.Linq System.Text.Encoding.Extensions System.Text.RegularExpressions "
        "System.Security.Cryptography System.Diagnostics.Process System.ComponentModel.Primitives "
        "System.Threading System.Collections.Concurrent").split()


def sha(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run(args, cwd):
    subprocess.run(list(map(str, args)), check=True, cwd=cwd,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def build(opt, work):
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    def compile(dst, sources, switches=()):
        run([csc, "/nologo", "/optimize+", "/platform:x64", "/codepage:65001", "/utf8output",
             "/out:"+str(work / dst), *switches, *sources], work)

    xml = ElementTree.parse(SRC / "publisher.xml").getroot()
    if (xml.tag != "RSAKeyValue" or [i.tag for i in xml] != ["Modulus", "Exponent"]
            or xml.attrib or any(i.attrib or len(i) for i in xml)):
        raise ValueError("Use only the signing public key")
    bridge = (SRC/"Bridge.cs.in").read_text(encoding="utf8")
    bridge = bridge.replace("@@PUBLIC@@", ElementTree.tostring(xml, encoding="unicode"))
    (work/"Bridge.cs").write_text(bridge, encoding="utf8")
    compile("Bridge.exe", ["Bridge.cs"])
    versions = json.loads((SRC/"versions.json").read_text(encoding="utf8"))
    for n in (8, 9):
        app = opt.references / f"beta{n}/Launcher/App"
        expected = versions[f"2.8.2-preview-{n}"]
        for key in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll", "coreclr.dll"):
            if sha(app/key) != expected[key]:
                raise ValueError("Reference mismatch: "+key)
        names = ["/r:"+str(app/(lib+".dll")) for lib in REFS]
        compile(f"Import{n}.dll", [SRC/"Import.cs"], ["/noconfig", "/nostdlib", "/target:exe", *names])

    code = (SRC/"manager.py").read_text(encoding="utf8")
    if code.count("DEVELOPMENT_BUILD = True") != 1:
        raise ValueError("Unexpected build marker")
    (work/"manager.py").write_text(code.replace("DEVELOPMENT_BUILD = True", "DEVELOPMENT_BUILD = False"),
                                   encoding="utf8", newline="\n")
    files = {name:work/name for name in ("Bridge.exe", "Import8.dll", "Import9.dll", "manager.py")}
    files.update({"runtime/"+name:opt.runtime/name for name in RUNTIME})
    with zipfile.ZipFile(work/"program.zip", "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for name, src in files.items():
            if not src.is_file() or src.is_symlink():
                raise ValueError("Expected a regular file: "+name)
            z.write(src, name)
    compile("Badge.exe", [HERE/"tools/Badge.cs"], ["/r:System.Drawing.dll"])
    run([work/"Badge.exe", "app.ico"], work)
    (work/"badge.png").write_bytes((work/"app.ico").read_bytes()[22:])
    checksum = sha(work/"program.zip").upper()
    (work/"Build.cs").write_text('internal static class Build {internal const string Version="'
        + VERSION + '";internal const string ProgramHash="' + checksum + '";}\n', encoding="ascii")
    resources = {"badge.png":work/"badge.png", "program.zip":work/"program.zip", "about.txt":HERE/"NOTICE.txt",
                 "python.txt":opt.runtime/"LICENSE.txt"}
    if opt.pack:
        if not opt.notice:
            raise ValueError("Supply the voice notice together with the full edition")
        run([sys.executable, "-I", "-B", "-X", "utf8", "-c",
             "import sys;sys.path.insert(0,sys.argv[1]);import manager as m;"
             "manifest,_=m.inspect_pack(m.Path(sys.argv[2]));"
             "sys.exit(0 if manifest['channel']=='release' and manifest['version']==sys.argv[3] else 2)",
             work,opt.pack,VERSION], work)
        with zipfile.ZipFile(opt.pack) as skin:
            (work/"portrait.png").write_bytes(skin.read("payload/portrait.png"))
        resources.update({"portrait.png":work/"portrait.png", "skin.gmpack":opt.pack, "voice.txt":opt.notice})
    ui = HERE / "ui"
    identity = ElementTree.parse(ui/"app.manifest").getroot().find("{*}assemblyIdentity")
    if identity is None or identity.get("version") != VERSION+".0":
        raise ValueError("Manifest version must match installer version")
    refs = ["/r:System"+suffix+".dll" for suffix in
            ("",".Core",".Windows.Forms",".Drawing",".Web.Extensions",".IO.Compression")]
    compile("Gemini.exe", [*sorted(ui.glob("*.cs")),work/"Build.cs"],
            ["/noconfig", "/target:winexe", "/win32manifest:"+str(ui/"app.manifest"),
             "/win32icon:app.ico", *refs, *["/resource:"+str(file)+","+key for key,file in resources.items()]])
    output = opt.output / ("Gemini-" + ("Full" if opt.pack else "Installer") + "-v"+VERSION+".exe")
    output.parent.mkdir(parents=True, exist_ok=True)
    os.replace(work/"Gemini.exe", output)
    print(output.name, output.stat().st_size, sha(output))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", type=Path, required=True)
    ap.add_argument("--references", type=Path, required=True)
    ap.add_argument("--pack", type=Path)
    ap.add_argument("--notice", type=Path)
    ap.add_argument("--output", type=Path, default=HERE/"dist")
    args=ap.parse_args()
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args,name,value.resolve())
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output) as temp:
        build(args, Path(temp))
