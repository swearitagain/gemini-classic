"""Renderer diagnostics and the per-game preference transaction, without touching Windows settings."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv.pop(1) if len(sys.argv)>1 else Path(__file__).parents[1]/"src").resolve()))
import manager as m


class Diagnostics(unittest.TestCase):
    def test_a_slider_event_is_not_a_draw(self):
        text="123 SKIN_LIGHT_LOOK actor=0 skin=1720201 brightness=1.45\nSKIN_LIGHT_TOTAL on=1 lit_draws=0 no_heap=0\n"
        self.assertEqual(m.light_counts(text),("idle",0,0))

    def test_only_the_current_run_and_final_counts(self):
        lines=("123 SKIN_LIGHT_HEAP_OFF reason=top_in_use num=1000000 flags=1\n"
               "SKIN_LIGHT_TOTAL on=1 lit_draws=0 no_heap=324 refused=1\n")
        self.assertEqual(m.light_counts(lines),("blocked",0,324))
        self.assertEqual(m.light_counts(lines+"SKIN_LIGHT_TOTAL on=1 lit_draws=9018 no_heap=0\n"),("active",9018,0))
        self.assertEqual(m.light_counts("SKIN_LIGHT_TOTAL lit_draws=0 no_heap=10 refused=1\n"),("other",0,10))
        self.assertEqual(m.light_counts("SKIN_LIGHT_HEAP_OFF reason=top_in_use num=1000000 flags=1"),("idle",0,0))
        self.assertEqual(m.light_counts(""),("idle",0,0))

    def test_option_is_scoped_to_supported_hardware_and_unassigned_games(self):
        self.assertEqual(m.gpu_option("blocked",2,None,False),"low")
        for args in (("active",2,None,False),("blocked",1,None,False),("blocked",2,"GpuPreference=2;",False),
                     ("blocked",2,"GpuPreference=1;",False),("idle",2,None,False),("blocked",2,"",False)):
            self.assertEqual(m.gpu_option(*args),"")
        self.assertEqual(m.gpu_option("active",1,"GpuPreference=1;",True),"reset")
        self.assertEqual(m.gpu_option("blocked",2,"GpuPreference=2;",True),"")

    def test_later_empty_run_does_not_hide_latest_measured_run(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            for n,text in enumerate(["SKIN_LIGHT_TOTAL lit_draws=45 no_heap=0\n",
                "SKIN_LIGHT_HEAP_OFF reason=top_in_use num=1000000 flags=1\nSKIN_LIGHT_TOTAL lit_draws=0 no_heap=4 refused=1\n",
                "SKIN_LIGHT_TOTAL lit_draws=0 no_heap=0\n"]):
                f=p/f"NR-PoseRetarget-{n}.log"
                f.write_text(text,"utf8");os.utime(f,(100+n,100+n))
            self.assertEqual(m.last_render(p),("NR-PoseRetarget-1.log","blocked",0,4))
            self.assertEqual(m.last_render(p/"none"),("", "idle",0,0))

    def test_recorded_preference_only_and_races(self):
        state=[None]
        def read():return state[0]
        def write(want):state[0]=want
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path(tmp)/"gpu.json"
            m.apply_gpu_edit("low","game1",marker,read,write)
            self.assertEqual(state[0],"GpuPreference=1;")
            self.assertTrue(m.owns_gpu_preference(marker,"game1"))
            self.assertFalse(m.owns_gpu_preference(marker,"game2"))
            with self.assertRaises(m.ManagerError):m.apply_gpu_edit("reset","game2",marker,read,write)
            state[0]="AutoHDREnable=1;"
            with self.assertRaises(m.ManagerError):m.apply_gpu_edit("reset","game1",marker,read,write)
            self.assertEqual(state[0],"AutoHDREnable=1;")
            state[0]="GpuPreference=1;"
            m.apply_gpu_edit("reset","game1",marker,read,write)
            self.assertIsNone(state[0])
            self.assertFalse(marker.exists())
            with self.assertRaises(m.ManagerError):m.apply_gpu_edit("reset","game1",marker,read,write)
            with self.assertRaises(m.ManagerError):m.apply_gpu_edit("low","game1",marker,read,lambda value:None)
            self.assertFalse(marker.exists())


if __name__=='__main__':unittest.main()
