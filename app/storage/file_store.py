import os
from pathlib import Path
from typing import Protocol


class FileStore(Protocol):
    """Where the original uploaded bytes live. Disk now; S3/Blob later behind the same three methods."""

    def put(self, key: str, content: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalFileStore:
    """One file per document: <root>/<document_id>. Never the original filename (it can hold PII).
    shortcut: stored unencrypted; encryption at rest comes with the vault (I5)."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, content: bytes) -> None:
        tmp = self._path(key).with_suffix(".tmp")
        tmp.write_bytes(content)
        os.replace(tmp, self._path(key))  # atomic rename: a reader never sees a half-written file

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def _path(self, key: str) -> Path:
        path = self._root / key
        if path.parent != self._root:  # a key like "../../etc/passwd" must not escape the folder
            raise ValueError("invalid storage key")
        return path
