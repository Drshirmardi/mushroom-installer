#!/bin/bash
set -Eeuo pipefail

# Run once from a reviewed checkout or bundle as a VPS administrator.
[[ $(id -u) == 0 && ( $# == 1 || $# == 2 ) ]] || {
  printf 'Usage: sudo bash install-production-command.sh <deploy-public-key> [readiness-public-key]\n' >&2
  exit 2
}
read_key() {
  local key
  [[ -f $1 && ! -L $1 && $(wc -l <"$1") == 1 ]] || return 2
  IFS= read -r key <"$1"
  [[ $key =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+(\ [A-Za-z0-9_.@-]+)?$ ]] || return 2
  printf '%s\n' "$key" | ssh-keygen -l -f /dev/stdin >/dev/null || return 2
  printf '%s\n' "$key"
}
deploy_key=$(read_key "$1")
readiness_key=''
if [[ $# == 2 ]]; then
  readiness_key=$(read_key "$2")
  [[ $(awk '{print $2}' <<<"$deploy_key") != "$(awk '{print $2}' <<<"$readiness_key")" ]] || {
    printf 'Production deploy and readiness need different SSH keys.\n' >&2; exit 2;
  }
elif [[ -f /var/lib/mushroom-prod-ready/.ssh/authorized_keys ]]; then
  # A deploy-only upgrade must also preserve separation from an already installed readiness key.
  if awk -v blob="$(awk '{print $2}' <<<"$deploy_key")" '
      { for (i = 1; i < NF; i++) if ($i == "ssh-ed25519" && $(i+1) == blob) found=1 }
      END { exit !found }
    ' /var/lib/mushroom-prod-ready/.ssh/authorized_keys; then
    printf 'Production deploy and readiness need different SSH keys.\n' >&2
    exit 2
  fi
fi
command -v visudo >/dev/null
[[ -x /usr/local/sbin/mushroom && -f /etc/mushroom/installation.json ]]

source_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
target=/usr/local/libexec/mushroom-production
prepare_account() {
  local account=$1
  local account_home="/var/lib/$account" directory
  if ! id "$account" >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$account_home" --shell /bin/sh "$account"
  fi
  [[ $(id -u "$account") != 0 && $(id -g "$account") != 0 &&
     $(id -G "$account") == $(id -g "$account") &&
     $(getent passwd "$account" | cut -d: -f6-7) == "$account_home:/bin/sh" &&
     $(id -Gn "$account") == "$account" ]] || {
    printf 'Production SSH account has unexpected access.\n' >&2; exit 1;
  }
  passwd -l "$account" >/dev/null
  for directory in "$account_home" "$account_home/.ssh"; do
    [[ ! -L $directory ]]
    install -d -o root -g root -m 755 "$directory"
  done
}

install_account() (
  local account=$1 key=$2 entry_arg=$3 sudo_args=$4
  local account_home="/var/lib/$account" sudo_rule key_file
  sudo_rule=$(mktemp "/etc/sudoers.d/.$account.XXXXXX")
  key_file=$(mktemp "$account_home/.ssh/.authorized_keys.XXXXXX")
  trap 'rm -f -- "$sudo_rule" "$key_file"' EXIT
  printf '%s ALL=(root) NOPASSWD: %s/production-command.py %s\n' "$account" "$target" "$sudo_args" >"$sudo_rule"
  chmod 440 "$sudo_rule"
  visudo -cf "$sudo_rule"
  printf 'restrict,command="%s/production-ssh-entry.sh%s" %s\n' "$target" "$entry_arg" "$key" >"$key_file"
  chmod 644 "$key_file"
  mv -fT -- "$sudo_rule" "/etc/sudoers.d/$account"
  mv -fT -- "$key_file" "$account_home/.ssh/authorized_keys"
)

[[ ! -L $target ]]
prepare_account mushroom-prod-ci
if [[ -n $readiness_key ]]; then
  prepare_account mushroom-prod-ready
fi

install -d -o root -g root -m 755 "$target"
install -o root -g root -m 755 "$source_root/deploy/vps/production-command.py" "$target/"
install -o root -g root -m 755 "$source_root/deploy/vps/production-ssh-entry.sh" "$target/"
install -o root -g root -m 700 "$source_root/deploy/vps/prepare-production-release-backup.sh" "$target/"
install -o root -g root -m 700 "$source_root/deploy/vps/deploy-release.sh" "$target/"
install -o root -g root -m 600 "$source_root/compose.production.example.yaml" "$target/compose.yaml"
install -o root -g root -m 600 "$source_root/scripts/release-database.mjs" "$target/"

install_account mushroom-prod-ci "$deploy_key" '' '""'
if [[ -n $readiness_key ]]; then
  install_account mushroom-prod-ready "$readiness_key" ' readiness' '--readiness'
fi
printf 'Production command installed. Verify restricted SSH and retire the legacy Actions key before enabling it in GitHub.\n'
