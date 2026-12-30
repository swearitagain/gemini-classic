"""Version-independent import planning. No live game writes."""
import importlib.util
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "src"
spec = importlib.util.spec_from_file_location("capability_manager", SOURCE / "manager.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

class NativeCapabilities(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.root / "App"
        self.runtime = {
          "Data/Runtime/Native/WardrobePanel/WardrobePanel.dll": b"wardrobe",
          "Data/Runtime/Native/SponsorPose/NR-PoseRetarget.dll": b"pose"}
        self.launcher = {x: x.encode() for x in ("NightreignModLauncher.Core.dll", "NightreignModLauncher.Infrastructure.dll", "coreclr.dll")}
        for rel, data in {**self.runtime, **self.launcher}.items():
            p = self.app / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
        for n in ("Import8.dll", "Import9.dll", "Import11.dll"):
            (self.root / n).write_bytes(b"adapter")
        self.manifest = {
          "supportedRuntimes": {"known": {k: api.sha256_bytes(v) for k, v in self.runtime.items()}},
          "supportedLaunchers": {"known-launcher": {"files": {k: api.sha256_bytes(v) for k, v in self.launcher.items()}, "importDll": "Import9.dll"}}}
        self.patch = patch.object(api, "ROOT", self.root); self.patch.start(); self.addCleanup(self.patch.stop)
    def plan(self, version="known"):
        return api.native_import_plan(self.app, version, self.manifest)
    def test_known_runtime_keeps_adapter_and_integrity_validation(self):
        plan = self.plan()
        self.assertEqual(plan["runtimeMode"], "full")
        self.assertEqual(plan["importDllName"], "Import9.dll")
        self.assertFalse(plan["errors"])
        (self.app / next(iter(self.runtime))).write_bytes(b"changed")
        self.assertTrue(self.plan()["errors"])
    def test_future_runtime_is_not_a_version_veto(self):
        for version in ("2.8.2-preview-14", "4.0.0-preview-123", ""):
            plan = self.plan(version)
            self.assertEqual(plan["runtimeMode"], "probe")
            self.assertFalse(plan["errors"])
            self.assertEqual(plan["importDllName"], "Import9.dll")
    def test_future_launcher_uses_latest_adapter_for_actual_staging(self):
        (self.app / "NightreignModLauncher.Infrastructure.dll").write_bytes(b"new-launcher")
        plan = self.plan("future")
        self.assertFalse(plan["errors"])
        self.assertEqual(plan["runtimeMode"], "probe")
        self.assertEqual(plan["importDllName"], "Import11.dll")
    def test_future_does_not_hide_missing_runtime_or_launcher(self):
        for rel in [*self.runtime, *self.launcher]:
            f=self.app/rel; raw=f.read_bytes(); f.unlink()
            self.assertTrue(self.plan("future")["errors"], rel)
            f.write_bytes(raw)
    def test_missing_adapter_does_not_offer_import(self):
        (self.root / "Import9.dll").unlink()
        self.assertTrue(self.plan("future")["errors"])
    def test_unknown_adapter_from_package_is_rejected(self):
        self.manifest["supportedLaunchers"]["known-launcher"]["importDll"] = "other.dll"
        with self.assertRaises(api.ManagerError): self.plan()
