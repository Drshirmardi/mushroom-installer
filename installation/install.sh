#!/usr/bin/env bash
set -Eeuo pipefail
if [[ $(id -u) -ne 0 ]]; then
  printf 'Run with sudo: sudo bash installation/install.sh\n' >&2
  exit 1
fi
. /etc/os-release
case "${ID:-}:${VERSION_ID:-}:${VERSION_CODENAME:-}:$(uname -m)" in
  ubuntu:24.04:noble:x86_64|ubuntu:26.04:resolute:x86_64) ;;
  *) printf 'Supported hosts: Ubuntu Server 24.04 and 26.04 LTS on amd64. No changes made.\n' >&2; exit 1 ;;
esac
if ! command -v python3 >/dev/null; then
  apt-get update
  apt-get install -y --no-install-recommends python3
fi
exec python3 -X utf8 "$(dirname -- "${BASH_SOURCE[0]}")/manager.py" "${@:-install}"
