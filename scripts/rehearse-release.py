#!/usr/bin/env python3
"""Rehearse release recovery, the README command and PTY smoke with a local fixture."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from build import PROJECT, digest
from artifacts import CLI
from release_assets import ReleaseError, publish, verify_package

sys.path.insert(0, str(PROJECT / "tests"))
from release_fixture import LocalReleaseAPI


def main(args):
    for name in ("package", "plan", "work_dir", "terminal_work_dir"):
        setattr(args, name, getattr(args, name).resolve())
    if args.work_dir.exists():
        raise ReleaseError("rehearsal directory already exists; preserve evidence")
    args.work_dir.mkdir(parents=True)
    plan = json.loads(args.plan.read_text())
    manifest = verify_package(args.package)
    if not manifest["rehearsal"]:
        raise ReleaseError("rehearsal requires a marked fixture package")
    api_root = args.work_dir / "release-fixture"
    interrupted = LocalReleaseAPI(api_root, interrupt_after=2)
    try:
        publish(interrupted, args.package, plan, allow_rehearsal=True)
    except OSError as error:
        if "fixture interrupted upload" not in str(error):
            raise
    else:
        raise ReleaseError("interruption was not injected")
    if not interrupted.find(plan["version"])["draft"] or interrupted.tag(plan["version"]) is not None:
        raise ReleaseError("interrupted upload became publicly visible")
    resumed = LocalReleaseAPI(api_root)
    publish(resumed, args.package, plan, allow_rehearsal=True)
    events = resumed.state["events"][:]
    if publish(resumed, args.package, plan, allow_rehearsal=True)["status"] != "already-published" or resumed.state["events"] != events:
        raise ReleaseError("matching published retry mutated fixture")
    home = args.work_dir / "fresh-home"
    home.mkdir()
    tools = args.work_dir / "tools"
    tools.mkdir()
    transport = tools / "curl"
    transport.write_text("#!" + sys.executable + "\n" + '''import json, os, pathlib, shutil, sys
args=sys.argv[1:]
if args[0] != '--disable': raise SystemExit(90)
if '--version' in args:
    print('curl 8.4.0 (local fixture)')
    raise SystemExit(0)
origin='https://github.com/'+os.environ['FIXTURE_REPOSITORY']
url=args[-1]
with open(os.environ['FIXTURE_REQUESTS'],'a') as log: log.write(json.dumps(args)+'\\n')
if '--head' in args:
    if url != origin+'/releases/latest': raise SystemExit(91)
    print('200 '+origin+'/releases/tag/'+os.environ['FIXTURE_VERSION'],end='')
else:
    prefixes=[origin+'/releases/download/'+os.environ['FIXTURE_VERSION']+'/',origin+'/releases/latest/download/']
    prefix=next((p for p in prefixes if url.startswith(p)),None)
    if prefix is None: raise SystemExit(92)
    name=url[len(prefix):]
    if name not in ('install.sh','planb-torrent-linux-x86_64','planb-torrent-linux-x86_64.sha256'): raise SystemExit(93)
    source=pathlib.Path(os.environ['FIXTURE_ASSETS'])/name
    target=pathlib.Path(args[args.index('--output')+1])
    shutil.copyfile(source,target)
    print('200',end='')
''')
    transport.chmod(0o755)
    command=(PROJECT/"README.md").read_text().split("<!-- release-install-command -->",1)[1].split("```sh\n",1)[1].split("```",1)[0].strip()
    destination = json.loads((PROJECT / "release-config.json").read_text())["repository"]
    origin = "https://github.com/" + destination + "/"
    if command.count(origin) != 1:
        raise ReleaseError("README installer destination differs from release configuration")
    command = command.replace(origin, "https://github.com/" + plan["repository"] + "/")
    env=dict(os.environ, HOME=str(home), PATH=str(tools)+os.pathsep+os.environ["PATH"],
        FIXTURE_REPOSITORY=plan["repository"], FIXTURE_VERSION=plan["version"], FIXTURE_ASSETS=str(api_root),
        FIXTURE_REQUESTS=str(args.work_dir/"installer-requests.jsonl"),
        XDG_CONFIG_HOME=str(home/".config"),XDG_CACHE_HOME=str(home/".cache"))
    env.pop("PREFIX",None)
    with (args.work_dir/"install.log").open("w") as log:
        subprocess.run(["sh","-c",command],env=env,cwd=args.work_dir,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=30)
    installed=home/".local/bin/planb-torrent"
    if digest(installed) != args.expected_binary_sha256 or digest(installed) != manifest["assets"][installed.name+"-linux-x86_64"]["sha256"]:
        raise ReleaseError("installed bytes differ from the verified binary")
    env["PATH"]=str(installed.parent)+os.pathsep+env["PATH"]
    with (args.work_dir/"help.log").open("w") as log:
        subprocess.run(["planb-torrent","-h"],env=env,cwd=home,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=15)
    spec=importlib.util.spec_from_file_location("check_terminal",PROJECT/"scripts/check-terminal.py")
    checker=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    runtime=args.work_dir/"installed-runtime"
    runtime.mkdir()
    checker.runtime_checks(args.terminal_work_dir,installed,runtime)
    installed_cli = installed.parent / CLI
    shutil.copyfile(api_root / CLI, installed_cli)
    if digest(installed_cli) != manifest["assets"][CLI]["sha256"]:
        raise ReleaseError("downloaded CLI differs from verified release bytes")
    installed_cli.chmod(0o755)
    with (args.work_dir / "installed-cli.log").open("w") as log:
        subprocess.run([sys.executable, str(PROJECT / "scripts/check-session.py"), "--binary", str(installed),
                        "--cli", str(installed_cli), "--work-dir", str(args.work_dir / "installed-cli")],
                       env=env, cwd=PROJECT, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    result=dict(status="local-rehearsal-passed",binary_sha256=digest(installed),
        package_manifest_sha256=digest(args.package/"release-manifest.json"),assets=len(manifest["assets"])+1,
        cli_sha256=digest(installed_cli),cli="installed zipapp; real isolated separate-invocation transfer",
        interrupted=True,recovered=True,idempotent=True,READMECommand=command,
        publicReleaseURL=None,githubRun=None,network="fixture-only installer; isolated PTY namespace")
    (args.work_dir/"result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(f"PASS local release rehearsal: interrupted draft, rerun, {result['assets']} downloaded assets verified, "
          "README install, help, PTY and CLI transfer")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("package","plan","work-dir","terminal-work-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--expected-binary-sha256",required=True)
    main(parser.parse_args())
