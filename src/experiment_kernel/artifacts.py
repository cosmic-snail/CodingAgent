"""Local, content-addressed evidence storage with no path-bearing references."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import tempfile


class ArtifactError(RuntimeError):
    pass


class UnsafeArtifactPathError(ArtifactError):
    pass


class ArtifactCollisionError(ArtifactError):
    pass


class ArtifactIntegrityError(ArtifactError):
    pass


@dataclass(frozen=True)
class ArtifactRef:
    digest: str
    media_type: str
    size: int


class ArtifactStore:
    """Store bytes under ``sha256/aa/bb...`` without exposing local paths."""
    def __init__(self, root):
        root = Path(root)
        if ".." in root.parts or root.is_symlink():
            raise UnsafeArtifactPathError("unsafe artifact root")
        self._root = root

    @staticmethod
    def _digest(data):
        return "sha256:" + hashlib.sha256(data).hexdigest()

    def _directory(self, digest):
        if not isinstance(digest, str) or len(digest) != 71 or not digest.startswith("sha256:"):
            raise ValueError("invalid artifact digest")
        hex_digest = digest[7:]
        if any(ch not in "0123456789abcdef" for ch in hex_digest):
            raise ValueError("invalid artifact digest")
        if self._root.is_symlink():
            raise UnsafeArtifactPathError("artifact root is a symlink")
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self._root.is_symlink() or not self._root.is_dir():
            raise UnsafeArtifactPathError("unsafe artifact root")
        algorithm = self._root / "sha256"
        algorithm.mkdir(mode=0o700, exist_ok=True)
        if algorithm.is_symlink() or not algorithm.is_dir():
            raise UnsafeArtifactPathError("unsafe artifact component")
        directory = algorithm / hex_digest[:2]
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            raise UnsafeArtifactPathError("unsafe artifact component")
        return directory, directory / hex_digest[2:]

    def put_bytes(self, data, media_type):
        if not isinstance(data, bytes) or not isinstance(media_type, str) or not media_type:
            raise ValueError("data must be bytes and media_type must be non-empty")
        digest = self._digest(data)
        directory, target = self._directory(digest)
        if target.is_symlink():
            raise UnsafeArtifactPathError("artifact target is a symlink")
        fd, temporary = tempfile.mkstemp(prefix=".artifact-", dir=str(directory))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, target)
            except FileExistsError:
                if target.is_symlink():
                    raise UnsafeArtifactPathError("artifact target is a symlink")
                try:
                    existing = target.read_bytes()
                except OSError as error:
                    raise UnsafeArtifactPathError("artifact target is unsafe") from error
                if existing != data:
                    raise ArtifactCollisionError("existing artifact differs for digest")
            else:
                directory_fd = os.open(str(directory), os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            if self._digest(target.read_bytes()) != digest:
                raise ArtifactIntegrityError("artifact failed digest verification")
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        return ArtifactRef(digest=digest, media_type=media_type, size=len(data))

    def read_bytes(self, ref):
        if not isinstance(ref, ArtifactRef):
            raise TypeError("ref must be an ArtifactRef")
        _, target = self._directory(ref.digest)
        if target.is_symlink():
            raise UnsafeArtifactPathError("artifact target is a symlink")
        try:
            data = target.read_bytes()
        except FileNotFoundError:
            raise ArtifactIntegrityError("artifact is missing") from None
        if len(data) != ref.size or self._digest(data) != ref.digest:
            raise ArtifactIntegrityError("artifact digest mismatch")
        return data
