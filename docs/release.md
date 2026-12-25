# Release version planning

The requested `ietf-tools/semver` action is published as
[`ietf-tools/semver-action`](https://github.com/ietf-tools/semver-action).
The workflow pins v1.12.0 at `46feaa27e7375da0e3d602721e9fb9573598b880`.
Its metadata, implementation and packaged Node 24 entry point were inspected.
`semver-action-fixture.json` also pins the source archive used by local tests.

The destination is `LuganoPlanB/torrent` on `main`. Pull requests build and
verify the [four Linux targets](static-build.md#linux-targets) with read-only
permissions. A trusted push can package a candidate after all four pass.
Only the publish job has write permission. `release-config.json` enables
automatic releases for the configured repository and branch. The version job
and publisher each validate the push metadata.

After both cold and warm CI jobs pass, the version job checks out the exact
tested event SHA with complete history and tags. Only a push to the configured
repository's actual default branch is eligible. Forks, pull requests, manual
events, deleted branches and inconsistent event metadata cannot select a release.
One workflow concurrency group per ref serializes default-branch releases;
running builds are never cancelled by a newer release candidate.

`scripts/release_version.py prepare` selects the highest stable project version
by numeric SemVer order, independently of tag dates. Project version tags must
be canonical `vMAJOR.MINOR.PATCH` values without prerelease/build suffixes or
leading zeroes. Divergent version tags and shallow histories fail closed.
Other tag namespaces are ignored. These releases have their own sequence,
independent of upstream rTorrent/libtorrent's version.

With no project tags, the initial version is exactly `v0.1.0`; no synthetic tag
is created. The action requires an existing comparison tag, so this initial
case is handled explicitly. Later runs supply `fromTag` and the immutable
candidate SHA as `branch`. This bypasses the action's bounded latest-tag lookup
and prevents a moving branch from changing the compared commit range.

The action's explicit minor prefixes are `feat, feature`; patch prefixes are
`fix, bugfix, perf, refactor, test, tests`. A breaking header (`!`) or
`BREAKING CHANGE` footer selects a major bump, including before v1. When
none of the commits selects a bump, `noVersionBumpBehavior: patch` gives
documentation, chores and plain merge messages a patch release. A rerun
at an already tagged commit stays idle. `noNewCommitBehavior` is `silent`
and `patchAll` is false. `current`, `next` and `bump` are
validated together against the prepared history. Missing/no-bump output stays
ineligible, and malformed, mismatched or colliding output fails closed.

`finalize` rereads event context and tag targets before recording an eligible
plan. A competing tag change invalidates an old plan; retrying a candidate
already tagged at its highest version returns `already-tagged` without another
release. These scripts only read Git. Publication must separately recheck
existing tags/assets and handle matching draft recovery; planning alone grants
no publication authority. `release-plan-RUN-ATTEMPT` retains the JSON decision
for seven days. It binds repository, branch, candidate commit, comparison tags,
selected version and reason. A separate package manifest binds release assets.

## Tested bytes, sources and notices

The warm job exports `project.json` and `project-source.tar`: the Git commit,
clean-tree status, and a digest of its exact tracked source archive. Production
packaging requires the clean tested commit, push event and repository to agree
with the version plan and warm-job summary. It downloads the warm artifact by
the numeric ID emitted by its upload step. The GitHub API must confirm that
ID, SHA-256 archive digest, expected name, run ID and head SHA; expired or
unrelated artifacts fail. The downloaded export's complete internal manifest,
binary and build input identities and successful warm checks are also verified.
Warm evidence must contain all twelve expected build, engine, terminal, offline,
cache-restoration, changed-input, restored-terminal, CLI build and session/CLI command records.
`checks.json` must equal the summary's records, every recorded log digest must
match its exported bytes, and command identities/work directories must agree.
Engine/client/runtime success markers and a nonempty successful offline test
selection are required. Binary and cache summaries must agree with the exported
binary and statistics. An empty list of successful checks is rejected.
Production packaging also generates `git archive` from the clean local candidate
commit and compares its digest with the exported project source archive; an
internally consistent archive from another tree is rejected.
The scripts independently download each plan/build/package ZIP, require its
actual SHA-256 to match the upload digest, and compare every extracted file
against that ZIP. They do not rely on a downloader's digest warning.
No executable is rebuilt, stripped or otherwise changed during packaging.

Each cross job exports a binary and a receipt identifying its tested commit,
SDK, dependency snapshot and QEMU driver. Packaging verifies the three artifact ZIPs
against the run and commit and checks each receipt and ELF before assembly.

GitHub Releases publishes four tested executables: `rtorrent-x86_64`,
`rtorrent-aarch64`, `rtorrent-armv7l` and `rtorrent-riscv64`.
The Actions package retains checksums, source archives, notices, build
provenance, the installer fixture and the CLI for verification. The source
installer lives in the repository root.

The CI source tar contains the tested project and upstream rTorrent/libtorrent
sources, Dear ImGui, ImKit, Clay, and the run’s `build-inputs.json`. CppUnit is
recorded in the snapshot as a test dependency. Dyne supplies the prebuilt SDK
libraries. The source tar excludes their sources and the CppUnit archive.

Packaging uses the warm build export and fetches no upstream sources. It
copies the graphics notices from the SDK and checks them against the tested
SDK inventory. It includes the [musl copyright notice](../notices/musl-COPYRIGHT)
in the bundle and `NOTICES.txt`. The open redistribution review in
[redistribution-review.json](../redistribution-review.json) is carried with the
package provenance.

## Draft reconciliation and publication

Packaging uses read permissions. The publication job consumes that exact
package artifact ID/digest, verifies it against the current run/head SHA and
rechecks the original warm artifact. Only its final script has `contents: write`.
The script validates destination, trusted push metadata,
version plan, local tag history and every package file before publication.
Its GitHub REST transport has fixed GitHub origins; authenticated API calls do
not follow redirects. Signed asset downloads use a fresh unauthenticated request
to GitHub's asset host. Artifact downloads additionally allow GitHub's documented
Azure blob storage hosts; see the [runner network reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).
The connected app lacks release mutation tools, so this
workflow implements the documented GitHub REST release operations directly.

A release body records the package-manifest digest, and its tag and target SHA
must match. Uploaded assets stay in a draft. A rerun resumes only a draft with
that exact identity; existing assets are downloaded and compared byte for byte.
Wrong tags, different manifests, extra/duplicate assets and differing bytes are
preserved and refused. An empty `starter` upload may be removed only from the
matching draft. Missing expected assets are uploaded, then all published binary downloads
are checked for digest, size and uploaded status. Only afterward is the tag
created (or a matching tag retained), rechecked, and the draft published as
latest. Matching complete published releases return without mutation. Incomplete
published releases are refused. Failed or uncertain writes preserve the draft;
the script does not blindly repeat an uncertain POST.

For interruption recovery, rerun only the failed publication job of the same
workflow run while its seven-day artifacts remain available. This retains the
tested warm and package IDs even if the run attempt changes. Rerunning all jobs
can produce different provenance/package bytes and will refuse to overwrite a
previous draft. Resolve a conflicting draft/tag explicitly; never delete one
just to force a new version. Workflow serialization assumes one authorized
publisher; manual asset mutations during verification are outside that contract.

## Local checks

The version tests create disposable repositories and never tag this project.
The real pinned action runs with a fixture token against a loopback-only fake
GitHub API populated from those repositories. A preloaded network guard rejects
nonfixture requests. The cases include fix, feature, both breaking-change forms,
patch fallback, no new commits and paginated history. Other tests cover the initial
release, untrusted contexts, malformed outputs, divergent/shallow histories and
a competing tag followed by a safe retry. API server shutdown and thread joins
are checked. These are local contract tests, not hosted-run evidence.

```sh
python3 scripts/check-semver-action.py --work-dir /absolute/task/semver --download-dir /absolute/task/downloads
```

This check needs Node 24, Python 3.12+, Git and curl for the first archive fetch.
Add `--offline` to require its checksum-pinned archive in the download directory.
The cumulative `./check --full ...` runs this gate before building. Plain
`./check` runs history/trust contracts but skips the real-action cases unless
the checker supplies the verified action path. The full gate does not skip them.

`python3 -m unittest discover -s tests -p test_release_assets.py -v` runs offline
packaging, source-integrity, artifact-binding, permission, interruption/rerun,
starter recovery and conflict-refusal fixtures. Real GitHub REST publication and
hosted Actions remain separately unverified until authorized execution.

For a four-target rehearsal, place the three outputs from `scripts/cross.py`
under one directory as `cross-arm_64`, `cross-arm_hf` and `cross-riscv_64`.
Pass that parent with `--cross-dir` to the package command. Omitting it is
supported only for a local x86-64 rehearsal with the run’s resolved inputs.

For a real-binary local rehearsal, create a fixture version plan with
`eligible: true`, version, tested source commit, fixture `owner/repository`,
default branch and comparison tags. Then run:

```sh
python3 scripts/release_assets.py package --export-dir /verified/warm/export --plan /task/fixture-plan.json --output /task/package --rehearsal
python3 scripts/rehearse-release.py --package /task/package --plan /task/fixture-plan.json --work-dir /task/rehearsal --terminal-work-dir /verified/warm --expected-binary-sha256 VERIFIED_BINARY_SHA256
```

The first command uses the source archives in the warm export.
Rehearsal packages are marked and cannot enter the production publisher. The
second command persists a local draft, injects an interrupted upload, resumes,
checks a mutation-free retry, verifies the published fixture binaries and runs the
repository installer against local fixture downloads, verifies the installed
binary and launches help under fresh HOME. It reruns the minimal-root terminal
PTY test using those installed bytes. Its curl fixture serves only local bytes;
the PTY has an isolated network namespace. A fixture result has no public URL.
