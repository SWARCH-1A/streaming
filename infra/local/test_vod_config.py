"""Regression tests for generated VOD credentials used by MinIO's CLI."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from infra.local import vod_config


class VodConfig(unittest.TestCase):
    def test_generated_credentials_do_not_start_with_a_cli_option_prefix(self):
        generated = "-" + "a" * 47
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "environment.env").write_text(f"P1_STATE={state}\n", encoding="utf-8")
            with patch.object(vod_config.secrets, "token_urlsafe", return_value=generated), \
                    patch.object(vod_config.runpy, "run_path", return_value={"certificate": lambda *_: None}):
                env = vod_config.initialize({}, state, lambda *_args, **_kwargs: None)

        for key in ("MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD", "VOD_S3_PASSWORD", "MEDIA_S3_PASSWORD"):
            self.assertEqual(env[key], "S" + generated)
            self.assertFalse(env[key].startswith("-"))

    def test_existing_credentials_are_preserved(self):
        existing = "-" + "e" * 47
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "environment.env").write_text(f"MINIO_ROOT_PASSWORD={existing}\n", encoding="utf-8")
            env = {"MINIO_ROOT_PASSWORD": existing}
            with patch.object(vod_config.runpy, "run_path", return_value={"certificate": lambda *_: None}):
                vod_config.initialize(env, state, lambda *_args, **_kwargs: None)

        self.assertEqual(env["MINIO_ROOT_PASSWORD"], existing)


if __name__ == "__main__":
    unittest.main()
