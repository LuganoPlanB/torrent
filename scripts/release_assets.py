#!/usr/bin/env python3
"""Package verified bytes and reconcile a manifest-bound draft before publication."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

import cross
from artifacts import BINARY, CLI, graphics_notices, verify_export
from client import verify_source as verify_cli_source
from build import PROJECT, SourceError, digest, verified_archive
from release_version import TAG, SHA, history, trusted
from gui import source_inputs


class ReleaseError(ValueError):
    pass


def canonical(value):
    return (json.dumps(value, sort_keys=True, indent=2) + "\n").encode()


def binding(project):
    names = ["dependencies.lock.json", "sources.lock.json", "release-sources.lock.json"]
    if (project / "desktop").is_dir():
        names.extend(["desktop/dependencies.lock.json", "desktop/graphics.lock.json"])
    return {name: digest(project / name) for name in names}


def review_current(project):
    review = json.loads((project / "redistribution-review.json").read_text())
    return bool(review.get("approved") is True and review.get("review") and review.get("binding") == binding(project))


def publication_authorized(project):
    if review_current(project):
        return True
    config = json.loads((project / "release-config.json").read_text())
    review = json.loads((project / "redistribution-review.json").read_text())
    owner = review.get("owner_authorization")
    return (isinstance(owner, dict) and isinstance(owner.get("authorized_by"), str)
            and bool(owner["authorized_by"].strip())
            and owner.get("repository") == config["repository"]
            and owner.get("branch") == config["default_branch"]
            and owner.get("binding") == binding(project))


def publication_guard(project, plan, event, env, *, packaging=False):
    config = json.loads((project / "release-config.json").read_text())
    if config.get("publication_enabled") is not True or not trusted(config, event, env):
        raise ReleaseError("publication disabled or destination/event untrusted")
    if not packaging and not publication_authorized(project):
        raise ReleaseError("redistribution review incomplete and owner authorization absent or bound to different inputs")
    if (plan.get("eligible") is not True or not TAG.fullmatch(plan.get("version", ""))
            or plan.get("repository") != config["repository"] or plan.get("commit") != env["GITHUB_SHA"]
            or plan.get("default_branch") != config["default_branch"]):
        raise ReleaseError("release plan does not match the authorized candidate")
    tags = history(project, plan["commit"])
    if tags.get(plan["version"], plan["commit"]) != plan["commit"]:
        raise ReleaseError("selected version tag conflicts with candidate")
    tags.pop(plan["version"], None)
    if tags != plan["tags"]:
        raise ReleaseError("comparison history changed")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHubAPI:
    """Fixed GitHub origins. Authenticated API calls never forward credentials on redirects."""
    def __init__(self, repository, token):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or not token:
            raise ReleaseError("invalid repository or missing publication token")
        self.root = "https://api.github.com/repos/" + repository
        self.upload_root = "https://uploads.github.com/repos/" + repository
        self.token = token
        self.open = build_opener(NoRedirect()).open

    def call(self, method, path, value=None, payload=None):
        url = self.root + path
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "planb-torrent-release"}
        data = canonical(value) if value is not None else None
        if data is not None:
            headers["Content-Type"] = "application/json"
        if payload is not None:
            url = self.upload_root + path
            data = payload.read_bytes()
            headers["Content-Type"] = "application/octet-stream"
        request = Request(url, method=method, headers=headers, data=data)
        try:
            with self.open(request, timeout=120) as response:
                result = response.read(16 * 1024 * 1024 + 1)
                if len(result) > 16 * 1024 * 1024:
                    raise ReleaseError("oversized GitHub API response")
                return json.loads(result) if result else None
        except HTTPError as error:
            if error.code == 404 and method == "GET":
                return None
            raise ReleaseError(f"GitHub {method} {path}: HTTP {error.code}; reconcile on rerun") from error

    def pages(self, path):
        values = []
        for page in range(1, 101):
            items = self.call("GET", path + f"?per_page=100&page={page}")
            if not isinstance(items, list):
                raise ReleaseError("incomplete paginated GitHub result")
            values.extend(items)
            if len(items) < 100:
                return values
        raise ReleaseError("pagination bound exceeded")

    def find(self, tag):
        matches = [item for item in self.pages("/releases") if item["tag_name"] == tag]
        if len(matches) > 1:
            raise ReleaseError("multiple releases claim version")
        return matches[0] if matches else None

    def tag(self, tag):
        ref = self.call("GET", "/git/ref/tags/" + quote(tag, safe=""))
        if ref is None:
            return None
        obj = ref["object"]
        for _ in range(5):
            if obj["type"] == "commit":
                return obj["sha"]
            if obj["type"] != "tag":
                break
            obj = self.call("GET", "/git/tags/" + obj["sha"])["object"]
        raise ReleaseError("unsupported tag target")

    def create_tag(self, tag, commit):
        self.call("POST", "/git/refs", dict(ref="refs/tags/" + tag, sha=commit))

    def create(self, tag, commit, body):
        return self.call("POST", "/releases", dict(tag_name=tag, target_commitish=commit,
            name=tag, body=body, draft=True, prerelease=False))

    def assets(self, release):
        return self.pages(f"/releases/{release['id']}/assets")

    def upload(self, release, name, path):
        self.call("POST", f"/releases/{release['id']}/assets?name=" + quote(name, safe=""), payload=path)

    def remove_starter(self, asset):
        self.call("DELETE", f"/releases/assets/{asset['id']}")

    def download(self, asset, destination):
        self.download_path(f"/releases/assets/{asset['id']}", destination)

    def download_artifact(self, artifact_id, destination):
        self.download_path(f"/actions/artifacts/{artifact_id}/zip", destination)

    def download_path(self, path, destination):
        artifact = path.startswith("/actions/artifacts/")
        # Actions negotiates JSON before redirecting to the signed ZIP.
        accept = "application/vnd.github+json" if artifact else "application/octet-stream"
        request = Request(self.root + path, headers={
            "Authorization": "Bearer " + self.token, "Accept": accept,
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "planb-torrent-release"})
        try:
            response = self.open(request, timeout=120)
        except HTTPError as error:
            location = error.headers.get("Location", "")
            # Signed GitHub asset URL: fresh request without Authorization; no further redirects.
            from urllib.parse import urlparse
            parsed = urlparse(location)
            host = parsed.hostname or ""
            allowed = host.endswith(".githubusercontent.com") or (artifact and host.endswith(".blob.core.windows.net"))
            if (error.code not in (301, 302, 303, 307, 308) or parsed.scheme != "https"
                    or parsed.username is not None or parsed.port not in (None, 443) or not allowed):
                raise ReleaseError("unsafe or unsuccessful asset download") from error
            response = self.open(Request(location, headers={"User-Agent": "planb-torrent-release"}), timeout=120)
        with response, destination.open("wb") as output:
            remaining = 512 * 1024 * 1024
            while chunk := response.read(min(1024 * 1024, remaining + 1)):
                if len(chunk) > remaining:
                    raise ReleaseError("release asset exceeds download limit")
                output.write(chunk)
                remaining -= len(chunk)

    def publish(self, release):
        return self.call("PATCH", f"/releases/{release['id']}", dict(draft=False, prerelease=False, make_latest="true"))


def artifact_identity(api, artifact_id, expected_digest, plan, env, expected_name=None):
    if not str(artifact_id).isdigit() or not isinstance(expected_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
        raise ReleaseError("missing exact CI artifact identity")
    item = api.call("GET", "/actions/artifacts/" + str(artifact_id))
    run = item.get("workflow_run", {}) if item else {}
    if (not item or item.get("id") != int(artifact_id) or item.get("expired") or item.get("digest") != "sha256:" + expected_digest
            or run.get("head_sha") != plan["commit"] or str(run.get("id")) != env.get("GITHUB_RUN_ID")
            or (expected_name is not None and item.get("name") != expected_name)):
        raise ReleaseError("CI artifact does not belong to tested commit/run/digest")
    return dict(id=int(artifact_id), digest=item["digest"], name=item["name"], run_id=run["id"], head_sha=run["head_sha"])


def verify_downloaded_artifact(api, artifact_id, expected_digest, downloaded, *, release_package=False):
    """Check the actual ZIP digest, then bind every downloaded file to that ZIP."""
    with tempfile.TemporaryDirectory(prefix="artifact-verify-", dir=downloaded.parent) as temp:
        archive = Path(temp) / "artifact.zip"
        api.download_artifact(artifact_id, archive)
        if digest(archive) != expected_digest:
            raise ReleaseError("downloaded CI artifact archive digest differs")
        names = set()
        # A release can contain four 128 MiB binaries plus the source tar.
        limit = (768 if release_package else 512) * 1024 * 1024
        expanded = 0
        with zipfile.ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                path = Path(entry.filename)
                if path.is_absolute() or ".." in path.parts or "\\" in entry.filename or (entry.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ReleaseError("unsafe CI artifact archive entry")
                if entry.is_dir():
                    continue
                if entry.filename in names:
                    raise ReleaseError("duplicate CI artifact archive entry")
                names.add(entry.filename)
                expanded += entry.file_size
                if len(names) > 10000 or expanded > limit:
                    raise ReleaseError("CI artifact archive exceeds validation bound")
                target = downloaded / entry.filename
                with bundle.open(entry) as stream:
                    checksum = hashlib.file_digest(stream, "sha256").hexdigest()
                if (target.is_symlink() or any(parent.is_symlink() for parent in target.parents if parent != downloaded.parent)
                        or not target.is_file() or target.stat().st_size != entry.file_size or digest(target) != checksum):
                    raise ReleaseError("downloaded CI artifact files differ: " + entry.filename)
        if {p.relative_to(downloaded).as_posix() for p in downloaded.rglob("*") if p.is_file() or p.is_symlink()} != names:
            raise ReleaseError("downloaded CI artifact file set differs")


def add_bytes(bundle, name, data, mode=0o644):
    entry = tarfile.TarInfo(name)
    entry.size = len(data)
    entry.mode = mode
    entry.mtime = 0
    bundle.addfile(entry, io.BytesIO(data))


def notice_files(archive):
    found = {}
    with tarfile.open(archive, "r|*") as bundle:
        for member in bundle:
            parts = Path(member.name).parts
            name = parts[-1] if parts else ""
            wanted = name.upper().startswith(("COPYING", "LICENSE", "LICENCE", "COPYRIGHT"))
            wanted |= len(parts) <= 2 and name.upper().startswith("README")
            wanted |= member.name.endswith(("/net/udns/udns.h", "/nlohmann/json.h", "/tinyxml2/tinyxml2.h", "/zlib.h"))
            if wanted and member.isfile() and member.size <= 2 * 1024 * 1024:
                found[member.name] = bundle.extractfile(member).read()
    return found


def verify_warm_evidence(exported):
    summary = json.loads((exported / "summary.json").read_text())
    checks = summary.get("checks")
    if (summary.get("phase") != "warm" or not isinstance(checks, list) or not checks
            or checks != json.loads((exported / "checks.json").read_text())):
        raise ReleaseError("warm build/check evidence incomplete or checks.json contradicts summary")
    if summary.get("binary_sha256") != digest(exported / BINARY):
        raise ReleaseError("summary binary SHA differs from tested export")
    statistics = json.loads((exported / "statistics.json").read_text())
    hits = statistics.get("direct_cache_hit", 0) + statistics.get("preprocessed_cache_hit", 0)
    if (not isinstance(hits, int) or hits <= 0 or summary.get("compiler_hits") != hits
            or summary.get("compiler_misses") != statistics.get("cache_miss")
            or summary.get("restoration_proof") != dict(hits=2, misses=0)):
        raise ReleaseError("warm compiler/cache evidence contradicts statistics or restoration proof")
    required = {"build.log", "engine.log", "terminal.log", "offline.log", "restored-terminal.log",
                "c-cache-proof.log", "cc-cache-proof.log", "changed-input/compile.log", "changed-input/restore.log",
                "cli-build.log", "session.log", "cli.log"}
    records = {}
    text = {}
    for record in checks:
        if not isinstance(record, dict) or type(record.get("exit")) is not int or record["exit"] != 0:
            raise ReleaseError("warm command did not succeed")
        original = Path(record.get("log", ""))
        name = "/".join(original.parts[-2:]) if original.parent.name == "changed-input" else original.name
        if name not in required or name in records:
            raise ReleaseError("unknown or duplicate warm command log: " + name)
        command = record.get("command")
        if not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command):
            raise ReleaseError("warm command identity missing: " + name)
        path = exported / "logs" / name
        if not path.is_file() or record.get("sha256") != digest(path):
            raise ReleaseError("exported log differs from warm command record: " + name)
        records[name] = record
        text[name] = path.read_text()
    if set(records) != required:
        raise ReleaseError("required warm commands missing: " + ", ".join(sorted(required - set(records))))
    scripts = {"build.log": "scripts/build.py", "engine.log": "scripts/check-engine.py",
               "terminal.log": "scripts/check-terminal.py", "restored-terminal.log": "scripts/check-terminal.py"}
    work_dirs = set()
    for name, script in scripts.items():
        command = records[name]["command"]
        if command[:2] != ["python3", script] or "--work-dir" not in command:
            raise ReleaseError("warm command identity differs: " + name)
        index = command.index("--work-dir")
        if index + 1 == len(command):
            raise ReleaseError("warm command work directory missing: " + name)
        work_dirs.add(command[index + 1])
    if len(work_dirs) != 1 or "--terminal" not in records["build.log"]["command"] or not text["build.log"].strip():
        raise ReleaseError("warm build command does not bind the tested terminal tree")
    if records["offline.log"]["command"] != ["./check"]:
        raise ReleaseError("offline test command identity differs")
    work = next(iter(work_dirs))
    if records["cli-build.log"]["command"] != ["python3", "scripts/client.py", "--output", work + "/" + CLI]:
        raise ReleaseError("CLI build command identity differs")
    for name in ("session", "cli"):
        expected = ["python3", "scripts/check-session.py", "--binary", work + "/terminal/artifacts/" + BINARY,
                    "--work-dir", work + "/" + name + "-check"]
        if name == "cli":
            expected += ["--cli", work + "/" + CLI]
        log = name + ".log"
        if records[log]["command"] != expected:
            raise ReleaseError("session/CLI command identity differs")
        marker = "test_scripted_transfer_across_separate_invocations" if name == "cli" else "test_loopback_transfer_content_and_resume"
        if (not re.search(r"(?m)^" + marker + r" .* \.\.\. ok$", text[log])
                or not text[log].strip().endswith("\nOK") or "skipped" in text[log]):
            raise ReleaseError("session/CLI log does not establish a successful real transfer")
    for name, driver, source in (("c-cache-proof.log", "CC", "cache-proof.c"),
                                 ("cc-cache-proof.log", "CXX", "cache-proof.cc")):
        command = records[name]["command"]
        if command[0] != work + "/wrappers/" + driver or "-c" not in command or source not in command:
            raise ReleaseError("cache restoration command identity differs")
    if any(records[name]["command"][0] != "make" for name in ("changed-input/compile.log", "changed-input/restore.log")):
        raise ReleaseError("changed-input command identity differs")
    if "PASS upstream engine suite: 9 executed, 0 failed, 0 skipped" not in text["engine.log"].splitlines():
        raise ReleaseError("engine log does not establish nine executed successful tests")
    for name in ("terminal.log", "restored-terminal.log"):
        markers = {"PASS upstream client suite: 3 executed, 0 failed, 0 skipped",
                   "PASS minimal-root PTY: empty root, default config, local torrent state, Ctrl-Q clean quit",
                   "PASS minimal-root PTY: OpenSSL 3 config root, default config, local torrent state, Ctrl-Q clean quit"}
        if not markers <= set(text[name].splitlines()):
            raise ReleaseError("terminal log does not establish client suite and both runtime cases: " + name)
    runs = re.findall(r"(?m)^Ran ([1-9][0-9]*) tests? in .+$", text["offline.log"])
    lines = text["offline.log"].strip().splitlines()
    result = re.fullmatch(r"OK(?: \(skipped=([0-9]+)\))?", lines[-1]) if lines else None
    if len(runs) != 1 or result is None or int(runs[0]) <= int(result.group(1) or 0):
        raise ReleaseError("offline log does not establish a nonempty successful test selection")
    return summary


def verify_project_source(project, exported, plan):
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=project, text=True).strip()
        dirty = subprocess.check_output(["git", "status", "--porcelain"], cwd=project, text=True).strip()
        if commit != plan["commit"] or dirty:
            raise ReleaseError("clean candidate checkout required for source verification")
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "archive", "--format=tar", plan["commit"]], cwd=project, stdout=archive, check=True)
            archive.seek(0)
            expected = hashlib.file_digest(archive, "sha256").hexdigest()
        if digest(exported / "project-source.tar") != expected:
            raise ReleaseError("project source archive differs from candidate Git commit")
    except subprocess.CalledProcessError as error:
        raise ReleaseError("candidate Git source could not be verified") from error


def cross_identities(api, directory, plan, env):
    """Match each matrix artifact to this run, including partial job retries."""
    run_id = env["GITHUB_RUN_ID"]
    listing = api.call("GET", f"/actions/runs/{run_id}/artifacts?per_page=100")
    if not listing or listing["total_count"] != len(listing["artifacts"]):
        raise ReleaseError("incomplete cross artifact listing")
    identities = {}
    for arch in cross.TARGETS:
        name = "cross-" + arch
        matches = [item for item in listing["artifacts"] if item["name"] == name]
        if len(matches) != 1:
            raise ReleaseError("missing or duplicate artifact: " + name)
        item = matches[0]
        checksum = (item.get("digest") or "").removeprefix("sha256:")
        identities[arch] = artifact_identity(api, item["id"], checksum, plan, env, name)
        verify_downloaded_artifact(api, item["id"], checksum, directory / name)
    return identities


def stage_cross(project, directory, stage, plan):
    pins = json.loads((project / "dependencies.lock.json").read_text())["cross_sdks"]
    if set(pins) != set(cross.TARGETS) or {p.name for p in directory.iterdir()} != {
            "cross-" + arch for arch in cross.TARGETS}:
        raise ReleaseError("incomplete or unexpected cross-target set")
    receipts = {}
    for arch, (driver, _, _) in cross.TARGETS.items():
        folder = directory / ("cross-" + arch)
        name = cross.binary_name(arch)
        if (folder.is_symlink() or {p.name for p in folder.iterdir()} != {name, "receipt.json"}
                or any(p.is_symlink() or not p.is_file() for p in folder.iterdir())):
            raise ReleaseError("invalid cross artifact: " + arch)
        receipt = json.loads((folder / "receipt.json").read_text())
        target = stage / name
        shutil.copyfile(folder / name, target)
        expected = dict(arch=arch, commit=plan["commit"], sdk=pins[arch], binary_sha256=digest(target),
                        smoke=driver, dependencies_lock_sha256=digest(project / "dependencies.lock.json"),
                        sources_lock_sha256=digest(project / "sources.lock.json"))
        if any(receipt.get(k) != v for k, v in expected.items()):
            raise ReleaseError("cross-build evidence mismatch: " + arch)
        cross.inspect(target, arch)
        (stage / (name + ".sha256")).write_text(digest(target) + "  " + name + "\n")
        receipts[arch] = receipt
    return receipts


def package(project, exported, downloads, runtime_downloads, plan, output, identity, rehearsal=False,
            offline=True, cross_dir=None):
    if output.exists():
        raise ReleaseError("package output already exists; preserve it")
    if not TAG.fullmatch(plan.get("version", "")) or not SHA.fullmatch(plan.get("commit", "")):
        raise ReleaseError("invalid version/source commit")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", plan.get("repository", "")):
        raise ReleaseError("invalid package repository binding")
    verify_export(exported)
    for name in ("sources.lock.json", "dependencies.lock.json"):
        if digest(exported / name) != digest(project / name):
            raise ReleaseError("export and current source locks differ")
    summary = verify_warm_evidence(exported)
    if not rehearsal:
        record = json.loads((exported / "project.json").read_text())
        hosted = summary.get("hosted_run") or {}
        if (record != dict(commit=plan["commit"], clean=True, source_archive_sha256=digest(exported / "project-source.tar"))
                or hosted.get("GITHUB_SHA") != plan["commit"] or hosted.get("GITHUB_EVENT_NAME") != "push"
                or hosted.get("GITHUB_REPOSITORY") != plan["repository"]
                or str(identity.get("run_id")) != hosted.get("GITHUB_RUN_ID")):
            raise ReleaseError("artifact source is not the clean tested hosted commit")
        verify_project_source(project, exported, plan)
    with tempfile.TemporaryDirectory(prefix="release-package-", dir=output.parent) as temp:
        stage = Path(temp)
        source = stage / "sources"
        source.mkdir()
        snapshots = stage / "snapshots"
        snapshots.mkdir()
        dependency = json.loads((project / "dependencies.lock.json").read_text())
        upstream = json.loads((project / "sources.lock.json").read_text())
        runtime = json.loads((project / "release-sources.lock.json").read_text())
        inputs = [(item, downloads) for item in dependency["sources"] + dependency["terminal_sources"]]
        inputs += [(dict(name=item["name"] + "-" + item["revision"] + ".tar.gz",
                         url="https://codeload.github.com/rakshasa/" + item["name"] + "/tar.gz/" + item["revision"],
                         sha256=item["archive_sha256"]), downloads) for item in upstream["sources"]]
        inputs += [(item, runtime_downloads) for item in runtime["sources"]]
        sdk_notices = {}
        if (project / "desktop").is_dir():
            inputs += [(item, downloads) for item in source_inputs(project)]
            for name, checksum in graphics_notices(project).items():
                path = exported / "evidence/graphics" / name
                data = path.read_bytes() if path.is_file() else None
                if data is None or hashlib.sha256(data).hexdigest() != checksum:
                    raise ReleaseError(f"missing or changed Dyne SDK notice: {name}")
                sdk_notices["dyne-musl/" + name] = data
        project_archive = stage / "project-source.tar"
        if (exported / "project-source.tar").is_file():
            shutil.copyfile(exported / "project-source.tar", project_archive)
        elif rehearsal:
            with project_archive.open("wb") as target:
                subprocess.run(["git", "archive", "--format=tar", plan["commit"]], cwd=project, stdout=target, check=True)
        else:
            raise ReleaseError("tested project source archive missing")
        try:
            verify_cli_source(exported / CLI, project_archive.read_bytes())
        except ValueError as error:
            raise ReleaseError(str(error)) from error
        musl_notice = (project / "notices/musl-COPYRIGHT").read_bytes()
        if hashlib.sha256(musl_notice).hexdigest() != runtime["musl_notice_sha256"]:
            raise ReleaseError("musl copyright notice differs from lock")
        notices = {"musl-COPYRIGHT": musl_notice, **sdk_notices}
        source_name = "planb-torrent-" + plan["version"] + "-source.tar"
        with tarfile.open(stage / source_name, "w") as bundle:
            add_bytes(bundle, "project-source.tar", project_archive.read_bytes())
            for item, directory in inputs:
                if not offline:
                    directory.mkdir(parents=True, exist_ok=True)
                archive = verified_archive(item, directory, offline, snapshots)
                add_bytes(bundle, "archives/" + item["name"], archive.read_bytes())
                for name, data in notice_files(archive).items():
                    if name.startswith("/") or ".." in Path(name).parts:
                        raise ReleaseError("unsafe notice path")
                    notices[item["name"] + "/" + name] = data
            for name in ("release-sources.lock.json", "redistribution-review.json"):
                add_bytes(bundle, name, (project / name).read_bytes())
            for name, data in sorted(notices.items()):
                add_bytes(bundle, "notices/" + name, data)
            instructions = (project / "docs/static-build.md").read_bytes()
            add_bytes(bundle, "BUILD.md", instructions)
            add_bytes(bundle, "INSTALLER-BINDING.txt", ("Replace PROJECT_REPOSITORY='' in the archived install.sh with "
                + repr(plan["repository"]) + "; the released install.sh contains this exact destination binding.\n").encode())
        if not rehearsal and dependency.get("cross_sdks") and cross_dir is None:
            raise ReleaseError("production package requires all Linux targets")
        receipts = stage_cross(project, cross_dir, stage, plan) if cross_dir else {}
        shutil.copyfile(exported / BINARY, stage / BINARY)
        (stage / (BINARY + ".sha256")).write_text(digest(stage / BINARY) + "  " + BINARY + "\n")
        for name in (CLI, CLI + ".sha256"):
            shutil.copyfile(exported / name, stage / name)
        installer = (project / "install.sh").read_text()
        if installer.count("PROJECT_REPOSITORY=''\n") != 1:
            raise ReleaseError("installer binding template changed")
        (stage / "install.sh").write_text(installer.replace("PROJECT_REPOSITORY=''", "PROJECT_REPOSITORY='" + plan["repository"] + "'", 1))
        (stage / "NOTICES.txt").write_text("Source archives retain all per-file notices. Extract the source bundle for full texts.\n"
            "Runtime source provenance and redistribution review: see release-sources.lock.json and redistribution-review.json in the bundle.\n"
            + "\n".join(sorted(notices)) + "\n\n" + musl_notice.decode("utf-8"))
        (stage / "BUILD.md").write_bytes(instructions)
        provenance = dict(schema=1, version=plan["version"], commit=plan["commit"], repository=plan["repository"],
            rehearsal=rehearsal, ci_artifact=identity, export_manifest_sha256=digest(exported / "manifest.json"),
            binary_sha256=digest(stage / BINARY), build=json.loads((exported / "build.json").read_text()),
            checks=summary, project_source_sha256=digest(project_archive), source_inputs=binding(project),
            source_archives={item["name"]: item["sha256"] for item, _ in inputs},
            notices=sorted(notices), cross_targets=receipts,
            redistribution=json.loads((project / "redistribution-review.json").read_text()))
        (stage / "provenance.json").write_bytes(canonical(provenance))
        names=[BINARY, BINARY + ".sha256", CLI, CLI + ".sha256", source_name, "install.sh", "NOTICES.txt", "BUILD.md", "provenance.json"]
        names += [cross.binary_name(arch) + suffix for arch in receipts for suffix in ("", ".sha256")]
        manifest=dict(schema=1,version=plan["version"],commit=plan["commit"],repository=plan["repository"],
            rehearsal=rehearsal,assets={name:dict(sha256=digest(stage/name),bytes=(stage/name).stat().st_size) for name in names})
        (stage / "release-manifest.json").write_bytes(canonical(manifest))
        output.mkdir()
        for name in names + ["release-manifest.json"]:
            shutil.copyfile(stage / name, output / name)
    return verify_package(output)


def verify_package(root):
    if (root / "release-manifest.json").is_symlink():
        raise ReleaseError("package manifest must be a regular file")
    manifest = json.loads((root / "release-manifest.json").read_text())
    if not TAG.fullmatch(manifest.get("version", "")) or not SHA.fullmatch(manifest.get("commit", "")):
        raise ReleaseError("invalid package version/source commit")
    source_name = "planb-torrent-" + manifest["version"] + "-source.tar"
    required = {BINARY, BINARY + ".sha256", CLI, CLI + ".sha256", source_name, "install.sh", "NOTICES.txt", "BUILD.md", "provenance.json"}
    with_cross = any(cross.binary_name(arch) in manifest["assets"] for arch in cross.TARGETS)
    if with_cross:
        required.update(cross.binary_name(arch) + suffix for arch in cross.TARGETS for suffix in ("", ".sha256"))
    if set(manifest["assets"]) != required:
        raise ReleaseError("required release assets missing or unexpected")
    if {p.name for p in root.iterdir()} != set(manifest["assets"]) | {"release-manifest.json"}:
        raise ReleaseError("package file set differs")
    for name, entry in manifest["assets"].items():
        if Path(name).name != name or name in (".", ".."):
            raise ReleaseError("unsafe package asset name")
        path = root / name
        if path.is_symlink() or not path.is_file() or entry != dict(sha256=digest(path), bytes=path.stat().st_size):
            raise ReleaseError("package asset conflict: " + name)
    if (root / (BINARY + ".sha256")).read_text() != digest(root / BINARY) + "  " + BINARY + "\n":
        raise ReleaseError("noncanonical release sidecar")
    if (root / (CLI + ".sha256")).read_text() != digest(root / CLI) + "  " + CLI + "\n":
        raise ReleaseError("noncanonical CLI sidecar")
    provenance = json.loads((root / "provenance.json").read_text())
    receipts = provenance.get("cross_targets", {})
    if set(receipts) != (set(cross.TARGETS) if with_cross else set()):
        raise ReleaseError("incomplete cross-target provenance")
    for arch, receipt in receipts.items():
        name = cross.binary_name(arch)
        checksum = digest(root / name)
        if (receipt.get("arch") != arch or receipt.get("commit") != manifest["commit"]
                or receipt.get("binary_sha256") != checksum
                or (root / (name + ".sha256")).read_text() != checksum + "  " + name + "\n"):
            raise ReleaseError("cross-target checksum or identity mismatch: " + arch)
        cross.inspect(root / name, arch)
    if any(provenance.get(key) != manifest.get(key) for key in ("commit", "version", "repository", "rehearsal")):
        raise ReleaseError("package provenance identity mismatch")
    with tarfile.open(root / source_name) as bundle:
        names = bundle.getnames()
        if len(set(names)) != len(names):
            raise ReleaseError("duplicate source bundle entries")
        expected = {"archives/" + name: checksum for name, checksum in provenance["source_archives"].items()}
        expected["project-source.tar"] = provenance["project_source_sha256"]
        try:
            verify_cli_source(root / CLI, bundle.extractfile("project-source.tar").read())
        except ValueError as error:
            raise ReleaseError(str(error)) from error
        if not (set(expected) | {"BUILD.md", "INSTALLER-BINDING.txt", "release-sources.lock.json", "redistribution-review.json"}
                | {"notices/" + name for name in provenance["notices"]}) <= set(names):
            raise ReleaseError("source, instructions or notices missing from bundle")
        for name, checksum in expected.items():
            stream = bundle.extractfile(name)
            if stream is None or hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                raise ReleaseError("source bundle input mismatch: " + name)
    return manifest


# Internal artifact keys and Linux uname -m names.
RELEASE_MACHINES = {
    "x86_64": "x86_64",
    "arm_64": "aarch64",
    "arm_hf": "armv7l",
    "riscv_64": "riscv64",
}


def publish(api, root, plan, allow_rehearsal=False):
    if plan.get("eligible") is not True or not TAG.fullmatch(plan.get("version", "")):
        raise ReleaseError("ineligible version plan cannot publish")
    manifest = verify_package(root)
    if manifest.get("rehearsal") and not allow_rehearsal:
        raise ReleaseError("rehearsal package cannot publish")
    if any(manifest.get(key) != plan.get(key) for key in ("version", "commit", "repository")):
        raise ReleaseError("package/version plan mismatch")
    version, commit = manifest["version"], manifest["commit"]
    target = api.tag(version)
    if target is not None and target != commit:
        raise ReleaseError("existing version tag conflicts")
    marker = "planb-release-manifest-sha256:" + digest(root / "release-manifest.json")
    sources = {
        f"rtorrent-{machine}": cross.binary_name(arch)
        for arch, machine in RELEASE_MACHINES.items()
        if cross.binary_name(arch) in manifest["assets"]
    }
    if len(sources) != len(RELEASE_MACHINES) and not allow_rehearsal:
        raise ReleaseError("publication requires all four terminal binaries")
    expected = {name: manifest["assets"][source] for name, source in sources.items()}
    release = api.find(version)
    if release is None:
        release = api.create(version, commit, marker)
    if release.get("body") != marker or release.get("prerelease") or release.get("target_commitish") != commit:
        raise ReleaseError("existing release conflicts with manifest/source commit")
    if not release["draft"] and target is None:
        raise ReleaseError("published release has no version tag")
    assets = api.assets(release)
    names = [asset["name"] for asset in assets]
    if len(set(names)) != len(names) or not set(names) <= set(expected):
        raise ReleaseError("unexpected or duplicate release asset")
    with tempfile.TemporaryDirectory(prefix="release-verify-", dir=root.parent) as temporary:
        verified = set()
        for asset in assets:
            name = asset["name"]
            if asset.get("state") == "starter" and asset.get("size") == 0 and release["draft"]:
                api.remove_starter(asset)
                continue
            path = Path(temporary) / name
            api.download(asset, path)
            if asset.get("state") != "uploaded" or expected[name] != dict(sha256=digest(path), bytes=path.stat().st_size):
                raise ReleaseError("existing asset content conflicts: " + name)
            verified.add(name)
        missing = set(expected) - verified
        if missing and not release["draft"]:
            raise ReleaseError("published release is incomplete; immutable repair refused")
        for name in sorted(missing):
            api.upload(release, name, root / sources[name])
        assets = api.assets(release)
        if sorted(asset["name"] for asset in assets) != sorted(expected):
            raise ReleaseError("uploaded asset set incomplete")
        for asset in assets:
            path = Path(temporary) / asset["name"]
            api.download(asset, path)
            if asset.get("state") != "uploaded" or expected[asset["name"]] != dict(sha256=digest(path), bytes=path.stat().st_size):
                raise ReleaseError("uploaded asset verification failed: " + asset["name"])
    if api.tag(version) is None:
        api.create_tag(version, commit)
    if api.tag(version) != commit:
        raise ReleaseError("version tag changed before publication")
    if not release["draft"]:
        return dict(status="already-published", version=version)
    result = api.publish(release)
    if result.get("draft") or result.get("prerelease"):
        raise ReleaseError("publication did not complete; reconcile on rerun")
    return dict(status="published", version=version, url=result.get("html_url"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    pack = sub.add_parser("package")
    for name in ("export-dir", "download-dir", "runtime-dir", "plan", "output"):
        pack.add_argument("--" + name, type=Path, required=True)
    pack.add_argument("--cross-dir", type=Path)
    pack.add_argument("--rehearsal", action="store_true")
    pack.add_argument("--offline", action="store_true")
    pack.add_argument("--artifact-id")
    pack.add_argument("--artifact-digest")
    pack.add_argument("--plan-artifact-id")
    pack.add_argument("--plan-artifact-digest")
    publication = sub.add_parser("publish")
    publication.add_argument("--package", type=Path, required=True)
    publication.add_argument("--plan", type=Path, required=True)
    publication.add_argument("--artifact-id", required=True)
    publication.add_argument("--artifact-digest", required=True)
    publication.add_argument("--plan-artifact-id")
    publication.add_argument("--plan-artifact-digest")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    try:
        if args.command == "package" and args.rehearsal:
            identity = dict(kind="local-rehearsal", run_id=None, artifact_id=None)
        else:
            event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
            publication_guard(PROJECT, plan, event, os.environ, packaging=args.command == "package")
            api = GitHubAPI(plan["repository"], os.environ.get("GH_TOKEN", ""))
            artifact_identity(api, args.plan_artifact_id, args.plan_artifact_digest, plan, os.environ)
            verify_downloaded_artifact(api, args.plan_artifact_id, args.plan_artifact_digest, args.plan.parent)
            if args.command == "package":
                summary = json.loads((args.export_dir / "summary.json").read_text())
                attempt = summary["hosted_run"]["GITHUB_RUN_ATTEMPT"]
                identity = artifact_identity(api, args.artifact_id, args.artifact_digest, plan, os.environ,
                    "verified-linux-x86_64-" + os.environ["GITHUB_RUN_ID"] + "-" + attempt)
                verify_downloaded_artifact(api, args.artifact_id, args.artifact_digest, args.export_dir)
                if not args.cross_dir:
                    raise ReleaseError("cross artifacts required")
                identity["cross"] = cross_identities(api, args.cross_dir, plan, os.environ)
        if args.command == "package":
            result = package(PROJECT, args.export_dir, args.download_dir, args.runtime_dir, plan,
                             args.output, identity, args.rehearsal, args.offline, args.cross_dir)
        else:
            artifact_identity(api, args.artifact_id, args.artifact_digest, plan, os.environ)
            verify_downloaded_artifact(api, args.artifact_id, args.artifact_digest, args.package, release_package=True)
            provenance = json.loads((args.package / "provenance.json").read_text())
            original = provenance["ci_artifact"]
            artifact_identity(api, original["id"], original["digest"].removeprefix("sha256:"),
                              plan, os.environ, original["name"])
            if (set(original.get("cross", {})) != set(cross.TARGETS)
                    or set(provenance.get("cross_targets", {})) != set(cross.TARGETS)):
                raise ReleaseError("publication requires all cross targets")
            for arch, item in original["cross"].items():
                artifact_identity(api, item["id"], item["digest"].removeprefix("sha256:"),
                                  plan, os.environ, "cross-" + arch)
            result = publish(api, args.package, plan)
        print(json.dumps(result, sort_keys=True))
    except (ReleaseError, SourceError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
