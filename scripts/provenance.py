"""Bind staged build inputs and tested artifacts to their recorded identities."""

import json
import os
from pathlib import Path
import stat

from acquire import SourceError, digest, load_manifest

PROJECT = Path(__file__).resolve().parents[1]


def inventory(root):
    result = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        mode = stat.S_IMODE(path.lstat().st_mode)
        if path.is_symlink():
            if root.resolve() not in path.resolve().parents:
                raise SourceError(f"inventory symlink escapes tree: {path}")
            result[relative] = {"link": os.readlink(path), "mode": mode}
        elif path.is_file():
            result[relative] = {"sha256": digest(path), "mode": mode}
        elif not path.is_dir():
            raise SourceError(f"unexpected inventory entry: {path}")
    return result


def save_inventory(root, output):
    output.write_text(json.dumps(inventory(root), sort_keys=True, indent=2) + "\n")


def verify_inventory(root, manifest, allow_additions=False):
    expected = json.loads(manifest.read_text())
    current = inventory(root)
    if not allow_additions and current.keys() != expected.keys():
        raise SourceError(f"inventory paths differ: {root}")
    for name, value in expected.items():
        if current.get(name) != value:
            raise SourceError(f"inventory content differs: {root / name}")


def input_identity(work):
    return {"build_inputs_sha256": digest(work / "build-inputs.json"),
            "upstream_sources_sha256": digest(PROJECT / "upstream-sources.json")}


def verify_input_identity(work, record):
    for name, expected in input_identity(work).items():
        if record.get(name) != expected:
            raise SourceError(f"build lock identity mismatch: {name}")


def verify_engine(work, allow_stage_additions=False):
    inputs = json.loads((work / "inputs.json").read_text())
    verify_input_identity(work, inputs)
    lock = json.loads((work / "build-inputs.json").read_text())
    sources = load_manifest(PROJECT / "upstream-sources.json")
    source_inputs = [{"name": f"{item['name']}-{item['revision']}.tar.gz",
                      "url": f"https://codeload.github.com/rakshasa/{item['name']}/tar.gz/{item['revision']}",
                      "sha256": item["archive_sha256"]} for item in sources]
    arch = inputs.get("arch", "x86_64")
    sdk = lock["sdk"] if arch == "x86_64" else lock.get("cross_sdks", {}).get(arch)
    if not sdk:
        raise SourceError("unknown SDK architecture")
    test_sources = lock["test_sources"] if arch == "x86_64" else []
    required = {item["name"]: item for item in [sdk, *test_sources, *source_inputs]}
    recorded = {item["name"]: item for item in inputs["inputs"]}
    if len(recorded) != len(inputs["inputs"]) or required.keys() != recorded.keys():
        raise SourceError("engine input set differs from current locks")
    for name, item in recorded.items():
        if item != required[name]:
            raise SourceError(f"engine input pin mismatch: {name}")
        archive = work / "archives" / name
        if archive.is_symlink() or not archive.is_file() or digest(archive) != item["sha256"]:
            raise SourceError(f"engine input archive mismatch: {name}")
    records = {"environment_sha256": "environment.json", "engine_audit_sha256": "audit.json",
               "toolchain_sha256": "toolchain.json",
               "wrappers_inventory_sha256": "wrappers-inventory.json",
               "sdk_inventory_sha256": "sdk-inventory.json", "stage_inventory_sha256": "stage-inventory.json"}
    for field, name in records.items():
        if inputs.get(field) != digest(work / name):
            raise SourceError(f"engine record mismatch: {name}")
    verify_inventory(work / "sdk", work / "sdk-inventory.json")
    toolchain = json.loads((work / "toolchain.json").read_text())
    compiler_root = Path(toolchain["root"])
    reference = work / "sdk/dyne/gcc-musl"
    if inventory(compiler_root) != inventory(reference):
        raise SourceError("selected compiler/sysroot differs from locked SDK")
    verify_inventory(work / "wrappers", work / "wrappers-inventory.json")
    verify_inventory(work / "stage", work / "stage-inventory.json", allow_stage_additions)
    audit = json.loads((work / "audit.json").read_text())
    if audit["machine"] != sdk.get("target", "x86_64-linux-musl"):
        raise SourceError("engine audit target mismatch")
    for name, record in audit["archives"].items():
        path = Path(name)
        if not any(root.resolve() in path.resolve().parents for root in (work / "stage", work / "sdk", compiler_root)):
            raise SourceError(f"engine audit archive outside target trees: {path}")
        if path.is_symlink() or digest(path) != record["sha256"]:
            raise SourceError(f"audited engine dependency mismatch: {path}")
    engine = work / "stage/lib/libtorrent.a"
    if str(engine) not in audit["archives"]:
        raise SourceError("engine audit does not name staged libtorrent.a")
    return audit["archives"][str(engine)]["sha256"]


def verify_terminal(work):
    engine_hash = verify_engine(work, allow_stage_additions=True)
    artifacts = work / "terminal/artifacts"
    record = json.loads((artifacts / "build.json").read_text())
    verify_input_identity(work, record)
    arch = json.loads((work / "inputs.json").read_text()).get("arch", "x86_64")
    expected = {"engine_archive_sha256": engine_hash,
                "binary_sha256": digest(artifacts / f"planb-torrent-linux-{arch}"),
                "link_map_sha256": digest(artifacts / "planb-torrent.map"),
                "engine_inputs_sha256": digest(work / "inputs.json"),
                "engine_audit_sha256": digest(work / "audit.json"),
                "stage_inventory_sha256": digest(work / "terminal/stage-inventory.json")}
    for field, value in expected.items():
        if record.get(field) != value:
            raise SourceError(f"terminal build identity mismatch: {field}")
    verify_inventory(work / "stage", work / "terminal/stage-inventory.json")
    return record
