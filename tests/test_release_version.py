"""Release decisions use disposable repositories; the real action sees a loopback API."""
from contextlib import contextmanager
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlparse

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
import release_version as version


class HistoryFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="version-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "history"
        self.repo.mkdir()
        self.command("init", "-q", "-b", "main")
        self.command("config", "user.name", "Fixture")
        self.command("config", "user.email", "fixture@example.invalid")
        self.config = dict(repository="fixture/planb-torrent", default_branch="main")
        self.env = dict(GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY="fixture/planb-torrent",
                        GITHUB_REF="refs/heads/main")
        self.event = dict(repository=dict(full_name="fixture/planb-torrent", default_branch="main", fork=False),
                          ref="refs/heads/main", deleted=False)
        self.commit("chore: initial fixture")

    def command(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True).strip()

    def commit(self, message):
        self.command("commit", "-q", "--allow-empty", "-m", message)
        sha = self.command("rev-parse", "HEAD")
        self.env["GITHUB_SHA"] = self.event["after"] = sha
        return sha

    def prepare(self):
        return version.prepare(self.repo, self.config, self.event, self.env)

    def finalize(self, plan, **action):
        return version.finalize(self.repo, self.config, self.event, self.env, plan, action)


class VersionContracts(HistoryFixture):
    def test_initial_version_without_synthetic_project_tag(self):
        before = self.command("show-ref", "--head")
        result = self.finalize(self.prepare())
        self.assertEqual(result["version"], "v0.1.0")
        self.assertTrue(result["eligible"])
        self.assertEqual(self.command("show-ref", "--head"), before)

    def test_unbound_destination_is_inert(self):
        self.config = dict(repository=None, default_branch=None)
        result = self.finalize(self.prepare(), next="v99.0.0", bump="major")
        self.assertFalse(result["eligible"])
        self.assertFalse(result["needs_bump"])

    def test_untrusted_events_and_mismatched_metadata_are_inert(self):
        changes = [("GITHUB_EVENT_NAME", "pull_request"), ("GITHUB_EVENT_NAME", "pull_request_target"),
                   ("GITHUB_EVENT_NAME", "workflow_dispatch"), ("GITHUB_REF", "refs/heads/feature"),
                   ("GITHUB_REPOSITORY", "attacker/fork"), ("GITHUB_SHA", "0" * 40)]
        for key, value in changes:
            with self.subTest(key=key, value=value):
                changed = dict(self.env, **{key: value})
                plan = version.prepare(self.repo, self.config, self.event, changed)
                self.assertFalse(plan["needs_bump"])
                self.assertFalse(plan["eligible"])
                self.assertEqual(plan["reason"], "untrusted-or-unbound")
                result = version.finalize(self.repo, self.config, self.event, changed, plan,
                                          dict(current="v0.1.0", next="v99.0.0", bump="major"))
                self.assertFalse(result["eligible"])

    def test_fork_push_and_branch_deletion_are_inert(self):
        self.event["repository"]["fork"] = True
        self.assertFalse(self.prepare()["needs_bump"])
        self.assertEqual(self.prepare()["reason"], "untrusted-or-unbound")
        self.event["repository"]["fork"] = False
        self.event["deleted"] = True
        self.assertEqual(self.prepare()["reason"], "untrusted-or-unbound")

    def test_retry_after_matching_tag_is_no_release(self):
        first = self.finalize(self.prepare())
        self.command("tag", first["version"])
        retry = self.finalize(self.prepare())
        self.assertFalse(retry["eligible"])
        self.assertEqual(retry["reason"], "already-tagged")

    def test_concurrent_tag_change_invalidates_plan(self):
        plan = self.prepare()
        self.assertTrue(self.finalize(plan)["eligible"])
        self.command("tag", "v0.1.0")
        with self.assertRaisesRegex(version.VersionError, "history changed"):
            self.finalize(plan)
        self.assertEqual(self.finalize(self.prepare())["reason"], "already-tagged")

    def test_checkout_change_invalidates_plan(self):
        plan = self.prepare()
        self.commit("fix: another commit")
        with self.assertRaisesRegex(version.VersionError, "changed"):
            self.finalize(plan)

    def test_shallow_history_is_rejected(self):
        shallow = self.root / "shallow"
        subprocess.run(["git", "clone", "-q", "--depth", "1", self.repo.as_uri(), str(shallow)], check=True)
        with self.assertRaisesRegex(version.VersionError, "shallow"):
            version.prepare(shallow, self.config, self.event, self.env)

    def test_invalid_project_tag_is_rejected(self):
        self.command("tag", "v01.0.0")
        with self.assertRaisesRegex(version.VersionError, "unsupported"):
            self.prepare()

    def test_divergent_version_tag_is_rejected(self):
        start = self.env["GITHUB_SHA"]
        self.commit("fix: other branch")
        self.command("tag", "v0.1.0")
        self.command("reset", "--hard", start)
        self.env["GITHUB_SHA"] = self.event["after"] = start
        with self.assertRaisesRegex(version.VersionError, "outside candidate"):
            self.prepare()

    def test_highest_version_selected_independent_of_tag_date(self):
        self.command("tag", "v0.9.0")
        self.command("tag", "v0.10.0")
        self.commit("fix: candidate")
        self.assertEqual(self.prepare()["current"], "v0.10.0")

    def test_bad_action_outputs_cannot_select_release(self):
        self.command("tag", "v0.1.0")
        self.commit("fix: candidate")
        plan = self.prepare()
        for action in (dict(current="v0.0.0", next="v0.1.1", bump="patch"),
                       dict(current="v0.1.0", next="v99.0.0", bump="patch"),
                       dict(current="v0.1.0", next="v0.1.1\ninjected=true", bump="patch"),
                       dict(current="v0.1.0", next="v0.1.1", bump="none")):
            with self.subTest(action=action), self.assertRaises(version.VersionError):
                self.finalize(plan, **action)

    def test_no_bump_has_no_version_and_no_release(self):
        self.command("tag", "v0.1.0")
        self.commit("docs: usage")
        result = self.finalize(self.prepare(), current="v0.1.0", next="", bump="none")
        self.assertFalse(result["eligible"])
        self.assertEqual(result["version"], "")

    def test_workflow_serializes_read_only_trusted_releases(self):
        text = (PROJECT / ".github/workflows/static.yml").read_text()
        self.assertIn("cancel-in-progress: false", text)
        self.assertIn("fetch-depth: 0", text)
        self.assertIn("fetch-tags: true", text)
        self.assertIn("noVersionBumpBehavior: patch", text)
        self.assertIn("branch: ${{ github.sha }}", text)
        self.assertNotIn("contents: write", text.split("  publish:\n", 1)[0])
        self.assertNotIn("pull_request_target:", text)
        lock = json.loads((PROJECT / "semver-action-fixture.json").read_text())
        self.assertIn("ietf-tools/semver-action@" + lock["revision"], text)
        self.assertTrue({"repository", "default_branch", "publication_enabled"} <=
                        set(json.loads((PROJECT / "release-config.json").read_text())))

    def test_checked_in_cli_binding_cannot_release(self):
        event_path = self.root / "event.json"
        event_path.write_text(json.dumps(self.event))
        output = self.root / "github-output"
        output.write_text("")
        plan = self.root / "plan.json"
        env = dict(os.environ, **self.env, GITHUB_EVENT_PATH=str(event_path), GITHUB_OUTPUT=str(output),
                   ACTION_CURRENT="v0.1.0", ACTION_NEXT="v99.0.0", ACTION_BUMP="major")
        for stage in ("prepare", "finalize"):
            run = subprocess.run([sys.executable, str(PROJECT / "scripts/release_version.py"), stage,
                                  "--plan", str(plan)], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
        self.assertFalse(json.loads(plan.read_text())["eligible"])
        self.assertNotIn("eligible=true", output.read_text())


@unittest.skipUnless(os.environ.get("PLANB_TEST_SEMVER_ACTION"),
                     "use scripts/check-semver-action.py for checksum-pinned real action fixtures")
class RealActionContracts(HistoryFixture):
    @contextmanager
    def api(self, plan):
        case = self
        requests = []
        messages = self.command("log", "--format=%H", plan["current"] + ".." + plan["commit"]).splitlines()
        commits = [dict(sha=sha, commit=dict(message=self.command("show", "-s", "--format=%B", sha)))
                   for sha in messages]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self, value):
                data = json.dumps(value).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.command, self.path, body))
                if self.path != "/graphql" or body.get("variables", {}).get("tag") != "refs/tags/" + plan["current"]:
                    self.send_error(400)
                    return
                self.respond(dict(data=dict(repository=dict(ref=dict(name=plan["current"],
                    target=dict(oid=case.command("rev-parse", plan["current"] + "^{commit}")))))))

            def do_GET(self):
                requests.append((self.command, self.path, None))
                parsed = urlparse(self.path)
                expected = "/repos/fixture/planb-torrent/compare/" + plan["current"] + "..." + plan["commit"]
                if parsed.path != expected:
                    self.send_error(400)
                    return
                page = int(parse_qs(parsed.query).get("page", ["1"])[0])
                self.respond(dict(total_commits=len(commits), commits=commits[(page - 1) * 100:page * 100]))

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield "http://127.0.0.1:" + str(server.server_port), requests
        finally:
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive(), "fixture API did not settle")

    def derive(self, plan):
        output = self.root / "action-output"
        output.write_text("")
        (self.root / "action-env").write_text("")
        action = Path(os.environ["PLANB_TEST_SEMVER_ACTION"]) / "dist/index.js"
        with self.api(plan) as (origin, requests):
            env = dict(PATH=os.environ["PATH"], HOME=str(self.root), GITHUB_REPOSITORY="fixture/planb-torrent",
                GITHUB_API_URL=origin, GITHUB_GRAPHQL_URL=origin + "/graphql", PLANB_FIXTURE_API=origin,
                GITHUB_OUTPUT=str(output), GITHUB_ENV=str(self.root / "action-env"),
                INPUT_TOKEN="fixture-token", INPUT_BRANCH=plan["commit"], INPUT_FROMTAG=plan["current"],
                INPUT_SKIPINVALIDTAGS="false", INPUT_NONEWCOMMITBEHAVIOR="silent",
                INPUT_NOVERSIONBUMPBEHAVIOR="patch", INPUT_MINORLIST="feat, feature",
                INPUT_PATCHLIST="fix, bugfix, perf, refactor, test, tests", INPUT_PATCHALL="false")
            result = subprocess.run(["node", "--require", str(PROJECT / "tests/fixtures/semver-network.cjs"),
                                     str(action)], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(requests, "actual action made no fixture API requests")
        # @actions/core writes multiline output with a random delimiter.
        lines = output.read_text().splitlines()
        values = {}
        for index, line in enumerate(lines):
            if "<<" in line:
                values[line.split("<<", 1)[0]] = lines[index + 1]
        self.assertEqual(values["current"], plan["current"])
        return self.finalize(plan, **{key: values.get(key, "") for key in ("current", "next", "bump")})

    def bump(self, message, expected):
        self.command("tag", "v0.1.0")
        self.commit(message)
        result = self.derive(self.prepare())
        self.assertEqual(result["version"], expected)
        self.assertTrue(result["eligible"])

    def test_real_fix(self):
        self.bump("fix: repair session", "v0.1.1")

    def test_real_feat(self):
        self.bump("feat(session): add pause", "v0.2.0")

    def test_real_breaking_header(self):
        self.bump("feat!: replace session interface", "v1.0.0")

    def test_real_breaking_footer(self):
        self.bump("fix: repair session\n\nBREAKING CHANGE: remove old setting", "v1.0.0")

    def test_real_docs_patch_fallback(self):
        self.bump("docs: clarify usage", "v0.1.1")

    def test_real_merge_patch_fallback(self):
        self.bump("Merge pull request #7 from example/update", "v0.1.1")

    def test_real_no_new_commits(self):
        self.command("tag", "v0.1.0")
        result = self.derive(self.prepare())
        self.assertEqual(result["reason"], "already-tagged")
        self.assertFalse(result["eligible"])

    def test_real_paginated_history_keeps_older_breaking_commit(self):
        self.command("tag", "v0.1.0")
        self.commit("feat!: break compatibility")
        for index in range(101):
            self.commit("fix: correction " + str(index))
        self.assertEqual(self.derive(self.prepare())["version"], "v1.0.0")


if __name__ == "__main__":
    unittest.main()
