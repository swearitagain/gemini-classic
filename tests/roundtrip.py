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
    current, current_sha = m.inspect_pack(m.DEFAULT_PACK)
    if not m.published_pack(current["version"], current_sha):
        raise ValueError("Use a published signed skin package")
    if args.prior:
        previous, prior_sha = m.inspect_pack(args.prior)
        if not (m.published_pack(previous["version"], prior_sha)
                and m.parse_semver(previous["version"]) < m.parse_semver(current["version"])):
            raise ValueError("Use a published older skin package")
    record=[]
    baseline = dict(target=current["version"], targetPack=current_sha)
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
            launcher=app/'NightreignModLauncher.Core.dll'
            original_core=launcher.read_bytes()
            launcher.write_bytes(b'unknown launcher fixture')
            c=scan()
            expect(c['canInstall'] and c['runtimeMode']=='probe',c)
            try:mutate(c,'install')
            except m.ManagerError:pass
            else:raise AssertionError('unknown launcher imported the skin')
            assert not us.exists() and not state.exists() and base==cfg.read_bytes()
            launcher.write_bytes(original_core)
            passed('unknown launcher is probed; actual native failure blocks writes')
            release=data/'Runtime/release-version.json'
            original_release=release.read_bytes()
            release.write_text(json.dumps({'releaseId':'future-test-version'}),'utf8')
            us.write_bytes(m.encode_user_skins([]))
            c=scan()
            expect(c['canInstall'] and c['runtimeMode']=='probe',c)
            assert not state.exists() and cfg.read_bytes()==base
            release.write_bytes(original_release)
            passed('unknown game version permits isolated native import')
            rows=[fixture(n)for n in range(30)]
            us.write_bytes(m.encode_user_skins(rows))
            c=scan()
            expect(not c['canInstall'] and c['status']=='槽位已满',c)
            passed('all 30 slots occupied')
            us.write_bytes(m.encode_user_skins([dict(rows[0],name=m.PRODUCT)]))
            c=scan()
            expect(not c['canInstall'] and c['hasConflict'],c)
            passed('same-name conflict')
            selected=29 if args.beta in (11,13,14) else 9 if args.beta==9 else 0
            with_voice=args.beta!=8 or bool(args.prior)
            us.write_bytes(m.encode_user_skins(rows[:selected]))
            prev=args.prior or pack
            selection=data/m.HEIGHT_REL
            selection.parent.mkdir(parents=True, exist_ok=True)
            assert not selection.exists()
            check_height=(args.beta!=14 and m.inspect_pack(pack)[0]['skin'].get('optionalHeightPercent')==99)
            def wardrobe(c,mode):
                plan=m.height_plan(c)
                assert plan['mode']==mode,(plan,c['status'],c.get('runtimeMode'))
                return plan
            c=scan(prev,voice=with_voice)
            expect(c["gameVersion"] in (f"2.8.2 beta{args.beta}",f"2.8.2-preview-{args.beta}") and c["runtimeMode"] in ("full", "probe"), c)
            expect(c['canInstall'] and c['freeSlot']==selected,c)
            mutate(c,'install')
            if check_height and not args.prior:
                assert not selection.exists()
                passed('new install never changes the selected outfit or hero height')
            c=scan(prev,voice=with_voice)
            expect(c['slot']==selected and c['status']=='已安装' and not c['canInstall'],c)
            passed('native install + repeat check at slot '+str(selected+1))
            if args.prior:
                # A newer pack may be present when a game update wipes the old registry.
                tracked = state / "receipt.json"
                def fingerprints():
                    return {x.relative_to(data): m.sha256_file(x) for x in data.rglob("*") if x.is_file()}
                old_receipt = tracked.read_bytes()
                correct = fingerprints()
                cfg.write_bytes(base)
                wiped = fingerprints()
                # A mismatched receipt must not enable repair or upgrade, even after a registry reset.
                original = json.loads(old_receipt)
                for invalid in (dict(original, version="unpublished"), dict(original, packSha256="0" * 64)):
                    tracked.write_text(json.dumps(invalid), "utf8")
                    for candidate in (pack, prev):
                        c = scan(candidate)
                        expect(c["fatalBlock"] and not c["canInstall"] and not c["canRepair"] and not c["canUninstall"], c)
                tracked.write_bytes(old_receipt)
                assert fingerprints() == wiped
                passed("reject unpublished and mismatched receipts before writing")
                c = scan()
                expect(c["canRepair"] and c["registrationOnly"] and c["canInstall"], c)
                baseline.update(source=previous["version"], sourcePack=prior_sha, requiresImport=c["needsSkinStage"])
                mutate(c, "repair")
                assert tracked.read_bytes() == old_receipt and fingerprints() == correct
                c = scan()
                expect(not c["canRepair"] and c["canInstall"], c)
                mutate(c, "undo")
                assert tracked.read_bytes() == old_receipt and fingerprints() == wiped
                release.write_text(json.dumps({"releaseId": "future-test-version"}), "utf8")
                c = scan()
                # A voice-only official update needs no native import. A model change does.
                expect(c["runtimeMode"] == "probe" and c["canRepair"] and c["registrationOnly"], c)
                expect(c["canInstall"], c)
                mutate(c, "repair")
                release.write_bytes(original_release)
                assert tracked.read_bytes() == old_receipt and fingerprints() == correct
                passed("cross-version repair and undo change only the missing registry")
                if check_height:
                    original=('slot_layout 2\r\nshare_all 1\r\n10 -1 '+str(selected+7900)+' -1 -1 -1 -1 -1 -1 27175 -1 -1 50 0 0 0 0 0 0 0 0 100 0 0 100 100 100 -1 0\r\n').encode()
                    selection.write_bytes(original)
                c=scan()
                expect(c['canInstall'] and c['slot']==selected,c)
                mutate(c,'install')
                c=scan()
                expect(c['slot']==selected and c['voiceInfo']['state']=='ok' and c['status']=='已安装',c)
                d=scan(prev)
                expect(not d['canInstall'] and not d['canRepair'],d)
                passed('same slot upgrade and downgrade protection')
            if check_height:
                if args.prior:
                    assert selection.read_bytes()==original
                    passed('upgrade preserves existing follow-hero setting byte for byte')
                else:
                    assert not selection.exists()
                    selection.write_bytes(('slot_layout 2\nshare_all 1\n10 -1 '+str(selected+7900)+' -1 -1 -1 -1 -1 -1 27175 -1 -1 50 0 0 0 0 0 0 0 0 100 0 0 100 100 100 -1 0\n').encode())
                before_height=selection.read_bytes()
                plan=wardrobe(c,'fixed')
                assert m.change_height(c,'fixed',plan['key'])['ok']
                assert selection.read_bytes()==m.outfit_height(before_height,7900+selected,'fixed')
                assert m.do_undo(app,state)['ok'] and selection.read_bytes()==before_height
                passed('explicit 99 percent height then undo byte for byte')
                c=scan(voice=with_voice)
                plan=wardrobe(c,'fixed')
                assert m.change_height(c,'fixed',plan['key'])['ok']
                c=scan(voice=with_voice)
                plan=wardrobe(c,'follow')
                assert m.change_height(c,'follow',plan['key'])['ok']
                assert selection.read_bytes()==before_height
                passed('return to following the current hero')
                selection.unlink()
            if args.beta==8 and not args.prior:
                assert c['voiceInfo']['state']=='absent'
                c=scan()
                expect(c['canInstall'] and not c['needsSkinStage'],c)
                mutate(c,'install')
                c=scan()
                expect(c['voiceInfo']['state']=='ok',c)
                passed('voice opt-out followed by voice-only add')
            assert m.read_user_skins(us)[1][:selected]==rows[:selected]
            for key in ('voiceDest','iconDest'):
                resource=c['voiceInfo'][key]
                expected=resource.read_bytes()
                resource.write_bytes(b'independent replacement')
                blocked=scan()
                expect(blocked['voiceInfo']['state']=='conflict' and not blocked['voiceInfo']['managed'],blocked)
                expect(not blocked['canInstall'] and not blocked['canRepair'],blocked)
                assert resource.read_bytes()==b'independent replacement'
                resource.write_bytes(expected)
            passed('foreign voice or icon after a valid installation stays protected')
            resource=c['voiceInfo']['voiceDest']
            expected=resource.read_bytes()
            resource.write_bytes(expected[:-512])
            broken=scan()
            expect(broken['canRepair'] and broken['voiceInfo']['state']=='corrupt',broken)
            mutate(broken,'repair')
            c=scan()
            expect(resource.read_bytes()==expected and c['status']=='已安装',c)
            passed('truncated owned stream repaired using the signed header')
            before=cfg.read_bytes()
            cfg.write_bytes(base)
            c=scan()
            expect(c['canRepair'] and not c['needsSkinStage'],c)
            mutate(c,'repair')
            c=scan()
            expect(c['status']=='已安装' and cfg.read_bytes()==before,c)
            passed('restore pose registration')
            if args.beta in (9,11,13,14):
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
            selection=sel.with_name('selections.txt')
            selection.write_text('share_all 1\n10 -1 '+str(7900+selected)+' -1 -1 -1 -1 -1 -1 -1 -1 -1 50 0 0 0 0 0 0 0 0 100 0 0 100 100 100 -1 0\n','ascii')
            ctx=scan()
            try:mutate(ctx,'uninstall')
            except m.ManagerError:pass
            else:raise AssertionError('equipped skin was removed')
            selection.unlink()
            passed('equipped skin protected')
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
            assert cfg.read_bytes()==base
            passed('exact original registry after uninstall')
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
    args.report.write_text(json.dumps(dict(beta=args.beta, **baseline, passed=record, live=False),indent=2)+'\n','utf8')


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--fixture',type=Path,required=True)
    ap.add_argument('--decoded',type=Path,required=True)
    ap.add_argument('--prior',type=Path)
    ap.add_argument('--report',type=Path,required=True)
    ap.add_argument('--beta',type=int,choices=(8,9,11,13,14),required=True)
    if not __debug__:raise ValueError('Assertions required')
    run(ap.parse_args())
