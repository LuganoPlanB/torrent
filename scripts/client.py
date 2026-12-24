"""Build and validate the deterministic, standard-library-only CLI zipapp."""

import argparse
import hashlib
import io
from pathlib import Path
import tarfile
import zipfile

NAME = "planb-torrent-cli.pyz"
PROJECT = Path(__file__).resolve().parents[1]


def build(output, project=PROJECT):
    output = Path(output)
    with output.open("wb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, source in (("__main__.py", "cli.py"), ("session.py", "session.py")):
                item = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                item.external_attr = 0o100644 << 16
                item.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(item, (project / "scripts" / source).read_bytes())
    output.chmod(0o755)
    checksum = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name + ".sha256").write_text(checksum + "  " + output.name + "\n")
    return checksum


def verify(path):
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.namelist() != ["__main__.py", "session.py"]:
                raise ValueError("unexpected CLI archive members")
            for name in archive.namelist():
                compile(archive.read(name), name, "exec")
    except zipfile.BadZipFile as error:
        raise ValueError("invalid CLI zipapp") from error


def verify_source(path, source_bytes):
    with zipfile.ZipFile(path) as cli, tarfile.open(fileobj=io.BytesIO(source_bytes)) as source:
        for member, name in (("__main__.py", "scripts/cli.py"), ("session.py", "scripts/session.py")):
            try:
                entry = source.getmember(name)
            except KeyError as error:
                raise ValueError("CLI source missing from tested project archive") from error
            if not entry.isfile() or source.extractfile(entry).read() != cli.read(member):
                raise ValueError("CLI differs from tested project source")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.output)
    verify(args.output)
    print("PASS deterministic CLI zipapp built and Python sources compiled")
