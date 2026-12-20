#!/bin/sh
# Optional public-source staging. Offline builds can instead use a previously staged context.
set -eu
test "$#" = 1 || { echo "Usage: sh stage.sh NEW_CONTEXT_DIRECTORY" >&2; exit 2; }
umask 077
mkdir "$1"
mkdir "$1/inputs"
cp "$(dirname "$0")/Dockerfile" "$(dirname "$0")/SHA256SUMS" "$1/"
cd "$1"
while read -r checksum file; do
    case "$file" in
        inputs/pgvector.tar.gz) url='https://codeload.github.com/pgvector/pgvector/tar.gz/cab9da72c04353f143bb06b42ab70a403daac64a' ;;
        inputs/*.apk) url="https://dl-cdn.alpinelinux.org/alpine/v3.25/main/x86_64/${file#inputs/}" ;;
        *) exit 1 ;;
    esac
    curl -q --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-time 180 --retry 2 -o "$file" "$url"
done < SHA256SUMS
if command -v sha256sum >/dev/null; then
    sha256sum -c SHA256SUMS
else
    shasum -a 256 -c SHA256SUMS
fi
