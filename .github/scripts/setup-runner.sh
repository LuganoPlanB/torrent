#!/usr/bin/env bash
set -euo pipefail

if [[ ${GITHUB_ACTIONS:-} != true || ${RUNNER_OS:-} != Linux || ${RUNNER_ENVIRONMENT:-} != github-hosted ]]; then
    printf '%s\n' 'Prerequisite installation is restricted to GitHub-hosted Linux runners.' >&2
    exit 2
fi

sudo apt-get update
sudo apt-get install --no-install-recommends -y \
    build-essential autoconf automake libtool pkg-config ccache bubblewrap \
    ncurses-bin binutils curl ca-certificates git python3
python3 scripts/runner-preflight.py
