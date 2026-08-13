"""Tests for the content-addressed artifact store."""
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel import artifacts  # noqa: E402
from experiment_kernel.artifacts import ArtifactCollisionError, ArtifactError, ArtifactIntegrityError, ArtifactStore, UnsafeArtifactPathError  # noqa: E402


class ArtifactStoreTests(unittest.TestCase):
    def test_constructor_fails_closed_without_posix_descriptor_capability(self):
        with mock.patch.object(artifacts.os, "O_DIRECTORY", None):
            with self.assertRaisesRegex(ArtifactError, "POSIX"):
                ArtifactStore("/safe/root")

    def test_put_and_read_are_content_addressed_and_logical(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve() / "evidence")
            ref = store.put_bytes(b"hello", "text/plain")
            self.assertEqual(ref.digest, "sha256:" + "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")
            self.assertEqual(ref.media_type, "text/plain")
            self.assertEqual(ref.size, 5)
            self.assertNotIn(directory, repr(ref))
            self.assertEqual(store.read_bytes(ref), b"hello")
            self.assertTrue((Path(directory).resolve() / "evidence" / "sha256" / ref.digest[7:9] / ref.digest[9:]).is_file())

    def test_repeated_bytes_are_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve())
            self.assertEqual(store.put_bytes(b"same", "application/octet-stream"), store.put_bytes(b"same", "application/octet-stream"))

    def test_existing_digest_with_different_bytes_raises_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve())
            ref = store.put_bytes(b"good", "application/octet-stream")
            target = Path(directory).resolve() / "sha256" / ref.digest[7:9] / ref.digest[9:]
            target.write_bytes(b"evil")
            with self.assertRaises(ArtifactCollisionError):
                store.put_bytes(b"good", "application/octet-stream")

    def test_symlink_root_or_digest_component_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "root"
            outside = Path(directory).resolve() / "outside"
            outside.mkdir()
            root.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(UnsafeArtifactPathError):
                ArtifactStore(root)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "root"
            root.mkdir()
            (root / "sha256").symlink_to(Path(directory).resolve(), target_is_directory=True)
            with self.assertRaises(UnsafeArtifactPathError):
                ArtifactStore(root).put_bytes(b"x", "text/plain")

    def test_symlinked_ancestor_of_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            outside = Path(directory).resolve() / "outside"
            outside.mkdir()
            ancestor = Path(directory).resolve() / "ancestor"
            ancestor.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(UnsafeArtifactPathError):
                ArtifactStore(ancestor / "root").put_bytes(b"x", "text/plain")

    def test_swapped_final_path_cannot_read_through_attacker_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve() / "root")
            ref = store.put_bytes(b"good", "application/octet-stream")
            target = Path(directory).resolve() / "root" / "sha256" / ref.digest[7:9] / ref.digest[9:]
            outside = Path(directory).resolve() / "outside"
            outside.write_bytes(b"attacker bytes")
            target.unlink()
            target.symlink_to(outside)
            with self.assertRaises(UnsafeArtifactPathError):
                store.read_bytes(ref)

    def test_corruption_is_detected_on_read(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory).resolve())
            ref = store.put_bytes(b"good", "application/octet-stream")
            target = Path(directory).resolve() / "sha256" / ref.digest[7:9] / ref.digest[9:]
            target.write_bytes(b"bad")
            with self.assertRaises(ArtifactIntegrityError):
                store.read_bytes(ref)

    def test_preexisting_temp_name_is_not_unlinked_when_creation_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = ArtifactStore(root)
            digest = store._digest(b"data")
            temporary = root / "sha256" / digest[7:9] / ".artifact-fixed"
            temporary.parent.mkdir(parents=True)
            temporary.write_bytes(b"keep")
            with mock.patch.object(artifacts.secrets, "token_hex", return_value="fixed"):
                with self.assertRaises(FileExistsError):
                    store.put_bytes(b"data", "application/octet-stream")
            self.assertEqual(temporary.read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
