"""Run the hosted model installer only in a temporary home with synthetic assets."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request

from scripts import setup_org_models as install
from studio import org_multilingual as model


FILES = {"model_qint8_avx512.onnx": b"synthetic model", "tokenizer.json": b'{"synthetic":true}'}
class ModelSetup(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.home / "offline source"
        self.source.mkdir()
        for name, data in FILES.items():
            (self.source / name).write_bytes(data)
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {"STUDIO_MEMORY_MODEL_DIR": str(self.home / "build" / "model")}))
        self.enterContext(patch.object(model, "ASSETS", {k: sha256(v).hexdigest() for k, v in FILES.items()}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network disabled")))
        self.opener = self.enterContext(patch.object(install, "build_opener"))
        self.download = self.opener.return_value.open
        self.download.side_effect = lambda url, timeout: BytesIO(FILES[Path(url).name])
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.err = self.enterContext(redirect_stderr(StringIO()))
        self.target = model.location()

    def test_offline_cli_verifies_files_in_runtime_location_and_skips_reinstallation(self):
        install.main(["--from-dir", str(self.source)])
        self.assertEqual(self.target, self.home / "build" / "model")
        self.assertEqual({p.name for p in self.target.iterdir()}, set(FILES))
        self.assertIn(model.REVISION[:12], self.out.getvalue())
        self.assertTrue(all(model.verified(self.target / name) for name in FILES))
        before = [(self.target / name).stat().st_ino for name in FILES]
        install.main([])
        self.assertEqual(before, [(self.target / name).stat().st_ino for name in FILES])
        self.opener.assert_not_called()

    def test_network_cli_uses_only_pinned_https_paths_and_respects_override(self):
        target = self.home / "local model"
        os.environ["STUDIO_MEMORY_MODEL_DIR"] = str(target)
        install.main([])
        base = ("https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/"
                f"resolve/{model.REVISION}/")
        self.assertEqual([call.args[0] for call in self.download.call_args_list],
                         [base+"onnx/model_qint8_avx512.onnx", base+"tokenizer.json"])
        self.assertTrue(all(0 < call.kwargs["timeout"] <= 60 for call in self.download.call_args_list))
        self.assertTrue(all(isinstance(call.args[0], install._Redirects) for call in self.opener.call_args_list))
        self.assertTrue(all(model.verified(target / name) for name in FILES))
        self.assertFalse(self.target.exists())

    def test_incorrect_download_cannot_publish_a_partial_revision(self):
        self.download.side_effect = [BytesIO(FILES["model_qint8_avx512.onnx"]), BytesIO(b"incomplete")]
        with self.assertRaisesRegex(ValueError, "SHA-256.*tokenizer.json"):
            install.setup()
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.target.parent.iterdir()), [])

    def test_failed_offline_update_keeps_existing_pair_and_repair_preserves_other_files(self):
        self.target.mkdir(parents=True)
        for name in [*FILES, "readme.txt"]:
            (self.target / name).write_bytes(b"previous")
        (self.source / "tokenizer.json").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            install.setup(self.source)
        self.assertTrue(all(file.read_bytes() == b"previous" for file in self.target.iterdir()))
        self.opener.assert_not_called()
        good = self.target / "model_qint8_avx512.onnx"
        good.write_bytes(FILES[good.name])
        inode = good.stat().st_ino
        self.assertEqual(install.setup(), self.target)
        self.download.assert_called_once()
        self.assertTrue(self.download.call_args.args[0].endswith("/tokenizer.json"))
        self.assertEqual(good.stat().st_ino, inode)
        self.assertEqual((self.target / "readme.txt").read_bytes(), b"previous")
        self.assertTrue(all(model.verified(self.target / name) for name in FILES))

    def test_bad_source_never_falls_back_to_a_download(self):
        missing = self.source / "tokenizer.json"
        missing.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            install.setup(self.source)
        missing.symlink_to(self.source / "model_qint8_avx512.onnx")
        with self.assertRaisesRegex(ValueError, "regular file"):
            install.setup(self.source)
        missing.unlink()
        missing.mkdir()
        with self.assertRaisesRegex(ValueError, "regular file"):
            install.setup(self.source)
        self.assertFalse(self.target.exists())
        self.opener.assert_not_called()

    def test_repair_rechecks_reused_files_before_publishing(self):
        self.target.mkdir(parents=True)
        existing = self.target / "tokenizer.json"
        existing.write_bytes(FILES["tokenizer.json"])

        def concurrent_change(url, timeout):
            existing.write_bytes(b"changed during download")
            return BytesIO(FILES["model_qint8_avx512.onnx"])

        self.download.side_effect = concurrent_change
        with self.assertRaisesRegex(ValueError, "changed during setup"):
            install.setup()
        self.assertFalse((self.target / "model_qint8_avx512.onnx").exists())
        self.assertEqual(existing.read_bytes(), b"changed during download")

    def test_unsafe_destinations_and_links_are_rejected_before_network_or_writes(self):
        link = self.home / "redirect"
        link.symlink_to(self.source, target_is_directory=True)
        for path in ("/", self.home, "relative", link, link / "nested", self.home / ".." / "elsewhere"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                os.environ["STUDIO_MEMORY_MODEL_DIR"] = str(path)
                install.setup()
        os.environ["STUDIO_MEMORY_MODEL_DIR"] = str(self.target)
        self.target.mkdir(parents=True)
        (self.target / "model_qint8_avx512.onnx").symlink_to(self.source / "model_qint8_avx512.onnx")
        with self.assertRaisesRegex(ValueError, "regular file"):
            install.setup()
        self.assertTrue((self.target / "model_qint8_avx512.onnx").is_symlink())
        self.assertEqual((self.source / "model_qint8_avx512.onnx").read_bytes(), FILES["model_qint8_avx512.onnx"])
        self.opener.assert_not_called()

    def test_redirects_stay_on_https_model_storage_and_signed_links_do_not_appear_in_errors(self):
        redirect = install._Redirects()
        request = Request("https://huggingface.co/model")
        valid = "https://cas-bridge.xethub.hf.co/path?opaque=1"
        self.assertEqual(redirect.redirect_request(request, None, 302, "", {}, valid).full_url, valid)
        with self.assertRaises(ValueError):
            redirect.redirect_request(request, None, 302, "", {}, "https://release-assets.githubusercontent.com")
        for url in ("http://huggingface.co", "https://huggingface.co.example.com",
                    "https://user@huggingface.co", "https://cdn.hf.co:80", "file:///tmp/a"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                redirect.redirect_request(request, None, 302, "", {}, url)
        self.download.side_effect = URLError(valid)
        with self.assertRaises(SystemExit) as failure:
            install.main([])
        self.assertEqual(failure.exception.code, 1)
        self.assertNotIn("opaque", self.err.getvalue())
        self.assertFalse(self.target.exists())

    def test_size_limit_and_destination_change_cancel_publication(self):
        with patch.dict(install._FILES, {"model_qint8_avx512.onnx": ("onnx/model_qint8_avx512.onnx", 2)}), \
                self.assertRaisesRegex(ValueError, "limit"):
            install.setup(self.source)
        self.assertFalse(self.target.exists())

        def redirect_on_last_file(url, timeout):
            if url.endswith("tokenizer.json"):
                self.target.symlink_to(self.source, target_is_directory=True)
            return BytesIO(FILES[Path(url).name])

        self.download.side_effect = redirect_on_last_file
        with self.assertRaises(ValueError):
            install.setup()
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])
