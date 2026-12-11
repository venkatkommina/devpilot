import io
import tarfile

ROOT = "owner-name-abc1234"


def member(
    path: str,
    content: bytes = b"",
    *,
    type_: bytes = tarfile.REGTYPE,
    link: str = "",
    root: str | None = ROOT,
) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(f"{root}/{path}" if root else path)
    info.type = type_
    info.linkname = link
    info.size = len(content)
    return info, content


def tarball(*members: tuple[tarfile.TarInfo, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for info, content in members:
            archive.addfile(info, io.BytesIO(content) if info.isreg() else None)
    return buffer.getvalue()
