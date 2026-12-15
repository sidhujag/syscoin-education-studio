"""Run the optional model installer only in a temporary home with synthetic assets."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request

from scripts import setup_org_models as install
from studio import org_multilingual as model
from studio import org_transcribe, org_voice


FILES = {"model.onnx": b"synthetic model", "tokenizer.json": b'{"synthetic":true}'}
VOICE = {"kokoro-v1.0.onnx": b"synthetic speech", "voices-v1.0.bin": b"synthetic speakers"}
TRANSCRIBE = {"small-encoder.int8.onnx": b"encoder", "small-decoder.int8.onnx": b"decoder",
              "small-tokens.txt": b"tokens"}
PREFIX = "sherpa-onnx-whisper-small/"


def archive(entries):
    payload = BytesIO()
    with tarfile.open(fileobj=payload, mode="w:bz2") as contents:
        for entry in entries:
            if isinstance(entry, tarfile.TarInfo):
                contents.addfile(entry)
            else:
                name, data = entry
                member = tarfile.TarInfo(name)
                member.size = len(data)
                contents.addfile(member, BytesIO(data))
    return payload.getvalue()


class ModelSetup(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.home / "offline source"
        self.source.mkdir()
        for name, data in (FILES | VOICE | TRANSCRIBE).items():
            (self.source / name).write_bytes(data)
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {"STUDIO_MEMORY_MODEL_DIR": "", "STUDIO_VOICE_DIR": "",
                                                  "STUDIO_TRANSCRIBE_DIR": ""}))
        self.enterContext(patch.object(model, "ASSETS", {k: sha256(v).hexdigest() for k, v in FILES.items()}))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network disabled")))
        self.opener = self.enterContext(patch.object(install, "build_opener"))
        self.download = self.opener.return_value.open
        self.download.side_effect = lambda url, timeout: BytesIO((FILES | VOICE)[Path(url).name])
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.err = self.enterContext(redirect_stderr(StringIO()))
        self.target = model.location()

    def test_offline_cli_verifies_files_in_runtime_location_and_skips_reinstallation(self):
        install.main(["--from-dir", str(self.source)])
        self.assertEqual(self.target, self.home / ".cache" / "syscoin-studio" / model.REVISION)
        self.assertEqual({p.name for p in self.target.iterdir()}, set(FILES))
        self.assertIn(model.REVISION[:12], self.out.getvalue())
        self.assertTrue(all(model.verified(self.target / name) for name in FILES))
        before = [(self.target / name).stat().st_ino for name in FILES]
        install.main([])
        self.assertEqual(before, [(self.target / name).stat().st_ino for name in FILES])
        self.opener.assert_not_called()

    def voice_fixture(self):
        self.assertEqual(set(org_voice.DIGESTS), set(VOICE))
        self.enterContext(patch.object(org_voice, "DIGESTS", {k: sha256(v).hexdigest() for k, v in VOICE.items()}))

    def test_voice_offline_chooses_only_full_precision_pair_and_never_touches_search(self):
        self.voice_fixture()
        (self.source / "kokoro-v1.0.int8.onnx").write_bytes(b"wrong variant")
        install.main(["--from-dir", str(self.source), "--voice"])
        voice = org_voice.location()
        self.assertEqual(voice, self.home / ".cache" / "syscoin-studio" / "voice-kokoro-v1.0")
        self.assertIn("Kokoro v1.0", self.out.getvalue())
        self.assertEqual({p.name for p in voice.iterdir()}, set(VOICE))
        self.assertTrue(all(org_voice.verified(voice / name) for name in VOICE))
        before = [(voice / name).stat().st_ino for name in VOICE]
        install.main(["--voice"])
        self.assertEqual(before, [(voice / name).stat().st_ino for name in VOICE])
        self.assertFalse(self.target.exists())
        self.opener.assert_not_called()

    def test_voice_respects_override_and_pins_only_expected_release_downloads(self):
        self.voice_fixture()
        target = self.home / "voice model"
        os.environ["STUDIO_VOICE_DIR"] = str(target)
        install.main(["--voice"])
        base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
        self.assertCountEqual([call.args[0] for call in self.download.call_args_list], [base+name for name in VOICE])
        self.assertTrue(all(org_voice.verified(target / name) for name in VOICE))
        self.assertFalse(self.target.exists())

    def test_voice_checksum_failure_publishes_neither_file_and_offline_never_downloads(self):
        self.voice_fixture()
        (self.source / "voices-v1.0.bin").write_bytes(b"mismatch")
        with self.assertRaisesRegex(ValueError, "SHA-256.*voices-v1.0.bin"):
            install.setup(self.source, voice=True)
        self.assertFalse(org_voice.location().exists())
        self.assertFalse(self.target.exists())
        self.opener.assert_not_called()

    def transcription_fixture(self):
        self.assertEqual(set(org_transcribe.DIGESTS), set(TRANSCRIBE))
        self.enterContext(patch.object(org_transcribe, "DIGESTS",
                                       {k: sha256(v).hexdigest() for k, v in TRANSCRIBE.items()}))
        self.enterContext(patch.object(org_transcribe, "_SIZES", {k: len(v) for k, v in TRANSCRIBE.items()}))
        return [(PREFIX + name, data) for name, data in TRANSCRIBE.items()]

    def test_transcription_offline_uses_flat_files_and_never_opens_an_archive(self):
        self.transcription_fixture()
        (self.source / "model.tar.bz2").write_bytes(b"unused")
        with patch.object(tarfile, "open", side_effect=AssertionError("Unexpected archive")):
            install.main(["--transcribe", "--from-dir", str(self.source)])
            target = org_transcribe.location()
            self.assertEqual(target, self.home / ".cache" / "syscoin-studio" / "whisper-small")
            self.assertEqual({p.name for p in target.iterdir()}, set(TRANSCRIBE))
            self.assertTrue(all(org_transcribe.verified(target / name) for name in TRANSCRIBE))
            install.main(["--transcribe"])
        with self.assertRaises(SystemExit) as bad:
            install.main(["--transcribe", "--voice"])
        self.assertEqual(bad.exception.code, 2)
        self.assertFalse(self.target.exists())
        self.assertFalse(org_voice.location().exists())
        self.opener.assert_not_called()

    def test_verified_archive_reads_only_named_regular_files_and_reuses_them(self):
        required = self.transcription_fixture()
        os.environ["STUDIO_TRANSCRIBE_DIR"] = str(self.home / "local recognition")
        root = tarfile.TarInfo(PREFIX)
        root.type = tarfile.DIRTYPE
        raw = archive([root, (PREFIX+"small-decoder.onnx", b"skip"), *required,
                       (PREFIX+"test_wavs/0.wav", b"skip")])
        self.download.side_effect = [BytesIO(raw)]
        seen = []
        read = tarfile.TarFile.extractfile

        def trace(reader, member):
            seen.append(member.name)
            return read(reader, member)

        with patch.object(install, "_ARCHIVE_BYTES", len(raw)), \
                patch.object(install, "_ARCHIVE_SHA256", sha256(raw).hexdigest()), \
                patch.object(tarfile.TarFile, "extract", side_effect=AssertionError("No filesystem extraction")), \
                patch.object(tarfile.TarFile, "extractall", side_effect=AssertionError("No bulk extraction")), \
                patch.object(tarfile.TarFile, "extractfile", new=trace):
            install.main(["--transcribe"])
            install.main(["--transcribe"])
        self.download.assert_called_once_with(
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-whisper-small.tar.bz2",
            timeout=45)
        self.assertEqual(seen, [name for name, _ in required])
        target = self.home / "local recognition"
        self.assertEqual({p.name for p in target.iterdir()}, set(TRANSCRIBE))
        self.assertTrue(all(org_transcribe.verified(target / name) for name in TRANSCRIBE))
        self.assertIn("Whisper Small", self.out.getvalue())

    def test_archive_is_hash_checked_before_parsing(self):
        raw = archive(self.transcription_fixture())
        self.download.side_effect = [BytesIO(raw)]
        with patch.object(install, "_ARCHIVE_BYTES", len(raw)), \
                patch.object(tarfile, "open", side_effect=AssertionError("Unverified archive was opened")), \
                self.assertRaisesRegex(ValueError, "SHA-256"):
            install.setup(transcribe=True)
        self.assertFalse(org_transcribe.location().exists())

    def test_malformed_archives_cannot_publish_or_write_outside_staging(self):
        files = self.transcription_fixture()
        variants = {
            "bad stream": b"invalid",
            "missing": archive(files[:-1]),
            "bad digest": archive([*files[:-1], (files[-1][0], b"x"*len(files[-1][1]))]),
            "duplicate": archive([*files, files[0]]),
            "parent": archive([*files, (PREFIX+"../outside", b"x")]),
            "absolute": archive([*files, (str(self.home/"outside"), b"x")]),
            "depth": archive([*files, (PREFIX+"audio/demo/example", b"x")]),
            "count": archive([*files, *((PREFIX+str(i), b"x") for i in range(65))]),
        }
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.DIRTYPE):
            unexpected = tarfile.TarInfo(files[0][0])
            unexpected.type = kind
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                unexpected.linkname = files[1][0]
            variants[kind] = archive([unexpected, *files[1:]])
        for name, raw in variants.items():
            self.download.side_effect = [BytesIO(raw)]
            with self.subTest(variant=name), patch.object(install, "_ARCHIVE_BYTES", len(raw)), \
                    patch.object(install, "_ARCHIVE_SHA256", sha256(raw).hexdigest()), self.assertRaises(ValueError):
                install.setup(transcribe=True)
            self.assertFalse(org_transcribe.location().exists())
            self.assertFalse((self.home/"outside").exists())
            self.assertEqual(list(org_transcribe.location().parent.iterdir()), [])

    def test_oversized_member_is_rejected_before_opening_it(self):
        raw = archive(self.transcription_fixture())
        self.download.side_effect = [BytesIO(raw)]
        with patch.object(install, "_ARCHIVE_BYTES", len(raw)), \
                patch.object(install, "_ARCHIVE_SHA256", sha256(raw).hexdigest()), \
                patch.dict(install._FILES, {"small-encoder.int8.onnx": (None, 2)}), \
                patch.object(tarfile.TarFile, "extractfile", side_effect=AssertionError("Oversized file read")), \
                self.assertRaisesRegex(ValueError, "small-encoder"):
            install.setup(transcribe=True)
        self.assertFalse(org_transcribe.location().exists())

    def test_network_cli_uses_only_pinned_https_paths_and_respects_override(self):
        target = self.home / "local model"
        os.environ["STUDIO_MEMORY_MODEL_DIR"] = str(target)
        install.main([])
        base = ("https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/"
                f"resolve/{model.REVISION}/")
        self.assertEqual([call.args[0] for call in self.download.call_args_list],
                         [base+"onnx/model.onnx", base+"tokenizer.json"])
        self.assertTrue(all(0 < call.kwargs["timeout"] <= 60 for call in self.download.call_args_list))
        self.assertTrue(all(isinstance(call.args[0], install._Redirects) for call in self.opener.call_args_list))
        self.assertTrue(all(model.verified(target / name) for name in FILES))
        self.assertFalse(self.target.exists())

    def test_incorrect_download_cannot_publish_a_partial_revision(self):
        self.download.side_effect = [BytesIO(FILES["model.onnx"]), BytesIO(b"incomplete")]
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
        good = self.target / "model.onnx"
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
        missing.symlink_to(self.source / "model.onnx")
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
            return BytesIO(FILES["model.onnx"])

        self.download.side_effect = concurrent_change
        with self.assertRaisesRegex(ValueError, "changed during setup"):
            install.setup()
        self.assertFalse((self.target / "model.onnx").exists())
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
        (self.target / "model.onnx").symlink_to(self.source / "model.onnx")
        with self.assertRaisesRegex(ValueError, "regular file"):
            install.setup()
        self.assertTrue((self.target / "model.onnx").is_symlink())
        self.assertEqual((self.source / "model.onnx").read_bytes(), FILES["model.onnx"])
        self.opener.assert_not_called()

    def test_redirects_stay_on_https_model_storage_and_signed_links_do_not_appear_in_errors(self):
        redirect = install._Redirects()
        request = Request("https://huggingface.co/model")
        valid = "https://cas-bridge.xethub.hf.co/path?opaque=1"
        self.assertEqual(redirect.redirect_request(request, None, 302, "", {}, valid).full_url, valid)
        github = Request("https://github.com/example")
        release = "https://release-assets.githubusercontent.com/releases/item?opaque=1"
        self.assertEqual(redirect.redirect_request(github, None, 302, "", {}, release).full_url, release)
        for original, target in ((github, valid), (request, release),
                                 (github, "https://release-assets.githubusercontent.com.example.com")):
            with self.assertRaises(ValueError):
                redirect.redirect_request(original, None, 302, "", {}, target)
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
        with patch.dict(install._FILES, {"model.onnx": ("onnx/model.onnx", 2)}), \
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
