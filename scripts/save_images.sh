#!/usr/bin/env bash
# Write the three images to dist/images/ as files that can be carried to a machine with no internet access.
#
#   scripts/save_images.sh                # the images built for this machine
#   ARCH=amd64 scripts/save_images.sh     # the images built with PLATFORM=linux/amd64
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="${CONTEXT_VERSION:-1.0.0}"
TAG="${VERSION}${ARCH:+-$ARCH}"
mkdir -p dist/images
for name in context-graph context-lookup context-api; do
  out="dist/images/toystack-${name}-${TAG}.tar.gz"
  echo "== toystack/${name}:${TAG} -> ${out}"
  docker save "toystack/${name}:${TAG}" | gzip > "${out}"
done
(cd dist/images && shasum -a 256 toystack-*-"${TAG}".tar.gz > "SHA256SUMS-${TAG}.txt" && cat "SHA256SUMS-${TAG}.txt")
ls -lh dist/images
