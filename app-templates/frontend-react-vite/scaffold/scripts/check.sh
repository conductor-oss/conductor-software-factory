#!/bin/sh
# The template's check: CI and the harness run exactly this. Install from the lockfile (or the exact pins in
# package.json before the first lockfile exists), type-check, test (the API mocked by MSW), build.
set -eu
cd "$(dirname "$0")/.."
if [ -f package-lock.json ]; then
  npm ci --no-audit --no-fund --loglevel=error
else
  npm install --no-audit --no-fund --loglevel=error
fi
npm run typecheck
npm test
npm run build
