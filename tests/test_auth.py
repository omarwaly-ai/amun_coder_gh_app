from __future__ import annotations

import base64
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from amun_coder_gh_app.auth import append_audit, build_app_jwt, extract_owner_repo, mask_secret, scrub_text
from amun_coder_gh_app.config import ConfigurationError, load_config


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.home = Path(self.tempdir.name)
        secrets = self.home / "secrets"
        secrets.mkdir()
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.pem = self.private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        key_path = secrets / "app.pem"
        key_path.write_bytes(self.pem)
        self.env = {
            "AMUN_CODER_GH_APP_CLIENT_ID": "Iv1.example",
            "AMUN_CODER_GH_APP_INSTALLATION_ID": "123",
            "AMUN_CODER_GH_APP_PRIVATE_KEY_PATH": "app.pem",
        }
        self.config = load_config(self.env, home=self.home)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    @staticmethod
    def _decode_b64url(segment: str) -> bytes:
        return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))

    def test_jwt_uses_rs256_and_exact_github_claim_times(self) -> None:
        now = 1_800_000_000

        encoded = build_app_jwt(self.config, now=now)
        header_b64, payload_b64, signature_b64 = encoded.split(".")
        header = json.loads(self._decode_b64url(header_b64))
        claims = json.loads(self._decode_b64url(payload_b64))

        self.assertEqual(header, {"alg": "RS256", "typ": "JWT"})
        self.assertEqual(claims, {"iat": now - 60, "exp": now + 540, "iss": "Iv1.example"})
        self.private_key.public_key().verify(
            self._decode_b64url(signature_b64),
            f"{header_b64}.{payload_b64}".encode("ascii"),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )

    def test_missing_openssl_binary_fails_closed(self) -> None:
        with mock.patch("amun_coder_gh_app.auth.shutil.which", return_value=None):
            with self.assertRaisesRegex(ConfigurationError, "openssl"):
                build_app_jwt(self.config, now=1_800_000_000)

    def test_signing_fails_closed_when_key_file_is_deleted(self) -> None:
        (self.home / "secrets" / "app.pem").unlink()

        with self.assertRaisesRegex(ConfigurationError, "missing"):
            build_app_jwt(self.config, now=1_800_000_000)

    def test_percent_encoded_repository_route_uses_decoded_owner_and_repo(self) -> None:
        self.assertEqual(extract_owner_repo("/repos/%65xample/r%65po/issues/%31"), ("example", "repo"))

    def test_secret_masking_and_output_scrubbing(self) -> None:
        token = "ghs_abcdefghijklmnopqrstuvwxyz"
        app_jwt = "eyJaaaa.eyJbbbb.signature-123"
        pem_text = self.pem.decode()

        self.assertEqual(mask_secret(token), "ghs_****wxyz")
        self.assertEqual(mask_secret("short"), "****")
        scrubbed = scrub_text(f"token={token} jwt={app_jwt}\n{pem_text}")

        self.assertNotIn(token, scrubbed)
        self.assertNotIn(app_jwt, scrubbed)
        self.assertNotIn("PRIVATE KEY", scrubbed)
        self.assertNotIn(self.private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode().splitlines()[1], scrubbed)

    def test_output_scrubbing_redacts_additional_github_credentials(self) -> None:
        for prefix in ("ghp_", "ghu_", "ghr_", "github_pat_"):
            credential = f"{prefix}Abcd_1234567890"
            with self.subTest(prefix=prefix):
                self.assertEqual(
                    scrub_text(f"before {credential} after"),
                    "before [redacted] after",
                )

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "requires O_NOFOLLOW")
    def test_append_audit_rejects_symlink_without_following_it(self) -> None:
        target = self.home / "audit-target.jsonl"
        target.write_text("", encoding="utf-8")
        link = self.home / "audit.jsonl"
        link.symlink_to(target)
        real_open = os.open

        with mock.patch("amun_coder_gh_app.auth.os.open", wraps=real_open) as open_mock:
            with self.assertRaises(OSError):
                append_audit(link, action="test", method="GET", endpoint="/user", outcome="ok")

        flags = open_mock.call_args.args[1]
        self.assertTrue(flags & os.O_NOFOLLOW)
        self.assertEqual(target.read_text(encoding="utf-8"), "")

    def test_append_audit_rejects_a_non_regular_open_file(self) -> None:
        path = self.home / "audit.jsonl"
        non_regular = mock.Mock(st_mode=stat.S_IFIFO)

        with mock.patch("amun_coder_gh_app.auth.os.fstat", return_value=non_regular) as fstat_mock:
            with self.assertRaisesRegex(OSError, "regular file"):
                append_audit(path, action="test", method="GET", endpoint="/user", outcome="ok")

        fstat_mock.assert_called_once()
        self.assertEqual(path.read_bytes(), b"")

    def test_append_audit_retries_short_writes_until_record_is_complete(self) -> None:
        import json

        path = self.home / "audit.jsonl"
        real_write = os.write
        writes = []

        def short_write(descriptor, data):
            chunk = data[:max(1, len(data) // 2)]
            writes.append(len(chunk))
            return real_write(descriptor, chunk)

        with mock.patch("amun_coder_gh_app.auth.os.write", side_effect=short_write):
            append_audit(path, action="test", method="GET", endpoint="/user", outcome="ok")

        self.assertGreaterEqual(len(writes), 2)
        event = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(event["action"], "test")


if __name__ == "__main__":
    unittest.main()
