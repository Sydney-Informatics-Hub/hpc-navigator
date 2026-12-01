#!/usr/bin/env bash
# Build the two packages researchers install, into dist/ (WP1.9). Needs uv and Node 24.
#   hpcnav      the command, the dashboard (with its built pages) and the bundled site folders
#   hpcnav-job  the in-job package and the hpcnav-run wrapper (standard library only)
# Each is built as an sdist, then a wheel from that sdist. The web build runs first, and the
# hpcnav build fails without it (HPCNAV_REQUIRE_WEB), so a release never lacks its pages.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$here/dist}"
(cd "$here/web" && npm ci && npm run build)
mkdir -p "$out"
HPCNAV_REQUIRE_WEB=1 uv build "$here/packages/hpcnav" --out-dir "$out"
uv build "$here/packages/hpcnav-job" --out-dir "$out"
echo "Built into $out:"
ls -1 "$out"
