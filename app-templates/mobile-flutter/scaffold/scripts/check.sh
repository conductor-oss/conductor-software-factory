#!/bin/sh
# The template's check: CI and the harness run exactly this.
set -eu
cd "$(dirname "$0")/.."
flutter pub get
flutter analyze
flutter test
