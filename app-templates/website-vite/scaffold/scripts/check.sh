#!/bin/sh
# The template's check: CI and the harness run exactly this.
set -eu
cd "$(dirname "$0")/.."
npm install --no-audit --no-fund --loglevel=error
npm run build
npm test
