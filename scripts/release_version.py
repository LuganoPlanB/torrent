#!/usr/bin/env python3
"""Plan a release from trusted, complete history; never create tags or releases."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

PROJECT = Path(__file__).resolve().parents[1]
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


class VersionError(ValueError):
    pass


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def trusted(config, event, env):
    """The checked-in binding and actual push metadata must all agree."""
    repository = event.get("repository", {})
    destination = config.get("repository")
    branch = config.get("default_branch")
    return bool(destination and branch and env.get("GITHUB_EVENT_NAME") == "push"
                and not repository.get("fork", True) and not event.get("deleted", False)
                and repository.get("full_name") == destination == env.get("GITHUB_REPOSITORY")
                and repository.get("default_branch") == branch
                and env.get("GITHUB_REF") == event.get("ref") == "refs/heads/" + branch
                and event.get("after") == env.get("GITHUB_SHA")
                and SHA.fullmatch(env.get("GITHUB_SHA", "")))


def history(repo, commit):
    if git(repo, "rev-parse", "--is-shallow-repository") != "false":
        raise VersionError("complete history and tags required; shallow checkout rejected")
    if git(repo, "rev-parse", "HEAD") != commit:
        raise VersionError("checkout is not the event commit")
    tags = {}
    for tag in git(repo, "tag", "--list").splitlines():
        if not tag.startswith("v"):
            continue
        if not TAG.fullmatch(tag):
            raise VersionError("unsupported project version tag: " + tag)
        target = git(repo, "rev-parse", tag + "^{commit}")
        if subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", target, commit],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            raise VersionError("version tag is outside candidate history: " + tag)
        tags[tag] = target
    return tags


def prepare(repo, config, event, env):
    plan = dict(schema=1, eligible=False, needs_bump=False, version="", current="",
                commit=env.get("GITHUB_SHA", ""), repository=config.get("repository"),
                default_branch=config.get("default_branch"), reason="untrusted-or-unbound")
    if not trusted(config, event, env):
        return plan
    tags = history(repo, plan["commit"])
    current = max(tags, key=lambda tag: tuple(map(int, TAG.fullmatch(tag).groups())), default="")
    plan.update(tags=tags, current=current, reason="compare-history")
    if current and tags[current] == plan["commit"]:
        plan["reason"] = "already-tagged"
    elif current:
        plan["needs_bump"] = True
    else:
        plan.update(version="v0.1.0", reason="initial-release")
    return plan


def finalize(repo, config, event, env, plan, action):
    fresh = prepare(repo, config, event, env)
    if fresh != plan:
        raise VersionError("release context or tag history changed; replan")
    if plan["reason"] in ("untrusted-or-unbound", "already-tagged"):
        return plan
    result = dict(plan)
    if plan["needs_bump"]:
        if action.get("current") != plan["current"]:
            raise VersionError("action compared a different tag")
        bump = action.get("bump", "")
        version = action.get("next", "")
        if not version and bump in ("", "none"):
            result.update(reason="no-release", needs_bump=False)
            return result
        if bump not in ("major", "minor", "patch") or not TAG.fullmatch(version):
            raise VersionError("invalid action version or bump")
        numbers = list(map(int, TAG.fullmatch(plan["current"]).groups()))
        index = ("major", "minor", "patch").index(bump)
        numbers[index] += 1
        numbers[index + 1:] = [0] * (2 - index)
        if version != "v" + ".".join(map(str, numbers)):
            raise VersionError("action output disagrees with bump")
        result.update(version=version, bump=bump, needs_bump=False, reason="conventional-commit")
    if result["version"] in plan["tags"]:
        raise VersionError("selected version already exists")
    result["eligible"] = True
    return result


def outputs(plan):
    destination = os.environ.get("GITHUB_OUTPUT")
    if destination:
        with open(destination, "a") as output:
            for name in ("eligible", "needs_bump", "version", "current", "commit"):
                value = plan[name]
                output.write(name + "=" + (str(value).lower() if isinstance(value, bool) else value) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "finalize"))
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args()
    config = json.loads((PROJECT / "release-config.json").read_text())
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    try:
        if args.stage == "prepare":
            plan = prepare(PROJECT, config, event, os.environ)
            args.plan.write_text(json.dumps(plan, sort_keys=True, indent=2) + "\n")
        else:
            plan = finalize(PROJECT, config, event, os.environ, json.loads(args.plan.read_text()),
                            {name: os.environ.get("ACTION_" + name.upper(), "")
                             for name in ("current", "next", "bump")})
            args.plan.write_text(json.dumps(plan, sort_keys=True, indent=2) + "\n")
        outputs(plan)
        print(json.dumps(plan, sort_keys=True))
    except VersionError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
