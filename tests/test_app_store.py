"""Check the public Home Assistant repository and its installation button."""
from pathlib import Path
import unittest
from urllib.parse import urlencode

import yaml


ROOT = Path(__file__).resolve().parents[1]


class AppStore(unittest.TestCase):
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
