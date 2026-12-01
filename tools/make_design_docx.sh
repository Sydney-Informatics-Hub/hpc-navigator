#!/usr/bin/env bash
# Regenerate DESIGN.docx from DESIGN.md (the master copy). Needs pandoc.
# word-reference.docx is pandoc's default style file with thin grey table borders added.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# Diagrams at full page width
sed -E 's#^(!\[[^]]*\]\(design-images/[^)]+\.png\))$#\1{width=100%}#' "$here/DESIGN.md" > "$tmp/DESIGN.md"
pandoc "$tmp/DESIGN.md" -f gfm+attributes -t docx \
  --resource-path="$here" \
  --reference-doc="$here/tools/word-reference.docx" \
  -o "$here/DESIGN.docx"
echo "Wrote $here/DESIGN.docx"
