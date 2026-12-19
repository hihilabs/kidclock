#!/bin/bash
# Pack the clock app for a release or an image:  image/bundle.sh <version> <out-dir>
# Makes kidclock-app-<version>.tar.gz (app/, pi/, examples/, VERSION) and its .sha256, which is
# what a standalone clock's updater (pi/kidclock-update) downloads.
set -euo pipefail
cd "$(dirname "$0")/.."
v=$1 out=$2
case "$v" in *[!A-Za-z0-9._-]*|"") echo "bad version: $v"; exit 1 ;; esac
mkdir -p "$out"
stage=$(mktemp -d); trap 'rm -rf "$stage"' EXIT
cp -r app pi examples "$stage/"
find "$stage" -name __pycache__ -prune -exec rm -rf {} +
rm -f "$stage"/pi/kid.*.env "$stage"/pi/hosts.txt
echo "$v" > "$stage/VERSION"
echo "$v" > "$stage/app/www/version.txt"
tar -czf "$out/kidclock-app-$v.tar.gz" -C "$stage" --owner=0 --group=0 .
(cd "$out" && sha256sum "kidclock-app-$v.tar.gz" > "kidclock-app-$v.tar.gz.sha256")
echo "$out/kidclock-app-$v.tar.gz"
