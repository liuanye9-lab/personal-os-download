#!/bin/bash
set -euo pipefail

REPOSITORY="${PERSONAL_OS_GITHUB_REPOSITORY:-https://github.com/liuanye9-lab/personal-os-download.git}"
PROFILE="web"
REF="main"
PRINT_ONLY=0
DSH_PACKAGE="${PERSONAL_OS_DSH_PACKAGE:-@deepseek-ai/dsh@0.2.2-rc.5}"

usage() {
  printf '%s\n' "Usage: $0 [--profile web|desktop] [--ref branch|tag|commit] [--print-spec]"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile) PROFILE="${2:?missing profile}"; shift 2 ;;
    --ref) REF="${2:?missing ref}"; shift 2 ;;
    --print-spec) PRINT_ONLY=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) printf 'Unknown argument: %s\n' "$1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ "$REF" =~ ^[0-9a-fA-F]{40}$ ]]; then
  COMMIT="$REF"
else
  COMMIT=""
  while read -r SHA REFERENCE; do
    if [[ "$REFERENCE" == "refs/tags/$REF^{}" ]]; then
      COMMIT="$SHA"
      break
    fi
    if [[ -z "$COMMIT" && ( "$REFERENCE" == "refs/heads/$REF" || "$REFERENCE" == "refs/tags/$REF" ) ]]; then
      COMMIT="$SHA"
    fi
  done < <(git ls-remote "$REPOSITORY" "refs/heads/$REF" "refs/tags/$REF" "refs/tags/$REF^{}")
fi
if [[ ! "$COMMIT" =~ ^[0-9a-fA-F]{40}$ ]]; then
  printf 'Could not resolve %s to a commit in %s\n' "$REF" "$REPOSITORY" >&2
  exit 1
fi

SPEC="git+${REPOSITORY}#${COMMIT}&path:/dsh-plugin"
if [[ "$PRINT_ONLY" == 1 ]]; then
  printf '%s\n' "$SPEC"
  exit 0
fi

SHIM_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/personal-os-dsh-install.XXXXXX")"
trap 'rm -rf "$SHIM_ROOT"' EXIT
if ! command -v pnpm >/dev/null 2>&1; then
  if ! command -v corepack >/dev/null 2>&1; then
    printf '%s\n' 'pnpm is unavailable and Corepack is not installed. Install Node.js with Corepack first.' >&2
    exit 1
  fi
  mkdir -p "$SHIM_ROOT/bin"
  corepack enable pnpm --install-directory "$SHIM_ROOT/bin"
  export PATH="$SHIM_ROOT/bin:$PATH"
fi

if [[ -n "${DSH_BIN:-}" ]]; then
  "$DSH_BIN" plugin --profile "$PROFILE" add "$SPEC"
else
  npx -y --package "$DSH_PACKAGE" dsh plugin --profile "$PROFILE" add "$SPEC"
fi
printf 'Installed personal-os-dsh at commit %s in the %s profile.\n' "$COMMIT" "$PROFILE"
printf '%s\n' 'Restart DSH if the profile does not support hot reload.'
