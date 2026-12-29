from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from amun_coder_gh_app.config import (
    ConfigurationError,
    app_credentials_attempted,
    app_credentials_configured,
    load_config,
    validate_key_file,
)


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.home = Path(self.tempdir.name)
        self.secrets = self.home / "secrets"
        self.secrets.mkdir()
        self.key = self.secrets / "app.pem"
        self.key.write_text("-----BEGIN PRIVATE KEY-----\ntest\n-----END PRIVATE KEY-----\n")
        self.env = {
            "AMUN_CODER_GH_APP_CLIENT_ID": "Iv1.example",
            "AMUN_CODER_GH_APP_INSTALLATION_ID": "123",
            "AMUN_CODER_GH_APP_PRIVATE_KEY_PATH": "app.pem",
        }

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_loads_client_id_and_single_installation_without_key_material(self) -> None:
        config = load_config(self.env, home=self.home)

        self.assertEqual(config.issuer, "Iv1.example")
        self.assertEqual(config.installation_id, "123")
        self.assertEqual(config.private_key_path, self.key.resolve())
        self.assertNotIn("pem", vars(config))
        self.assertNotIn("private_key", vars(config))

    def test_unconfigured_and_partially_configured_are_distinct(self) -> None:
        self.assertFalse(app_credentials_attempted({}))
        self.assertFalse(app_credentials_configured({}))
        self.assertTrue(app_credentials_attempted({"AMUN_CODER_GH_APP_CLIENT_ID": "123"}))
        self.assertFalse(app_credentials_configured({"AMUN_CODER_GH_APP_CLIENT_ID": "123"}))
        self.assertTrue(app_credentials_configured(self.env))
        with self.assertRaises(ConfigurationError):
            load_config({"AMUN_CODER_GH_APP_CLIENT_ID": "123"}, home=self.home)

    def test_unprefixed_variables_from_another_plugin_are_ignored(self) -> None:
        legacy = {
            "GITHUB_APP_CLIENT_ID": "Iv1.other-plugin",
            "GITHUB_APP_INSTALLATION_ID": "999",
            "GITHUB_APP_PRIVATE_KEY_PATH": "other-plugin.pem",
        }

        self.assertFalse(app_credentials_attempted(legacy))
        self.assertFalse(app_credentials_configured(legacy))
        with self.assertRaisesRegex(ConfigurationError, "AMUN_CODER_GH_APP_CLIENT_ID"):
            load_config(legacy, home=self.home)

    def test_absolute_private_key_path_inside_secrets_is_accepted(self) -> None:
        self.env["AMUN_CODER_GH_APP_PRIVATE_KEY_PATH"] = str(self.key.resolve())

        config = load_config(self.env, home=self.home)

        self.assertEqual(config.private_key_path, self.key.resolve())

    def test_rejects_key_paths_outside_secrets(self) -> None:
        self.env["AMUN_CODER_GH_APP_PRIVATE_KEY_PATH"] = "../app.pem"

        with self.assertRaisesRegex(ConfigurationError, "secrets"):
            load_config(self.env, home=self.home)

    def test_rejects_inline_and_command_key_sources(self) -> None:
        for name in ("AMUN_CODER_GH_APP_PRIVATE_KEY", "AMUN_CODER_GH_APP_PRIVATE_KEY_CMD"):
            with self.subTest(name=name):
                env = dict(self.env)
                env.pop("AMUN_CODER_GH_APP_PRIVATE_KEY_PATH")
                env[name] = "not-allowed"
                with self.assertRaises(ConfigurationError):
                    load_config(env, home=self.home)

    def test_nested_private_key_path_is_validated_relative_to_secrets(self) -> None:
        nested = self.secrets / "keys"
        nested.mkdir()
        nested_key = nested / "app.pem"
        nested_key.write_bytes(self.key.read_bytes())
        self.env["AMUN_CODER_GH_APP_PRIVATE_KEY_PATH"] = "keys/app.pem"

        config = load_config(self.env, home=self.home)

        self.assertEqual(validate_key_file(config), nested_key.resolve())

    def test_validate_key_file_never_returns_key_material(self) -> None:
        config = load_config(self.env, home=self.home)

        self.assertEqual(validate_key_file(config), self.key.resolve())

    def test_rejects_non_numeric_installation_id(self) -> None:
        self.env["AMUN_CODER_GH_APP_INSTALLATION_ID"] = "not-numeric"
        with self.assertRaisesRegex(ConfigurationError, "numeric"):
            load_config(self.env, home=self.home)


if __name__ == "__main__":
    unittest.main()
