#!/usr/bin/env bash
# Rehearse platform prerequisites in a fresh container without a host Docker socket.
set -Eeuo pipefail
[[ -f /.dockerenv && ! -e /etc/mushroom && ! -S /var/run/docker.sock ]] || {
  echo 'Requires a fresh disposable container without a host Docker socket.' >&2; exit 1;
}
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo"
export DEBIAN_FRONTEND=noninteractive
printf '#!/bin/sh\nexit 101\n' >/usr/sbin/policy-rc.d
chmod 755 /usr/sbin/policy-rc.d
apt-get update -qq
apt-get install -y --no-install-recommends python3
PYTHONPATH="$repo/installation" python3 -B - <<'PY'
import manager
from pathlib import Path

run = manager.run
def install_in_container(args, **kwargs):
    if args[0] == 'systemctl':
        assert args in (
            ['systemctl', 'enable', '--now', 'docker', 'ssh'],
            ['systemctl', 'restart', 'docker'],
        ), args
        return ''
    return run(args, **kwargs)

manager.run = install_in_container
manager.install_packages()
assert f'Suites: {manager.ubuntu_suite()}\n' in Path('/etc/apt/sources.list.d/docker.sources').read_text()
PY
apt-get install -y --no-install-recommends age rclone
docker --version
docker compose version
mkdir -p /run/sshd
/usr/sbin/sshd -t
/usr/sbin/sshd -T | awk '$1 == "port" && $2 == 22 { found=1 } END { exit !found }'
ufw --dry-run allow 22/tcp >/dev/null
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
python3 -B -m unittest discover -s installation -p 'test_*.py'
python3 -B scripts/check-shared-assets.py
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
age-keygen -o "$scratch/identity" >/dev/null
age-keygen -y "$scratch/identity" >"$scratch/recipients"
printf 'isolated-backup-fixture\n' >"$scratch/plain"
age -R "$scratch/recipients" -o "$scratch/backup.age" "$scratch/plain"
age -d -i "$scratch/identity" "$scratch/backup.age" | cmp - "$scratch/plain"
rclone version
. /etc/os-release
if [[ $VERSION_ID == 26.04 ]]; then
  apt-get install -y --no-remove --no-install-recommends sudo-rs
fi
install -d -m 700 /etc/mushroom
printf '{"environments":{}}\n' >/etc/mushroom/installation.json
PYTHONPATH="$repo/installation" python3 -B - <<'PY'
import manager

manager.persist_bundle()
manager.install_production_command()
manager.install_production_command()
PY
[[ $(id -Gn mushroom-prod-ci) == mushroom-prod-ci ]]
test "$(stat -c '%U:%a' /usr/local/libexec/mushroom-production/deploy-release.sh)" = 'root:700'
test "$(stat -c '%U:%a' /var/lib/mushroom-prod-ci/.ssh/authorized_keys)" = 'root:644'
printf '[127.0.0.1]:22222 %s\n' "$(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)" >"$scratch/known_hosts"
/usr/sbin/sshd -o ListenAddress=127.0.0.1 -o PasswordAuthentication=no -p 22222
ssh_options=(-p 22222 -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes
  -o "UserKnownHostsFile=$scratch/known_hosts" -i /etc/mushroom/github/mushroom-prod-ci/id_ed25519)
ssh "${ssh_options[@]}" mushroom-prod-ci@127.0.0.1 /bin/sh || shell_status=$?
[[ ${shell_status:-0} == 126 ]]
ssh "${ssh_options[@]}" mushroom-prod-ci@127.0.0.1 'docker version' || docker_status=$?
[[ ${docker_status:-0} == 126 ]]
ssh "${ssh_options[@]}" -s mushroom-prod-ci@127.0.0.1 sftp || sftp_status=$?
[[ ${sftp_status:-0} == 126 ]]
reply=$(printf '{}' | ssh "${ssh_options[@]}" mushroom-prod-ci@127.0.0.1 mushroom-production 2>&1) || broker_status=$?
[[ ${broker_status:-0} == 1 && $reply == *'Production request refused:'* ]]
echo 'Production SSH: shell, Docker and SFTP denied; approved command reached input validation.'
echo 'Package and userspace validation passed. Host systemd, firewall activation and TLS need a VM or host rehearsal.'
