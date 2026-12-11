#!/usr/bin/env bash
# Bundle the Neo4j Visualization Library into web/vendor/nvl.mjs for the kitchen graph page.
# NVL is proprietary (see its LICENSE.txt), so the bundle is built locally and never committed.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
(cd "$tmp" && npm init -y >/dev/null && npm i --silent @neo4j-nvl/base@2.1.0 esbuild@0.24.2 \
  && echo 'export { NVL } from "@neo4j-nvl/base";' > entry.mjs \
  && npx esbuild entry.mjs --bundle --format=esm --minify --outfile=out.mjs --log-level=warning)
mkdir -p web/vendor
cp "$tmp/out.mjs" web/vendor/nvl.mjs
echo "built web/vendor/nvl.mjs"
