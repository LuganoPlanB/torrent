"""Durable local release fixture. Never opens a network connection."""
import json
from pathlib import Path
import shutil


class LocalReleaseAPI:
    def __init__(self, root, interrupt_after=None, starter=False):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "state.json"
        self.state = json.loads(self.path.read_text()) if self.path.exists() else dict(tags={}, releases=[], events=[])
        self.interrupt_after = interrupt_after
        self.starter = starter
        self.uploads = 0

    def save(self, event):
        self.state["events"].append(event)
        self.path.write_text(json.dumps(self.state, sort_keys=True, indent=2) + "\n")

    def find(self, tag):
        return next((r for r in self.state["releases"] if r["tag_name"] == tag), None)

    def tag(self, tag):
        return self.state["tags"].get(tag)

    def create_tag(self, tag, commit):
        if tag in self.state["tags"]:
            raise RuntimeError("fixture tag collision")
        self.state["tags"][tag] = commit
        self.save("create-tag")

    def create(self, tag, commit, body):
        release = dict(id=len(self.state["releases"])+1, tag_name=tag, target_commitish=commit,
                       body=body, draft=True, prerelease=False, assets=[], html_url="fixture://release/"+tag)
        self.state["releases"].append(release)
        self.save("create-draft")
        return release

    def assets(self, release):
        return list(release["assets"])

    def upload(self, release, name, path):
        self.uploads += 1
        item = dict(id=max([a["id"] for a in release["assets"]] + [0]) + 1, name=name,
                    state="uploaded", size=path.stat().st_size)
        if self.starter and self.uploads == self.interrupt_after:
            item.update(state="starter", size=0)
        else:
            shutil.copyfile(path, self.root / name)
        release["assets"].append(item)
        self.save("upload:"+name)
        if self.uploads == self.interrupt_after:
            raise OSError("fixture interrupted upload after remote state persisted")

    def remove_starter(self, asset):
        for release in self.state["releases"]:
            release["assets"][:] = [item for item in release["assets"] if item["id"] != asset["id"]]
        self.save("remove-empty-starter")

    def download(self, asset, path):
        shutil.copyfile(self.root / asset["name"], path)

    def publish(self, release):
        release["draft"] = False
        self.save("publish")
        return release
