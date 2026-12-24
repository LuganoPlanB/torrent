#!/bin/sh
# Packaging replaces this literal only after the destination is confirmed.
# No environment variable or command-line option may override this binding.
PROJECT_REPOSITORY=''

set -eu
LC_ALL=C
export LC_ALL

fail() {
    printf 'planb-torrent: %s\n' "$*" >&2
    exit 1
}

usage() {
    printf 'Usage: sh install.sh [vMAJOR.MINOR.PATCH]\n'
    printf 'Omit the version to resolve the latest stable release once.\n'
    printf 'PREFIX defaults to ~/.local; overrides must be absolute paths.\n'
}

valid_version() {
    # Stable SemVer tags only; forbid leading zeroes, suffixes and URL syntax.
    printf '%s\n' "$1" | awk '
        /^v[0-9]+\.[0-9]+\.[0-9]+$/ {
            sub(/^v/, ""); n = split($0, parts, ".")
            for (i = 1; i <= n; i++)
                if (length(parts[i]) > 1 && substr(parts[i], 1, 1) == "0") exit 1
            valid = 1
        }
        END { if (!valid || NR != 1) exit 1 }
    '
}

cleanup() {
    cleanup_status=$?
    trap - 0
    if [ -n "$install_tmp" ]; then
        if ! rm -f "$install_tmp"; then
            printf 'planb-torrent: cannot remove temporary installation file\n' >&2
            [ "$cleanup_status" -ne 0 ] || cleanup_status=1
        fi
    fi
    if [ -n "$download_dir" ]; then
        if ! rm -rf "$download_dir"; then
            printf 'planb-torrent: cannot remove temporary download directory\n' >&2
            [ "$cleanup_status" -ne 0 ] || cleanup_status=1
        fi
    fi
    exit "$cleanup_status"
}

fetch() {
    # No retries: each request and the total download are bounded.
    download_http=$(curl --disable --fail --silent --show-error --location \
        --proto '=https' --proto-redir '=https' --max-redirs 5 \
        --connect-timeout 10 --max-time 120 --max-filesize "$3" \
        --output "$2" --write-out '%{http_code}' "$1") || fail "download failed: $1"
    [ "$download_http" = 200 ] || fail "download failed: expected HTTP 200, received $download_http"
    download_size=$(wc -c < "$2")
    [ "$download_size" -le "$3" ] || fail 'download exceeds size limit'
    [ "$download_size" -gt 0 ] || fail 'empty download'
}

