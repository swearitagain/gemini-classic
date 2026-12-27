"""Deterministic fixture tests. No game, real config or signature data is needed."""
import sys, tempfile, json, hashlib, argparse, stat, importlib.util
from pathlib import Path
from unittest.mock import patch

def load_module(src):
    spec=importlib.util.spec_from_file_location('tested_gm',src/'manager.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    assert not module.DEVELOPMENT_BUILD and module.ROOT==src
    return module

def test(m, folder, report, initial):
    with tempfile.TemporaryDirectory(prefix='gm-txn-',dir=folder)as td:
        root=Path(td);app=root/'Launcher/App';data=app/'Data';state=root/'empty-local'
        data.mkdir(parents=True)
        (app/'NightreignModLauncher.exe').touch();(app/'.gemini-test').touch()
        assert (app/'NightreignModLauncher.exe').stat().st_size==0 and data.resolve().is_relative_to(root.resolve())
        track=[];p=data/'first.dat';q=data/'second.dat';p.write_bytes(b'before-1');q.write_bytes(b'before-2')
        def commit():
            return m.apply_transaction(app,state,'install',{'first.dat':b'after-1','second.dat':b'after-2'},None,{p:m.sha256_file(p),q:m.sha256_file(q)})
        old=m.atomic_write_bytes
        def race(path,buf):
            if path==q and buf==b'after-2':
                p.write_bytes(b'peer-update')
                raise PermissionError('simulated second-file failure')
            old(path,buf)
        def refused(call):
            try:call()
            except (m.ManagerError,OSError):return
            raise AssertionError('expected a safe abort')
        with patch.object(m,'running_game_processes',return_value=[]):
            with patch.object(m,'atomic_write_bytes',side_effect=race):refused(commit)
            ok=(p.read_bytes()==b'peer-update' and q.read_bytes()==b'before-2')
            track.append({'test':'preserve concurrent file edit during a failed install','passed':ok})
            p.write_bytes(b'before-1')
            def locked(path,buf):
                if path==q and buf==b'after-2':raise PermissionError('simulated lock')
                old(path,buf)
            with patch.object(m,'atomic_write_bytes',side_effect=locked):refused(commit)
            track.append({'test':'ordinary write failure restores earlier bytes','passed':p.read_bytes()==b'before-1' and q.read_bytes()==b'before-2'})
            commit()
            def undo_locked(path,buf):
                if path==q and buf==b'before-2':raise PermissionError('second restore locked')
                old(path,buf)
            with patch.object(m,'atomic_write_bytes',side_effect=undo_locked):refused(lambda:m.do_undo(app,state))
            ok=(p.read_bytes()==b'after-1' and q.read_bytes()==b'after-2' and m.inspect_undo_state(app,state)[0])
            track.append({'test':'failed undo restores newer state and remains retryable','passed':ok})
            if ok:
                m.do_undo(app,state)
                assert p.read_bytes()==b'before-1'and q.read_bytes()==b'before-2'
                track.append({'test':'undo after lock release','passed':True})
                stale={q:m.sha256_file(q)};q.write_bytes(b'peer-before')
                refused(lambda:m.apply_transaction(app,state,'repair',{'first.dat':b'unwanted'},None,stale))
                assert p.read_bytes()==b'before-1' and q.read_bytes()==b'peer-before'
                track.append({'test':'pre-commit change refused','passed':True})
                q.write_bytes(b'before-2')
                with patch.object(m,'running_game_processes',return_value=['nightreign.exe']):refused(commit)
                assert p.read_bytes()==b'before-1'and q.read_bytes()==b'before-2'
                track.append({'test':'active game blocked','passed':True})
            print(json.dumps(track))
            report.write_text(json.dumps({'tests':track,'legacy':initial,'manager':m.sha256_file(m.ROOT/'manager.py')},indent=2)+'\n','utf8')
            if not initial:assert all(z['passed'] for z in track)
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('src',type=Path);ap.add_argument('report',type=Path);ap.add_argument('--legacy',action='store_true')
    args=ap.parse_args();test(load_module(args.src.resolve()),None,args.report,args.legacy)
