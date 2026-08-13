"""POSIX-only descriptor-relative, content-addressed evidence storage."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import secrets
import stat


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
        self._ensure_posix_capabilities()
        supplied = Path(root)
        if ".." in supplied.parts or supplied.is_symlink():
            raise UnsafeArtifactPathError("unsafe artifact root")
        self._root = Path(os.path.abspath(os.fspath(supplied)))

    @staticmethod
    def _ensure_posix_capabilities():
        directory = getattr(os, "O_DIRECTORY", None)
        nofollow = getattr(os, "O_NOFOLLOW", None)
        if not isinstance(directory, int) or not isinstance(nofollow, int) or os.open not in os.supports_dir_fd:
            raise ArtifactError("ArtifactStore requires POSIX descriptor-relative filesystem support")

    @staticmethod
    def _digest(data):
        return "sha256:" + hashlib.sha256(data).hexdigest()

    @staticmethod
    def _valid_digest(digest):
        return (isinstance(digest, str) and len(digest) == 71 and
                digest.startswith("sha256:") and
                all(ch in "0123456789abcdef" for ch in digest[7:]))

    def _open_directory(self, parent_fd, name, create=False):
        try:
            return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
        except FileNotFoundError:
            if not create:
                raise
            try:
                os.mkdir(name, mode=0o700, dir_fd=parent_fd)
            except FileExistsError:
                pass
            try:
                return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            except OSError as error:
                raise UnsafeArtifactPathError("unsafe artifact component") from error
        except OSError as error:
            raise UnsafeArtifactPathError("unsafe artifact component") from error

    def _root_fd(self):
        fd = os.open(os.sep, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in self._root.parts:
                if part != os.sep:
                    next_fd = self._open_directory(fd, part, create=True)
                    os.close(fd)
                    fd = next_fd
            return fd
        except Exception:
            os.close(fd)
            raise

    def _artifact_directory(self, digest):
        if not self._valid_digest(digest):
            raise ValueError("invalid artifact digest")
        root_fd = self._root_fd()
        try:
            algorithm_fd = self._open_directory(root_fd, "sha256", create=True)
            shard_fd = self._open_directory(algorithm_fd, digest[7:9], create=True)
        except Exception:
            os.close(root_fd)
            try:
                os.close(algorithm_fd)
            except UnboundLocalError:
                pass
            raise
        os.close(root_fd)
        os.close(algorithm_fd)
        return shard_fd, digest[9:]

    @staticmethod
    def _read_fd(fd):
        chunks = []
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)

    def _read_file(self, directory_fd, name):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
        except FileNotFoundError:
            raise
        except OSError as error:
            raise UnsafeArtifactPathError("unsafe artifact target") from error
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise UnsafeArtifactPathError("artifact target is not a regular file")
            return self._read_fd(fd)
        finally:
            os.close(fd)

    @staticmethod
    def _write_all(fd, data):
        offset = 0
        while offset < len(data):
            offset += os.write(fd, data[offset:])

    def put_bytes(self, data, media_type):
        if not isinstance(data, bytes) or not isinstance(media_type, str) or not media_type:
            raise ValueError("data must be bytes and media_type must be non-empty")
        digest = self._digest(data)
        directory_fd, name = self._artifact_directory(digest)
        temporary = ".artifact-" + secrets.token_hex(16)
        temporary_owned = False
        try:
            temp_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
            temporary_owned = True
            try:
                self._write_all(temp_fd, data)
                os.fsync(temp_fd)
            finally:
                os.close(temp_fd)
            try:
                os.link(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)
                os.fsync(directory_fd)
            except FileExistsError:
                if self._read_file(directory_fd, name) != data:
                    raise ArtifactCollisionError("existing artifact differs for digest")
            if self._digest(self._read_file(directory_fd, name)) != digest:
                raise ArtifactIntegrityError("artifact failed digest verification")
        finally:
            if temporary_owned:
                try:
                    os.unlink(temporary, dir_fd=directory_fd)
                except FileNotFoundError:
                    pass
            os.close(directory_fd)
        return ArtifactRef(digest=digest, media_type=media_type, size=len(data))

    def read_bytes(self, ref):
        if not isinstance(ref, ArtifactRef):
            raise TypeError("ref must be an ArtifactRef")
        directory_fd, name = self._artifact_directory(ref.digest)
        try:
            try:
                data = self._read_file(directory_fd, name)
            except FileNotFoundError:
                raise ArtifactIntegrityError("artifact is missing") from None
        finally:
            os.close(directory_fd)
        if len(data) != ref.size or self._digest(data) != ref.digest:
            raise ArtifactIntegrityError("artifact digest mismatch")
        return data

    def read_digest(self, digest):
        """Read a content-addressed JSON/result artifact when its size is unknown."""
        if not self._valid_digest(digest):
            raise ValueError("invalid artifact digest")
        directory_fd, name = self._artifact_directory(digest)
        try:
            data = self._read_file(directory_fd, name)
        finally:
            os.close(directory_fd)
        if self._digest(data) != digest:
            raise ArtifactIntegrityError("artifact digest mismatch")
        return data
