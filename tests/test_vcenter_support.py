import importlib.util
import json
import os
from pathlib import Path
from unittest import TestCase, mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATHS = [
    REPO_ROOT / "debian_upgrade_11to12.py",
    REPO_ROOT / "debian_upgrade_12to13.py",
]


def load_script(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class VCenterSupportTests(TestCase):
    def test_vcenter_snapshot_flags_are_disabled_by_default(self):
        for script_path in SCRIPT_PATHS:
            with self.subTest(script=script_path.name):
                module = load_script(script_path)
                args = module.build_argument_parser().parse_args(["debian-host.example.com"])

                self.assertFalse(args.with_vcenter_snapshot)
                self.assertFalse(args.delete_vcenter_snapshot_after_success)
                self.assertIsNone(module.create_vcenter_snapshot_if_requested("debian-host.example.com", args))

    def test_vcenter_snapshot_requires_credentials_and_mapping_when_enabled(self):
        for script_path in SCRIPT_PATHS:
            with self.subTest(script=script_path.name):
                module = load_script(script_path)
                args = module.build_argument_parser().parse_args([
                    "debian-host.example.com",
                    "--with-vcenter-snapshot",
                    "--vcenter-map",
                    "missing-map.json",
                ])

                with mock.patch.dict(os.environ, {}, clear=True):
                    with self.assertRaisesRegex(ValueError, "VCENTER_HOST"):
                        module.load_vcenter_snapshot_config("debian-host.example.com", args)

    def test_vcenter_snapshot_loads_vm_id_mapping(self):
        for script_path in SCRIPT_PATHS:
            with self.subTest(script=script_path.name):
                module = load_script(script_path)
                map_path = REPO_ROOT / "tests" / f"{script_path.stem}-vm-id-map.json"
                map_path.write_text(
                    json.dumps({"hosts": {"debian-host.example.com": {"vm_id": "vm-example-id"}}}),
                    encoding="utf-8",
                )
                self.addCleanup(lambda p=map_path: p.unlink(missing_ok=True))
                args = module.build_argument_parser().parse_args([
                    "debian-host.example.com",
                    "--with-vcenter-snapshot",
                    "--vcenter-map",
                    str(map_path),
                ])

                env = {
                    "VCENTER_HOST": "vcenter.example.com",
                    "VCENTER_USER": "administrator@example.com",
                    "VCENTER_PASSWORD": "secret",
                }
                with mock.patch.dict(os.environ, env, clear=True):
                    config = module.load_vcenter_snapshot_config("debian-host.example.com", args)

                self.assertEqual(config["vcenter_host"], "vcenter.example.com")
                self.assertEqual(config["vm_id"], "vm-example-id")
                self.assertIsNone(config["vm_name"])

    def test_vcenter_snapshot_loads_vm_name_mapping_for_user_adapters(self):
        for script_path in SCRIPT_PATHS:
            with self.subTest(script=script_path.name):
                module = load_script(script_path)
                map_path = REPO_ROOT / "tests" / f"{script_path.stem}-vm-name-map.json"
                map_path.write_text(
                    json.dumps({"debian-host.example.com": {"vm_name": "Debian Host"}}),
                    encoding="utf-8",
                )
                self.addCleanup(lambda p=map_path: p.unlink(missing_ok=True))
                args = module.build_argument_parser().parse_args([
                    "debian-host.example.com",
                    "--with-vcenter-snapshot",
                    "--vcenter-map",
                    str(map_path),
                ])

                env = {
                    "VCENTER_HOST": "vcenter.example.com",
                    "VCENTER_USER": "administrator@example.com",
                    "VCENTER_PASSWORD": "secret",
                }
                with mock.patch.dict(os.environ, env, clear=True):
                    config = module.load_vcenter_snapshot_config("debian-host.example.com", args)

                self.assertIsNone(config["vm_id"])
                self.assertEqual(config["vm_name"], "Debian Host")
