"""Tests for the content-addressed artifact store."""
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from experiment_kernel.artifacts import ArtifactCollisionError, ArtifactIntegrityError, ArtifactStore, UnsafeArtifactPathError  # noqa: E402


class ArtifactStoreTests(unittest.TestCase):
    def test_put_and_read_are_content_addressed_and_logical(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "evidence")
            ref = store.put_bytes(b"hello", "text/plain")
            self.assertEqual(ref.digest, "sha256:" + "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")
            self.assertEqual(ref.media_type, "text/plain")
            self.assertEqual(ref.size, 5)
            self.assertNotIn(directory, repr(ref))
            self.assertEqual(store.read_bytes(ref), b"hello")
            self.assertTrue((Path(directory) / "evidence" / "sha256" / ref.digest[7:9] / ref.digest[9:]).is_file())

    def test_repeated_bytes_are_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory))
            self.assertEqual(store.put_bytes(b"same", "application/octet-stream"), store.put_bytes(b"same", "application/octet-stream"))

    def test_existing_digest_with_different_bytes_raises_collision(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory))
            ref = store.put_bytes(b"good", "application/octet-stream")
            target = Path(directory) / "sha256" / ref.digest[7:9] / ref.digest[9:]
            target.write_bytes(b"evil")
            with self.assertRaises(ArtifactCollisionError):
                store.put_bytes(b"good", "application/octet-stream")

    def test_symlink_root_or_digest_component_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "root"
            outside = Path(directory) / "outside"
            outside.mkdir()
            root.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(UnsafeArtifactPathError):
                ArtifactStore(root)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "root"
            root.mkdir()
            (root / "sha256").symlink_to(Path(directory), target_is_directory=True)
            with self.assertRaises(UnsafeArtifactPathError):
                ArtifactStore(root).put_bytes(b"x", "text/plain")

    def test_corruption_is_detected_on_read(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory))
            ref = store.put_bytes(b"good", "application/octet-stream")
            target = Path(directory) / "sha256" / ref.digest[7:9] / ref.digest[9:]
            target.write_bytes(b"bad")
            with self.assertRaises(ArtifactIntegrityError):
                store.read_bytes(ref)


if __name__ == "__main__":
    unittest.main()
