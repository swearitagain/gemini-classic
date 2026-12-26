"""Integration tests on isolated copies of reference components, using a zero-byte game stub."""
from pathlib import Path
from unittest.mock import patch
import argparse, json, hashlib, sys, tempfile, shutil, os, zipfile, stat


def run(args):
    root=args.fixture.resolve(strict=True)
    src=args.decoded.resolve(strict=True)
    sys.path.insert(0,str(src))
    import manager as m
    assert m.ROOT==src and not m.DEVELOPMENT_BUILD
    record=[]
    def passed(msg):
        print(msg,flush=True)
        record.append(msg)
    def safe_copy(source,dest):
        assert all(not (p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT) for p in (source,*source.rglob('*')))
        shutil.copytree(source,dest)
    with tempfile.TemporaryDirectory(prefix="Gemini-test-") as folder:
        test=Path(folder)
        source=root/f'beta{args.beta}/Launcher/App'
        if not (source/'.gemini-test').is_file() or (source/'NightreignModLauncher.exe').stat().st_size!=0:
            raise ValueError("Use a synthetic test fixture with an inert launcher")
        assert (root/'Game/nightreign.exe').stat().st_size==0
        app=test/'Launcher/App'
        safe_copy(source,app)
        safe_copy(root/'Game',test/'Game')
        data=app/'Data'
        (data/'settings-v1.json').write_text(json.dumps({'gameDirectory':str(test/'Game')}),'utf8')
        state=m.state_root_for(app,str(test/'state'))
        us=data/'Skins/_user/user-skins.json'
        us.parent.mkdir(parents=True,exist_ok=True)
        cfg=data/'Runtime/Native/SponsorPose/pose-retarget/config.toml'
        base=cfg.read_bytes()
        pack=m.DEFAULT_PACK
        def scan(p=pack,voice=True):
            return m.analyze(app,p,voice,state)
        def expect(ok,ctx):
            if not ok:raise AssertionError(str((ctx.get('status'),ctx.get('message'),ctx.get('logs',[])[-2:])))
        def mutate(ctx,act):
            assert app==ctx["app"] and app.resolve().is_relative_to(test) and ctx["stateDir"]==state
            if act=='uninstall':res=m.do_uninstall(ctx)
            elif act=='undo':res=m.do_undo(app,state)
            else:res=m.do_install_or_repair(ctx,act)
            expect(res["ok"],res)
        def fixture(n):
            h=hashlib.sha256(str(n).encode()).hexdigest()
            return dict(slot=n,model=7900+n,name=f'Fixture{n}',source=7000+n,hero=-1,print=h[:32],parts=['bd'],
                imported='2026-12-25T06:00:00.0000000+00:00',files=[dict(name=f'bd_m_{7900+n}{suffix}.partsbnd.dcx',length=1024,sha256=h)for suffix in ('','_l')],glow=False)
        with patch.object(m,"running_game_processes",return_value=['nightreign.exe']):
            c=scan()
            assert m.format_check_report(c)['writeBlocked']
            try:mutate(c,'install')
            except m.ManagerError:pass
            else:raise AssertionError("Writing with a running game should fail")
            assert not us.exists() and not state.exists()
            passed('running game blocks writes')
        assert app.resolve().is_relative_to(test) and (app/'NightreignModLauncher.exe').stat().st_size==0
        with patch.object(m,"running_game_processes",return_value=[]):
            rows=[fixture(n)for n in range(30)]
            us.write_bytes(m.encode_user_skins(rows))
            c=scan()
            expect(not c['canInstall'] and c['status']=='槽位已满',c)
            passed('all 30 slots occupied')
            us.write_bytes(m.encode_user_skins([dict(rows[0],name=m.PRODUCT)]))
            c=scan()
            expect(not c['canInstall'] and c['hasConflict'],c)
            passed('same-name conflict')
            selected=9 if args.beta==9 else 0
            us.write_bytes(m.encode_user_skins(rows[:selected]))
            prev=args.prior or pack
            c=scan(prev,voice=args.beta==9)
            expect(c['canInstall'] and c['freeSlot']==selected,c)
            mutate(c,'install')
            c=scan(prev,voice=args.beta==9)
            expect(c['slot']==selected and c['status']=='已安装' and not c['canInstall'],c)
            passed('native install + repeat check at slot '+str(selected+1))
            if args.prior:
                c=scan()
                expect(c['canInstall'] and c['slot']==selected,c)
                mutate(c,'install')
                c=scan()
                expect(c['slot']==selected and c['voiceInfo']['state']=='ok' and c['status']=='已安装',c)
                d=scan(prev)
                expect(not d['canInstall'] and not d['canRepair'],d)
                passed('same slot upgrade and downgrade protection')
            if args.beta==8:
                assert c['voiceInfo']['state']=='absent'
                c=scan()
                expect(c['canInstall'] and not c['needsSkinStage'],c)
                mutate(c,'install')
                c=scan()
                expect(c['voiceInfo']['state']=='ok',c)
                passed('voice opt-out followed by voice-only add')
            assert m.read_user_skins(us)[1][:selected]==rows[:selected]
            before=cfg.read_bytes()
            cfg.write_bytes(base)
            c=scan()
            expect(c['canRepair'] and not c['needsSkinStage'],c)
            mutate(c,'repair')
            c=scan()
            expect(c['status']=='已安装' and cfg.read_bytes()==before,c)
            passed('restore pose registration')
            if args.beta==9:
                fn=next(k for k in c['receipt']['skinFiles']if '_l.'in k)
                part=us.parent/'content/parts'/fn
                orig=m.sha256_file(part)
                part.write_bytes(b'fixture')
                c=scan()
                expect(c['canRepair'],c)
                mutate(c,'repair')
                c=scan()
                expect(m.sha256_file(part)==orig and c['status']=='已安装',c)
                passed('damaged distant mesh restored')
            sel=data/'Runtime/Native/WardrobePanel/WardrobePanel/voice-selected.txt'
            sel.parent.mkdir(exist_ok=True,parents=True)
            sel.write_text('27175','ascii')
            ctx=scan()
            try:mutate(ctx,'uninstall')
            except m.ManagerError:pass
            else:raise AssertionError('equipped voice was removed')
            sel.unlink()
            passed('active voice protected')
            c=scan()
            expect(c['canUninstall'],c)
            mutate(c,'uninstall')
            c=scan()
            expect(c['canInstall'] and c['canUndo'] and c['voiceInfo']['state']=='absent',c)
            assert m.read_user_skins(us)[1]==rows[:selected]
            mutate(c,'undo')
            c=scan()
            expect(c['status']=='已安装' and c['voiceInfo']['state']=='ok' and c['slot']==selected,c)
            passed('uninstall, preserve unrelated entries and undo')
            bad=test/'invalid.gmpack'
            with zipfile.ZipFile(pack) as z,zipfile.ZipFile(bad,'w')as out:
                for name in z.namelist():
                    b=z.read(name)
                    if name=='manifest.sig':b=bytes([b[0]^1])+b[1:]
                    out.writestr(name,b)
            c=scan(bad)
            expect(not c['canInstall']and not c['canRepair']and c['status']=='更新包无效',c)
            passed('bad signature rejected')
    args.report.write_text(json.dumps(dict(beta=args.beta,passed=record,live=False),indent=2)+'\n','utf8')


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--fixture',type=Path,required=True)
    ap.add_argument('--decoded',type=Path,required=True)
    ap.add_argument('--prior',type=Path)
    ap.add_argument('--report',type=Path,required=True)
    ap.add_argument('--beta',type=int,choices=(8,9),required=True)
    if not __debug__:raise ValueError('Assertions required')
    run(ap.parse_args())
