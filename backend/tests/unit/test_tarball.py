import gzip
import tarfile
from pathlib import Path

import pytest

from devpilot.github.tarball import (
    ArchiveError,
    ArchiveLimitError,
    ArchiveLimits,
    UnsafeArchiveError,
    read_tarball,
)
from tests.archives import ROOT, member, tarball

LIMITS = ArchiveLimits(max_files=10, max_file_bytes=1000, max_uncompressed_bytes=100_000)


def test_reads_text_files_and_strips_the_wrapper_directory() -> None:
    data = tarball(
        member("", type_=tarfile.DIRTYPE),
        member("src", type_=tarfile.DIRTYPE),
        member("src/app.py", b"import os\nprint(os)\n"),
        member("README", "héllo".encode()),
        member("empty.txt"),
    )

    contents = read_tarball(data, LIMITS)

    files = {f.path: f for f in contents.files}
    assert set(files) == {"src/app.py", "README", "empty.txt"}
    assert files["src/app.py"].language == "python"
    assert files["src/app.py"].line_count == 2
    assert files["README"].language is None
    assert files["README"].line_count == 1
    assert files["README"].size_bytes == 6
    assert files["empty.txt"].line_count == 0
    assert contents.skipped_count == 0


@pytest.mark.parametrize(
    "name",
    [
        f"{ROOT}/../evil.txt",
        f"{ROOT}/src/../../evil.txt",
        "../evil.txt",
        "/etc/passwd",
        "\\windows\\system32",
        f"{ROOT}/..\\evil.txt",
    ],
)
def test_rejects_path_traversal_and_absolute_paths(name: str) -> None:
    data = tarball(member(name, b"x", root=None))

    with pytest.raises(UnsafeArchiveError):
        read_tarball(data, LIMITS)


@pytest.mark.parametrize(
    ("type_", "link"),
    [
        (tarfile.SYMTYPE, "/etc/passwd"),
        (tarfile.SYMTYPE, "../../secret"),
        (tarfile.LNKTYPE, f"{ROOT}/ok.txt"),
        (tarfile.CHRTYPE, ""),
        (tarfile.BLKTYPE, ""),
        (tarfile.FIFOTYPE, ""),
    ],
)
def test_skips_links_and_special_files(type_: bytes, link: str) -> None:
    data = tarball(member("ok.txt", b"ok"), member("special", type_=type_, link=link))

    contents = read_tarball(data, LIMITS)

    assert [f.path for f in contents.files] == ["ok.txt"]
    assert contents.skipped_count == 1


@pytest.mark.parametrize(
    "content",
    [b"\x89PNG\r\n\x1a\n\x00\x00", b"text with a \x00 byte", b"\xff\xfe\xfa not utf-8"],
)
def test_skips_binary_files(content: bytes) -> None:
    contents = read_tarball(tarball(member("blob", content)), LIMITS)

    assert contents.files == []
    assert contents.skipped_count == 1


def test_skips_oversized_files() -> None:
    data = tarball(member("big.txt", b"a" * 1001), member("fits.txt", b"a" * 1000))

    contents = read_tarball(data, LIMITS)

    assert [f.path for f in contents.files] == ["fits.txt"]
    assert contents.skipped_count == 1


def test_skips_vendored_directories_but_not_files_with_those_names() -> None:
    data = tarball(
        member("node_modules/pkg/index.js", b"x"),
        member("a/vendor/lib.go", b"x"),
        member("docs/vendor", b"x"),
    )

    contents = read_tarball(data, LIMITS)

    assert [f.path for f in contents.files] == ["docs/vendor"]
    assert contents.skipped_count == 2


def test_enforces_the_file_count_limit() -> None:
    members = [member(f"{i}.txt", b"x") for i in range(11)]

    assert len(read_tarball(tarball(*members[:10]), LIMITS).files) == 10
    with pytest.raises(ArchiveLimitError, match="more than 10 files"):
        read_tarball(tarball(*members), LIMITS)


def test_enforces_the_uncompressed_size_limit_even_for_skipped_files() -> None:
    # compresses to almost nothing
    data = tarball(member("bomb.bin", b"\x00" * 200_000))
    assert len(data) < 2000

    with pytest.raises(ArchiveLimitError, match="uncompressed"):
        read_tarball(data, LIMITS)


@pytest.mark.parametrize(
    "data",
    [b"not an archive", gzip.compress(b"not a tar" * 200), tarball(member("a", b"abc"))[:30]],
)
def test_rejects_corrupt_archives(data: bytes) -> None:
    with pytest.raises(ArchiveError):
        read_tarball(data, LIMITS)


def test_keeps_the_first_of_duplicate_paths() -> None:
    data = tarball(member("a.txt", b"first"), member("./a.txt", b"second"))

    contents = read_tarball(data, LIMITS)

    assert [f.content for f in contents.files] == ["first"]
    assert contents.skipped_count == 1


def test_writes_nothing_to_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    read_tarball(tarball(member("src/app.py", b"x")), LIMITS)

    assert list(tmp_path.iterdir()) == []
