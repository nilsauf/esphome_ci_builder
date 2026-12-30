"""Check the public Home Assistant repository and its installation button."""
from pathlib import Path
import struct
import unittest
from urllib.parse import urlencode

import yaml


ROOT = Path(__file__).resolve().parents[1]


class AppStore(unittest.TestCase):
    def test_supervisor_can_receive_a_health_event(self):
        # Supervisor waits for a health event even for HEALTHCHECK NONE.
        lines = (ROOT / "bridge/Dockerfile").read_text().splitlines()
        checks = [line for line in lines if line.startswith("HEALTHCHECK ")]
        self.assertTrue(checks)
        self.assertIn('CMD ["python3", "/app/healthcheck.py"]', checks[-1])

    def test_installation_permissions(self):
        app = ROOT / "bridge"
        config = yaml.safe_load((app / "config.yaml").read_text())
        self.assertTrue(config["ingress"] and config["host_network"] and config["hassio_api"])
        self.assertEqual(config.get("hassio_role", "default"), "default")
        self.assertFalse(config["options"]["listen_lan"])
        self.assertTrue(config.get("apparmor", True))
        for key in ("full_access", "docker_api", "homeassistant_api", "privileged", "ports", "map"):
            self.assertNotIn(key, config)
        profile = (app / "apparmor.txt").read_text()
        self.assertEqual([line.split()[1] for line in profile.splitlines() if line.startswith("profile ")],
                         [config["slug"]])

    def test_latest_release_notes(self):
        app = ROOT / "bridge"
        version = yaml.safe_load((app / "config.yaml").read_text())["version"]
        notes = (app / "CHANGELOG.md").read_text().split("\n## ")[1]
        self.assertEqual(notes.splitlines()[0], version)
        self.assertIn("\n- ", notes)

    def test_store_listing(self):
        app = ROOT / "bridge"
        intro = (app / "README.md").read_text()
        self.assertIn(yaml.safe_load((app / "config.yaml").read_text())["name"], intro)
        for name, dimensions in (("icon.png", (128, 128)), ("logo.png", (250, 100))):
            with self.subTest(name=name):
                header = (app / name).read_bytes()[:24]
                self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", header[16:]), dimensions)

    def test_readme_adds_the_public_repository(self):
        repository = yaml.safe_load((ROOT / "repository.yaml").read_text())
        addon = yaml.safe_load((ROOT / "bridge/config.yaml").read_text())
        self.assertEqual(repository["name"], addon["name"])
        self.assertEqual(repository["url"], "https://github.com/nilsauf/esphome_ci_builder")
        self.assertEqual(addon["url"], repository["url"])

        query = urlencode({"repository_url": repository["url"]})
        badge = "https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg"
        link = f"https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?{query}"
        self.assertIn(f"]({badge})]({link})", (ROOT / "README.md").read_text())
