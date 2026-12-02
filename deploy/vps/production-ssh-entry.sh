#!/bin/sh
set -eu
case "$#:${1:-}:${SSH_ORIGINAL_COMMAND:-}" in
  0::mushroom-production)
    exec /usr/bin/sudo -n /usr/local/libexec/mushroom-production/production-command.py ;;
  1:readiness:mushroom-production-readiness)
    exec /usr/bin/sudo -n /usr/local/libexec/mushroom-production/production-command.py --readiness ;;
  *)
    exit 126 ;;
esac
