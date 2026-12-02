#!/usr/bin/env bash
set -Eeuo pipefail

[[ $(id -u) == 0 && $# == 4 && $1 =~ ^[0-9a-f]{64}$ && $2 == --under-deploy-lock &&
   $3 =~ ^[1-9][0-9]*$ && $4 =~ ^[1-9][0-9]*$ ]] || {
  printf 'Production backup must run inside the installed deployment command.\n' >&2
  exit 2
}

production_home=$(jq -er '.environments.production.home | select(startswith("/"))' /etc/mushroom/installation.json)
app_pg_major=$(jq -er '.environments.production.pgMajor // 16 | tostring | select(test("^[0-9]{2}$"))' /etc/mushroom/installation.json)
state="$production_home/mushroom/production/state"
[[ -f $state/recovery-lock-compatible && -f $state/deploy.lock && ! -L $state/deploy.lock ]] || {
  printf 'The Production deployment lock is missing.\n' >&2
  exit 1
}
[[ /proc/$$/fd/9 -ef $state/deploy.lock ]] && flock -n 9 || {
  printf 'Production deployment lock was not inherited.\n' >&2; exit 1;
}
[[ ! -e $state/migration-in-progress && ! -e $state/database-maintenance ]] || {
  printf 'Resolve the interrupted database operation first.\n' >&2
  exit 1
}

receipt_dir=/var/lib/mushroom-release
[[ ! -L $receipt_dir ]] || exit 1
install -d -o root -g root -m 755 "$receipt_dir"
umask 077
temp=$(mktemp "$receipt_dir/production-backup.XXXXXX")
trap 'rm -f -- "$temp"' EXIT

archives=()
for service in app chat; do
  pg_major=16
  [[ $service != app ]] || pg_major=$app_pg_major
  output=$(/usr/local/sbin/mushroom backup --environment production --service "$service")
  archive=$(sed -nE 's|^Encrypted logical backup: (/var/backups/mushroom/production/(chat/)?[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}\.dump\.age)\. Keep a separate copy of the age key\.$|\1|p' <<<"$output")
  [[ -f $archive && ! -L $archive && -s $archive ]] || { printf 'Missing %s backup archive\n' "$service" >&2; exit 1; }
  case "$service:$archive" in
    app:/var/backups/mushroom/production/*.dump.age) [[ ${archive%/*} == /var/backups/mushroom/production ]] ;;
    chat:/var/backups/mushroom/production/chat/*.dump.age) [[ ${archive%/*} == /var/backups/mushroom/production/chat ]] ;;
    *) exit 1 ;;
  esac
  # Authenticate the whole encrypted stream and check that PostgreSQL recognizes the archive.
  age --decrypt -i /etc/mushroom/backup-keys/production.key "$archive" \
    | docker run --rm -i --network none "postgres:$pg_major-alpine" pg_restore --file=/dev/null
  archives+=("$archive")
done

jq -n --arg hash "$1" --arg root "$production_home/mushroom/production" --argjson time "$(date +%s)" \
  --arg release "$3" --arg approval "$4" --arg app "${archives[0]}" --arg chat "${archives[1]}" \
  '{manifestSha256: $hash, environmentRoot: $root, verifiedAt: $time, releaseRunId: $release,
    approvalRunId: $approval, archives: {app:$app, chat:$chat}}' >"$temp"
chmod 644 "$temp"
mv -f -- "$temp" "$receipt_dir/production-backup.json"
printf 'Verified encrypted backups for both Production databases.\n'
