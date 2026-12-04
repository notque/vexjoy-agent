#!/bin/sh
# Cross-compile and vet vexgate for every supported target. Builds to a temp dir; prints one line
# per target and exits non-zero if any target fails. Usage: sh hooks/gate/tools/crossbuild.sh
set -u
cd "$(dirname "$0")/.." || exit 1
go=${GO:-go}
out=$(mktemp -d) || exit 1
trap 'rm -rf "$out"' EXIT
rc=0
for os in linux darwin windows; do
    for arch in amd64 arm64; do
        if GOOS=$os GOARCH=$arch CGO_ENABLED=0 "$go" vet . &&
            GOOS=$os GOARCH=$arch CGO_ENABLED=0 "$go" build -trimpath -o "$out/vexgate-$os-$arch" .; then
            printf 'ok   %s/%s %s bytes\n' "$os" "$arch" "$(wc -c <"$out/vexgate-$os-$arch" | tr -d ' ')"
        else
            printf 'FAIL %s/%s\n' "$os" "$arch"
            rc=1
        fi
    done
done
exit "$rc"
