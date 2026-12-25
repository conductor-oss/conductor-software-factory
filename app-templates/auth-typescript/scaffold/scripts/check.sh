#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
npm ci --no-audit --no-fund
npm run build
node --test test/keys.mjs
