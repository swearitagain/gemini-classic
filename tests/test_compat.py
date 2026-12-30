"""Tests for independent launcher detection and registration-only recovery. No real game data."""
from pathlib import Path
from unittest.mock import patch
import importlib.util
import json
import tempfile
import tomllib
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "src"
spec = importlib.util.spec_from_file_location("local_installer", SOURCE / "manager.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)


PREVIOUS = "1.0.3"
CURRENT = "1.0.5"
EXPECTED = {"0.3.5", "1.0.0", "1.0.1", "1.0.2", "1.0.3", "1.0.4", "1.0.5"}


class Compatibility(unittest.TestCase):
    def test_only_published_payloads_can_migrate(self):
        current = api.PUBLISHED_PACKS[CURRENT]
        self.assertEqual(set(api.PUBLISHED_PACKS), EXPECTED)
        self.assertEqual(api.migration_problem(None, CURRENT, current), "")
        for version, digest in api.PUBLISHED_PACKS.items():
            with self.subTest(version=version):
                self.assertTrue(api.published_pack(version, digest))
                self.assertFalse(api.published_pack(version, "0" * 64))
                receipt = dict(version=version, packSha256=digest)
                self.assertEqual(api.migration_problem(receipt, CURRENT, current), "")
                self.assertTrue(api.migration_problem(receipt, CURRENT, "0" * 64))
                self.assertTrue(api.migration_problem(receipt, "unpublished", current))
                self.assertTrue(api.migration_problem(dict(receipt, version="unpublished"), CURRENT, current))
                self.assertTrue(api.migration_problem(dict(receipt, packSha256=None), CURRENT, current))

    def test_same_version_repairs_require_the_original_payload(self):
        digest = api.PUBLISHED_PACKS[CURRENT]
        receipt = dict(version=CURRENT, packSha256=digest)
        self.assertEqual(api.migration_problem(receipt, CURRENT, digest), "")
        self.assertTrue(api.migration_problem(receipt, CURRENT, "0" * 64))
        self.assertTrue(api.migration_problem(dict(receipt, packSha256="0" * 64), CURRENT, digest))


    def test_existing_signed_tables_remain_unchanged(self):
        tables = {
            "supportedRuntimes": {"2.8.2-preview-9": {"old": "version"}},
            "supportedLaunchers": {"1.3.4": {"importDll": "Import9.dll"}},
        }
        before = json.dumps(tables)
        runtimes, launchers = api.import_support(tables)
        self.assertEqual(json.dumps(tables), before)
        self.assertEqual(launchers["1.3.5"]["importDll"], "Import11.dll")
        self.assertEqual(launchers["1.3.4"]["importDll"], "Import9.dll")
        self.assertEqual(runtimes["2.8.2-preview-9"], {"old": "version"})
        expected = json.loads((SOURCE / "versions.json").read_bytes())["2.8.2-preview-11"]
        self.assertEqual({**runtimes["2.8.2-preview-11"], **launchers["1.3.5"]["files"]}, expected)
        self.assertEqual(len(launchers["1.3.5"]["files"]), 3)
        extra = json.loads((SOURCE / "extra-launchers.json").read_bytes())
        for version, entry in extra.items():
            self.assertEqual(entry, launchers[version])
        self.assertNotEqual(launchers["1.3.5"]["files"], launchers["1.3.6"]["files"])
        self.assertEqual(len(runtimes["2.8.2-preview-11"]), 2)
        self.assertEqual(api.import_support({}), (None, None))
        tables["supportedLaunchers"]["1.3.5"] = {"files": {"explicit": "version"}}
        tables["supportedRuntimes"]["2.8.2-preview-11"] = {"explicit": "release"}
        tables["supportedRuntimes"]["2.8.2-preview-13"] = {"explicit": "newer-release"}
        runtimes, launchers = api.import_support(tables)
        self.assertEqual(runtimes, tables["supportedRuntimes"])
        self.assertEqual(launchers["1.3.5"], tables["supportedLaunchers"]["1.3.5"])
        for version in extra:
            tables["supportedLaunchers"][version] = {"files": {"explicit": "also-new"}}
        self.assertEqual(api.import_support(tables), (tables["supportedRuntimes"], tables["supportedLaunchers"]))

    def test_beta13_with_existing_signed_manifest(self):
        versions = json.loads((SOURCE / "versions.json").read_bytes())
        extra = json.loads((SOURCE / "extra-launchers.json").read_bytes())
        manifest = {
            "supportedRuntimes": {
                release: {k: v for k, v in files.items() if k.startswith("Data/")}
                for release, files in versions.items() if release != "2.8.2-preview-13"
            },
            "supportedLaunchers": {"1.3.4": {"importDll": "Import9.dll"}, **extra},
        }
        before = json.dumps(manifest)
        runtimes, launchers = api.import_support(manifest)
        release = "2.8.2-preview-13"
        self.assertIn(release, runtimes)
        self.assertEqual(api.DISPLAY_VERSION_BY_RELEASE[release], "2.8.2 beta13")
        self.assertEqual(api.IMPORT_DLL_BY_RELEASE[release], "Import11.dll")
        self.assertEqual(launchers["1.3.7"]["importDll"], "Import11.dll")
        self.assertEqual({**runtimes[release], **launchers["1.3.7"]["files"]}, versions[release])
        self.assertEqual(len(runtimes[release]), 2)
        self.assertNotEqual(runtimes[release], runtimes["2.8.2-preview-11"])
        self.assertNotIn("2.8.2-preview-12", runtimes)
        self.assertEqual(json.dumps(manifest), before)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.data = root / "Data"
        self.pose = self.data / "Runtime/Native/SponsorPose/pose-retarget"
        self.pose.mkdir(parents=True)
        self.cfg = self.pose / "config.toml"
        self.cfg.write_bytes(b"# keep\r\n[[profiles]]\r\nfile = 'existing.json'\r\nsha256 = '" + b"a"*64 + b"'\r\n")
        self.profile = self.pose / "outfit.json"
        self.profile.write_bytes(b"{}")
        self.part = self.data / "Skins/_user/content/parts/hd_m_7906.partsbnd.dcx"
        self.part.parent.mkdir(parents=True)
        self.part.write_bytes(b"installed")
        pack = root / "pack"
        # Deliberately not a ZIP. A repair must not read a new asset from the selected package.
        pack.write_bytes(b"new payload")
        self.receipt = {
            "slot": 6, "model": 7906, "skinPrint": "old",
            "skinFiles": {self.part.name: api.sha256_file(self.part)},
            "poseFile": {self.profile.name: api.sha256_file(self.profile)},
        }
        self.rows = [{"slot": 6, "print": "old", "files": [
            {"name": self.part.name, "sha256": api.sha256_file(self.part)}
        ]}]
        self.entry = {"file": self.profile.name, "slot": 6, "sha256": api.sha256_file(self.profile)}
        self.ctx = dict(app=root, stateDir=root / "state", receipt=self.receipt, canInstall=False,
                        canUninstall=True, canRepair=False, installedVersion=PREVIOUS, packageVersion=CURRENT,
                        gameVersion="future", running=[], message="", shared={},
                        packPath=pack, packSha256=api.sha256_file(pack))

    def plan(self):
        api.plan_registration_repair(self.ctx, self.rows, [self.entry], {6: (self.profile.name, self.receipt)})

    def test_cross_version_transaction_changes_only_registry(self):
        self.plan()
        self.assertTrue(self.ctx["registrationOnly"] and self.ctx["canRepair"])
        with patch.object(api, "running_game_processes", return_value=[]), patch.object(api, "apply_transaction") as tx:
            result = api.do_install_or_repair(self.ctx, "repair")
        ops, receipt = tx.call_args.args[3:5]
        self.assertIs(receipt, self.receipt)
        self.assertEqual(result["installedVersion"], PREVIOUS)
        self.assertEqual(set(ops), {self.cfg.relative_to(self.data).as_posix()})
        updated = next(iter(ops.values()))
        self.assertTrue(updated.startswith(self.cfg.read_bytes()))
        rows = tomllib.loads(updated.decode())["profiles"]
        self.assertEqual(rows[1]["sha256"], api.sha256_file(self.profile))

    def test_changed_installed_part_or_profile_denies_repair(self):
        for path in (self.profile, self.part):
            original = path.read_bytes()
            self.plan()
            path.write_bytes(b"changed")
            with patch.object(api, "apply_transaction") as tx:
                with self.assertRaises(api.ManagerError):
                    api.do_install_or_repair(self.ctx, "repair")
                tx.assert_not_called()
            self.entry["sha256"] = api.sha256_file(self.profile)
            self.plan()
            self.assertFalse(self.ctx["canRepair"])
            path.write_bytes(original)
            self.entry["sha256"] = api.sha256_file(self.profile)

    def test_no_offer_when_already_registered(self):
        api.plan_registration_repair(self.ctx, self.rows, [], {})
        self.assertFalse(self.ctx["canRepair"])
        with self.assertRaises(api.ManagerError):
            api.do_install_or_repair(self.ctx, "repair")


if __name__ == "__main__":
    unittest.main()
