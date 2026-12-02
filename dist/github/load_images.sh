#!/usr/bin/env bash
# On the machine that will run the service: put the image files back together if they were split,
# check them against the checksums, and load them into Docker.
#
#   scripts/load_images.sh [folder with the .tar.gz files or their parts]     (default: dist/images)
#
# Files over GitHub's 100 MB limit travel as parts: <name>.tar.gz.part-aa, .part-ab, ...
set -euo pipefail
DIR="${1:-$(dirname "$0")/../dist/images}"
cd "$DIR"

for first in toystack-context-*.tar.gz.part-aa; do
  [ -f "$first" ] || continue
  whole="${first%.part-aa}"
  if [ ! -f "$whole" ]; then
    echo "== joining ${whole}"
    cat "${whole}".part-* > "${whole}"
  fi
done
for sums in SHA256SUMS-*.txt; do
  [ -f "$sums" ] || continue
  if command -v sha256sum >/dev/null 2>&1; then sha256sum -c "$sums"; else shasum -a 256 -c "$sums"; fi
done
for file in toystack-context-*.tar.gz; do
  case "$file" in *-code-*) continue ;; esac                # the source code, not an image
  echo "== ${file}"
  gunzip -c "${file}" | docker load
done
docker images --format '{{.Repository}}:{{.Tag}}  {{.Size}}' | grep '^toystack/context-'
