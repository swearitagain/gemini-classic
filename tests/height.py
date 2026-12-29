"""Pure byte-level fixtures for wardrobe height handling. Never open a real wardrobe."""
from pathlib import Path
import sys, unittest, tempfile

sys.path.insert(0, str(Path(sys.argv.pop(1) if len(sys.argv) > 1 else Path(__file__).parents[1]/'src').resolve()))
import manager as m

def row(hero=10, slot=7900, height=-1):
    return f"{hero} -1 {slot} -1 -1 -1 -1 {height} -1 27175 -1 -1 50 0 0 0 0 0 0 0 0 90 0 0 100 100 140 -1 0".encode()

class Height(unittest.TestCase):
    def test_active_gemini_only(self):
        header = b'\xef\xbb\xbf# selection\r\nslot_layout 2\r\nshare_all 0\r\n'
        other = row(0,7901) + b'\r\n' + row(3,7900,3080) + b'\r\n' + row(10,7900,-2)
        old = header + row(1).replace(b' ', b' \t') + b'\r\n' + other
        new = header + row(1,height=3099).replace(b' ', b' \t') + b'\r\n' + other
        self.assertEqual(m.outfit_height(old,7900,'fixed'), new)

    def test_no_switch_or_new_row_on_install(self):
        for raw in (None,b"",b"share_all 1\n"+row(slot=7906), b"share_all 0\n"+row(2,7906)):
            for mode in ("keep","fixed","follow"):
                self.assertEqual(m.outfit_height(raw,7900,mode),raw)
            self.assertEqual(m.height_offer(raw,7900)["mode"],"keep")

    def test_shared_and_inactive_rows(self):
        raw=b'slot_layout 2\nshare_all 1\n'+row(2)+b'\n'+row()+b'\n'
        self.assertEqual(m.outfit_height(raw,7900,'fixed'),raw[:-len(row())-1]+row(height=3099)+b'\n')
        self.assertEqual(m.height_offer(raw,7900)['mode'],'fixed')

    def test_beta11_multiple_bases_and_shared_mode(self):
        first = row(1,7909).replace(b"1 -1 ", b"1 50130 ",1)
        second = row(1,7900).replace(b"1 -1 ", b"1 50150 ",1)
        original = b"\r\n".join([b"share_all 1", first, second, row(10,7909)])
        target = original[:-len(row(10,7909))] + row(10,7909,3099)
        self.assertEqual(m.height_offer(original,7909)["mode"],"fixed")
        self.assertEqual(m.outfit_height(original,7909,"fixed"),target)
        self.assertEqual(m.outfit_height(target,7909,"follow"),original)
        separate = original.replace(b"share_all 1", b"share_all 0")
        self.assertEqual(m.outfit_height(separate,7909,"fixed"),
                         separate.replace(first, first.replace(b"-1 -1 27175", b"3099 -1 27175")))
        for invalid in (original+b"\n"+first, original+b"\n"+row(10).replace(b"10 -1 ",b"10 123 ")):
            self.assertEqual(m.height_offer(invalid,7909)["mode"],"keep")
            with self.assertRaises(m.ManagerError):
                m.outfit_height(invalid,7909,"fixed")

    def test_manual_values_unchanged_for_default_action(self):
        for model in (7900,7909,7910,7929):
            for value in (-1,-2,3080,3099,3120):
                raw=b'share_all 1\n'+row(slot=model,height=value)
                self.assertEqual(m.outfit_height(raw,model,'keep'),raw)
                fixed=m.outfit_height(raw,model,'fixed')
                if value in (-2,3080,3120):
                    self.assertEqual(fixed,raw)
                    self.assertEqual(m.height_offer(raw,model)["mode"],"manual")
                    fixed=m.outfit_height(raw,model,'manual')
                self.assertEqual(fixed,b'share_all 1\n'+row(slot=model,height=3099))
                self.assertEqual(m.outfit_height(fixed,model,'follow'),b'share_all 1\n'+row(slot=model))
                self.assertEqual(m.height_offer(fixed,model)["mode"],"follow")

    def test_damaged_or_mixed_data(self):
        for data in (b'\0',b'\xff\xfe',b'10 -1 7900\n',b'share_all 1\nshare_all 0\n',row()+b'\n'+row(),
                     b'slot_layout 4\n'+row(),row().replace(b'10 -1',b'22 -1'),row()+b' 100'):
            self.assertEqual(m.outfit_height(data,7900,'keep'),data)
            self.assertEqual(m.height_offer(data,7900)['mode'],'keep')
            with self.assertRaises(m.ManagerError):m.outfit_height(data,7900,'fixed')
        data=b'share_all 1\n'+row(slot=7902).replace(b'7902 -1',b'7902 7900')
        self.assertEqual(m.outfit_height(data,7900,'fixed'),data)

    def test_plan_and_preflight(self):
        with tempfile.TemporaryDirectory() as folder:
            app=Path(folder)
            f=app/'Data'/m.HEIGHT_REL
            f.parent.mkdir(parents=True)
            f.write_bytes(b'share_all 1\n'+row())
            ctx=dict(app=app,slot=0,freeSlot=2,packageVersion="1.0.1",manifest={"skin":{"optionalHeightPercent":99}},
                     runtimeMode="full",status="已安装",canInstall=False,canRepair=False,ok=True,
                     receipt={"slot":0,"model":7900,"version":"1.0.1"},shared={})
            plan=m.height_plan(ctx)
            self.assertEqual(plan["mode"],"fixed")
            self.assertNotIn("checked",plan)
            c=m.height_edit(ctx,plan["mode"],plan["key"])
            self.assertTrue(c[m.HEIGHT_REL].endswith(row(height=3099)))
            self.assertEqual(ctx["shared"][f],m.sha256_file(f))
            f.write_bytes(f.read_bytes()+b"\n# changed")
            with self.assertRaises(m.ManagerError):
                m.height_edit(ctx,plan["mode"],plan["key"])
            self.assertEqual(m.height_edit(ctx,"keep",""),{})
            ctx["runtimeMode"]="compat"
            self.assertEqual(m.height_plan(ctx)["mode"],"keep")

    def test_old_packages_and_foreign_slots(self):
        for ctx in (dict(manifest={"skin":{}},packageVersion='1.0.0'),dict(runtimeMode='compat'),
                    dict(ok=False),dict(slot=None,freeSlot=None),dict(hasConflict=True)):
            self.assertEqual(m.height_plan(ctx)["mode"],"keep")


if __name__=='__main__': unittest.main()
