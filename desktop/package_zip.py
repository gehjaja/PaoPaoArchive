"""Publish a complete portable Windows application archive."""

from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


def write_zip(folder, destination):
    runtime = folder / "_internal"
    files = [folder / "PaoPaoArchive.exe", folder / "README.txt"]
    files.extend(folder / name for name in ("UPGRADE.txt", "使用教程.html") if (folder / name).is_file())
    private = {"archive.sqlite3", "settings.json", "intake.json", "dsh-connector.json", "appearance.json"}
    for member in sorted(runtime.rglob("*")):
        if member.is_file():
            if member.name.casefold() in private or not member.resolve().is_relative_to(runtime.resolve()):
                raise ValueError(f"Unexpected private file or link in runtime: {member.name}")
            files.append(member)
    if not (runtime / "frontend" / "dist" / "index.html").is_file():
        raise FileNotFoundError("The bundled archive UI is missing.")
    with NamedTemporaryFile(dir=destination.parent, suffix=".zip", delete=False) as temporary:
        path = Path(temporary.name)
    try:
        with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=6) as release:
            for member in files:
                release.write(member, member.relative_to(folder.parent))
        with ZipFile(path) as release:
            bad = release.testzip()
            if bad is not None:
                raise ValueError(f"ZIP CRC check failed: {bad}")
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    write_zip(Path(sys.argv[1]), Path(sys.argv[2]))

