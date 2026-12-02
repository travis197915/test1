#!/usr/bin/env bash
# Build the three images from the prepared data in dist/.
#
#   scripts/build_images.sh                 # for this machine's processor
#   PLATFORM=linux/amd64 scripts/build_images.sh
#   scripts/build_images.sh api             # one image only: graph, lookup or api
#
# dist/neo4j/import/*.csv and dist/redis/context.rdb come from build/export_stores.py.
set -euo pipefail
cd "$(dirname "$0")/.."

VERSION="${CONTEXT_VERSION:-1.0.0}"
PLATFORM="${PLATFORM:-}"
ARCH_TAG=""
PLAT_ARGS=()
if [ -n "$PLATFORM" ]; then
  PLAT_ARGS=(--platform "$PLATFORM")
  ARCH_TAG="-${PLATFORM##*/}"
fi
WHAT="${1:-all}"
export DOCKER_BUILDKIT=1

build() {  # name, context
  echo "== toystack/$1:${VERSION}${ARCH_TAG}"
  docker buildx build --load ${PLAT_ARGS[@]+"${PLAT_ARGS[@]}"} -t "toystack/$1:${VERSION}${ARCH_TAG}" "${@:3}" "$2"
}

if [ "$WHAT" = all ] || [ "$WHAT" = graph ]; then
  test -f dist/neo4j/import/concepts.csv || { echo "dist/neo4j/import is empty: run build/export_stores.py first" >&2; exit 1; }
  cp images/neo4j/Dockerfile images/neo4j/schema.cypher images/neo4j/build-store.sh dist/neo4j/
  build context-graph dist/neo4j
fi
if [ "$WHAT" = all ] || [ "$WHAT" = lookup ]; then
  test -f dist/redis/context.rdb || { echo "dist/redis/context.rdb is missing: run build/export_stores.py first" >&2; exit 1; }
  mkdir -p dist/redis-image
  cp images/redis/Dockerfile images/redis/redis.conf images/redis/start.sh dist/redis/context.rdb dist/redis-image/
  build context-lookup dist/redis-image
fi
if [ "$WHAT" = all ] || [ "$WHAT" = api ]; then
  build context-api . -f images/api/Dockerfile
fi
docker images --format '{{.Repository}}:{{.Tag}}  {{.Size}}' | grep '^toystack/context-' || true
