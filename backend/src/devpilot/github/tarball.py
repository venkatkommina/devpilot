import gzip
import io
import tarfile
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath

_VENDORED_DIRECTORIES = frozenset(
    {".git", "node_modules", "vendor", "venv", ".venv", "__pycache__"}
)
_LANGUAGES = {
    ".c": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cs": "csharp",
    ".css": "css",
    ".go": "go",
    ".h": "c",
    ".hpp": "cpp",
    ".html": "html",
    ".java": "java",
    ".js": "javascript",
    ".json": "json",
    ".jsx": "javascript",
    ".kt": "kotlin",
    ".md": "markdown",
    ".php": "php",
    ".py": "python",
    ".rb": "ruby",
    ".rs": "rust",
    ".sh": "shell",
    ".sql": "sql",
    ".swift": "swift",
    ".toml": "toml",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".yaml": "yaml",
    ".yml": "yaml",
}


class ArchiveError(Exception):
    pass


class UnsafeArchiveError(ArchiveError):
    pass


class ArchiveLimitError(ArchiveError):
    pass


@dataclass(frozen=True)
class ArchiveLimits:
    max_files: int
    max_file_bytes: int
    max_uncompressed_bytes: int


@dataclass(frozen=True)
class SourceFile:
    path: str
    language: str | None
    size_bytes: int
    line_count: int
    content: str


@dataclass(frozen=True)
class ArchiveContents:
    files: list[SourceFile]
    skipped_count: int


class _CappedReader(io.RawIOBase):
    # Limits what tarfile can ever see, including headers, which per-member sizes don't cover.
    def __init__(self, source: gzip.GzipFile, limit: int) -> None:
        self._source = source
        self._limit = limit
        self._total = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._source.read(size)
        self._total += len(chunk)
        if self._total > self._limit:
            raise ArchiveLimitError(f"Repository is larger than {self._limit} bytes uncompressed.")
        return chunk


def read_tarball(data: bytes, limits: ArchiveLimits) -> ArchiveContents:
    files: dict[str, SourceFile] = {}
    skipped = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as unzipped:
            reader = _CappedReader(unzipped, limits.max_uncompressed_bytes)
            with tarfile.open(fileobj=reader, mode="r|") as archive:
                for member in archive:
                    path = _repository_path(member.name)
                    if member.isdir():
                        continue
                    source = _read_member(archive, member, path, limits) if path else None
                    if source is None or source.path in files:
                        skipped += 1
                        continue
                    if len(files) >= limits.max_files:
                        raise ArchiveLimitError(
                            f"Repository has more than {limits.max_files} files."
                        )
                    files[source.path] = source
    except (tarfile.TarError, gzip.BadGzipFile, zlib.error, EOFError) as exc:
        raise ArchiveError("Repository archive is corrupt.") from exc
    return ArchiveContents(files=list(files.values()), skipped_count=skipped)


def _repository_path(name: str) -> str:
    parts = name.split("/")
    if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/"):
        raise UnsafeArchiveError("Repository archive contains an unsafe path.")
    # GitHub wraps everything in an "{owner}-{name}-{sha}/" directory
    return "/".join(part for part in parts[1:] if part not in {"", "."})


def _read_member(
    archive: tarfile.TarFile, member: tarfile.TarInfo, path: str, limits: ArchiveLimits
) -> SourceFile | None:
    # symlinks, hardlinks, devices and FIFOs are never followed or read
    if not member.isreg() or member.size > limits.max_file_bytes:
        return None
    if _VENDORED_DIRECTORIES.intersection(path.split("/")[:-1]):
        return None
    handle = archive.extractfile(member)
    if handle is None:
        return None
    raw = handle.read()
    if b"\x00" in raw:
        return None
    try:
        content = raw.decode("utf-8")
        path.encode("utf-8")
    except UnicodeError:
        return None
    return SourceFile(
        path=path,
        language=_LANGUAGES.get(PurePosixPath(path).suffix.lower()),
        size_bytes=len(raw),
        line_count=content.count("\n") + (1 if content and not content.endswith("\n") else 0),
        content=content,
    )