main() {
    case ${1-} in
        -h|--help) [ "$#" -eq 1 ] || fail 'unexpected argument'; usage; exit 0 ;;
    esac
    [ "$#" -le 1 ] || fail 'expected at most one version'
    release_version=${1-}
    if [ "$#" -eq 1 ]; then
        valid_version "$release_version" || fail 'version must be stable vMAJOR.MINOR.PATCH'
    fi
    if [ "${PREFIX+x}" = x ]; then
        install_prefix=$PREFIX
    else
        [ -n "${HOME-}" ] || fail 'HOME must be set when PREFIX is omitted'
        install_prefix=$HOME/.local
    fi
    case "$install_prefix" in
        /*) ;;
        *) fail 'PREFIX must be a nonempty absolute path' ;;
    esac
    # Normalize trailing slashes without resolving user-controlled symlinks.
    while [ "$install_prefix" != / ] && [ "${install_prefix%/}" != "$install_prefix" ]; do
        install_prefix=${install_prefix%/}
    done
    install_bin=${install_prefix%/}/bin
    install_target=$install_bin/planb-torrent

    # Validate exactly one owner/repository pair before constructing any URL.
    printf '%s\n' "$PROJECT_REPOSITORY" | awk '
        /^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9][A-Za-z0-9_.-]*$/ {
            split($0, p, "/")
            if (length(p[1]) <= 39 && length(p[2]) <= 100 &&
                p[1] !~ /-$/ && p[1] !~ /--/) valid = 1
        }
        END { if (!valid || NR != 1) exit 1 }
    ' || fail 'release repository is unbound or invalid; obtain a destination-bound installer'
    project_origin="https://github.com/$PROJECT_REPOSITORY"

    host_os=$(uname -s) || fail 'cannot identify operating system'
    host_machine=$(uname -m) || fail 'cannot identify machine'
    case "$host_os/$host_machine" in
        Linux/x86_64|Linux/amd64) artifact=planb-torrent-linux-x86_64 ;;
        Linux/aarch64|Linux/arm64) artifact=planb-torrent-linux-arm_64 ;;
        Linux/armv7l|Linux/armv8l) artifact=planb-torrent-linux-arm_hf ;;
        Linux/riscv64) artifact=planb-torrent-linux-riscv_64 ;;
        *) fail "unsupported target: $host_os/$host_machine" ;;
    esac
    for dependency in curl sha256sum mktemp wc awk cmp mkdir cat chmod mv rm; do
        command -v "$dependency" >/dev/null 2>&1 || fail "missing dependency: $dependency"
    done
    # Older curl only enforces max-filesize when the size is known in advance.
    # Require the release that also bounds unknown-length/chunked transfers.
    curl_version=$(curl --disable --version) || fail 'cannot identify curl version'
    printf '%s\n' "$curl_version" | awk '
        NR == 1 && $1 == "curl" && $2 ~ /^[0-9]+\.[0-9]+\.[0-9]+$/ {
            split($2, v, ".")
            if (v[1] > 8 || (v[1] == 8 && v[2] >= 4)) supported = 1
        }
        END { if (!supported) exit 1 }
    ' || fail 'curl 8.4.0 or newer with a valid release version is required'

    umask 077
    download_dir=$(mktemp -d "${TMPDIR:-/tmp}/planb-torrent-download.XXXXXXXX") || fail 'cannot create temporary directory'
    trap cleanup 0
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM

    if [ -z "$release_version" ]; then
        # HEAD follows latest exactly once. Assets always use the selected tag.
        resolved_record=$(curl --disable --fail --silent --show-error --location --head \
            --proto '=https' --proto-redir '=https' --max-redirs 5 \
            --connect-timeout 10 --max-time 30 --max-filesize 262144 \
            --output /dev/null --write-out '%{http_code} %{url_effective}' \
            "$project_origin/releases/latest") || fail 'latest release resolution failed'
        [ "${resolved_record%% *}" = 200 ] || fail 'latest release resolution failed: expected HTTP 200'
        resolved_url=${resolved_record#* }
        case "$resolved_url" in
            "$project_origin/releases/tag/"*) release_version=${resolved_url#"$project_origin/releases/tag/"} ;;
            *) fail 'latest release resolved outside the bound repository' ;;
        esac
        valid_version "$release_version" || fail 'latest release has an unsupported version tag'
    fi

    asset_origin="$project_origin/releases/download/$release_version"
    fetch "$asset_origin/$artifact" "$download_dir/$artifact" 134217728
    fetch "$asset_origin/$artifact.sha256" "$download_dir/$artifact.sha256" 256
    # One canonical sidecar record, tied to this exact artifact; never feed
    # untrusted filenames/options from the sidecar into a checksum command.
    [ "$(wc -l < "$download_dir/$artifact.sha256")" -eq 1 ] || fail 'malformed SHA-256 sidecar'
    expected_digest=$(awk -v artifact="$artifact" '
        NR == 1 && length($1) == 64 && $1 !~ /[^0-9a-f]/ &&
            $0 == $1 "  " artifact { digest = $1 }
        END { if (NR != 1 || digest == "") exit 1; print digest }
    ' "$download_dir/$artifact.sha256") || fail 'malformed SHA-256 sidecar'
    # Text parsers have implementation-specific NUL handling. Compare the
    # original bytes against the complete canonical record as a separate gate.
    printf '%s  %s\n' "$expected_digest" "$artifact" > "$download_dir/expected.sha256"
    cmp -s "$download_dir/expected.sha256" "$download_dir/$artifact.sha256" || fail 'malformed SHA-256 sidecar'
    # Standard input avoids GNU filename escaping when TMPDIR has backslashes.
    actual_record=$(sha256sum < "$download_dir/$artifact") || fail 'SHA-256 calculation failed'
    actual_digest=${actual_record%% *}
    [ "$actual_digest" = "$expected_digest" ] || fail 'SHA-256 digest mismatch'

    # Do not touch the destination until verification is complete. The prefix
    # must be trusted and have a single installer writer (see docs/installer.md).
    mkdir -p "$install_bin" || fail 'cannot create PREFIX/bin'
    [ ! -d "$install_target" ] || fail 'installation target is a directory'
    install_tmp=$(mktemp "$install_bin/.planb-torrent.XXXXXXXX") || fail 'cannot create installation staging file'
    cat "$download_dir/$artifact" > "$install_tmp" || fail 'cannot write installation staging file'
    chmod 755 "$install_tmp" || fail 'cannot make installation executable'
    mv -f "$install_tmp" "$install_target" || fail 'cannot replace installed executable'
    install_tmp=''
    printf 'Installed planb-torrent %s at %s\n' "$release_version" "$install_target"
    case ":${PATH-}:" in
        *":$install_bin:"*) ;;
        *) printf 'Add this directory to PATH in your parent shell: %s\n' "$install_bin" ;;
    esac
}

download_dir=''
install_tmp=''
main "$@"
