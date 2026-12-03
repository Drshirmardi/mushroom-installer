#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage:
  deploy-release.sh deploy <staging|production-sim|production> <manifest.json> <compose.yaml> <registry-user> <incoming-dir> <consent-policy.json>
  deploy-release.sh rollback <staging|production-sim|production> - <compose.yaml> <registry-user> <incoming-dir> -

The ephemeral registry token is read from stdin. MUSHROOM_ROOT defaults to $HOME/mushroom.
EOF
}

die() {
  printf 'deployment error: %s\n' "$*" >&2
  exit 1
}

[[ $# -eq 7 ]] || { usage >&2; exit 2; }

action=$1
environment=$2
manifest_path=$3
compose_source=$4
registry_user=$5
incoming_dir=$6
consent_policy_source=$7

if [[ $incoming_dir != /* ]]; then
  incoming_dir="$HOME/$incoming_dir"
fi

[[ $action == deploy || $action == rollback ]] || die "action must be deploy or rollback"
[[ $environment == staging || $environment == production-sim || $environment == production ]] || die "unsupported environment"
broker=false
if [[ $(id -u) == 0 ]]; then
  [[ $environment == production && ${MUSHROOM_PRODUCTION_BROKER:-} == 1 ]] || die "root deployment requires the installed Production command"
  broker=true
  [[ ${MUSHROOM_RUNTIME_UID:-} =~ ^[1-9][0-9]*$ && ${MUSHROOM_RUNTIME_GID:-} =~ ^[1-9][0-9]*$ ]] \
    || die "invalid Production runtime owner"
fi
[[ $registry_user =~ ^[A-Za-z0-9_.-]+$ || $registry_user =~ ^[A-Za-z0-9_.-]+\[bot\]$ ]] \
  || die "invalid registry user"

for command in docker jq curl flock; do
  command -v "$command" >/dev/null 2>&1 || die "$command is required"
done
docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is required"

base_root=${MUSHROOM_ROOT:-"$HOME/mushroom"}
environment_root="$base_root/$environment"
runtime_env="$environment_root/runtime.env"
state_root="$environment_root/state"
releases_root="$environment_root/releases"
lock_dir="$environment_root/.deploy.lock"
docker_config=''

cleanup() {
  if [[ -n $docker_config && -d $docker_config ]]; then
    rm -rf -- "$docker_config"
  fi
  if [[ $incoming_dir == "$HOME/.mushroom-incoming/"* ]]; then
    rm -rf -- "$incoming_dir"
  fi
}
trap cleanup EXIT

mkdir -p -- "$environment_root" "$state_root" "$releases_root"
[[ ! -e $lock_dir ]] || die "a deployment using the older lock is active for $environment"
exec 9>"$state_root/deploy.lock"
flock -n 9 || die "another deployment or database recovery is active for $environment"
[[ ! -f $state_root/database-maintenance ]] || die "resume the interrupted database recovery before deployment"
[[ ! -f $state_root/migration-in-progress ]] || die "an interrupted migration requires database recovery review"
touch "$state_root/recovery-lock-compatible"
[[ -f $runtime_env ]] || die "$runtime_env is missing"
[[ -f $environment_root/communications.compose.yaml ]] || die 'communications.compose.yaml is required; see deploy/mirotalk/README.md'
[[ -f $compose_source ]] || die "versioned compose file is missing"
if [[ $action == deploy ]]; then
  [[ -f $consent_policy_source ]] || die "environment-approved consent policy is missing"
fi

env_value() {
  local key=$1
  local value
  value=$(sed -n "s/^${key}=//p" "$runtime_env" | tail -n 1)
  [[ -n $value ]] || die "$key is missing from runtime.env"
  printf '%s' "$value"
}

expected_project="mushroom-${environment}"
[[ $(env_value MUSHROOM_ENVIRONMENT) == "$environment" ]] || die "runtime environment boundary mismatch"
[[ $(env_value COMPOSE_PROJECT_NAME) == "$expected_project" ]] || die "Compose project boundary mismatch"
[[ $(env_value MUSHROOM_ENV_ROOT) == "$environment_root" ]] || die "environment root boundary mismatch"

managed_postgres=false
postgres_overlay="$environment_root/postgres.compose.yaml"
if [[ $environment != production || -f $postgres_overlay ]]; then
  managed_postgres=true
  case $(env_value POSTGRES_DB) in
    *"${environment//-/_}"*) ;;
    *) die "database name does not identify $environment" ;;
  esac
fi

for other_environment in dev staging production-sim production; do
  [[ $environment != "$other_environment" ]] || continue
  other_runtime_env="$base_root/$other_environment/runtime.env"
  [[ -f $other_runtime_env ]] || continue
  for key in COMPOSE_PROJECT_NAME MUSHROOM_ENV_ROOT API_PORT WEB_PORT APP_PORT DASHBOARD_PORT \
    PUBLIC_API_URL PUBLIC_WEB_URL PUBLIC_APP_URL PUBLIC_DASHBOARD_URL; do
    current_value=$(env_value "$key")
    other_value=$(sed -n "s/^${key}=//p" "$other_runtime_env" | tail -n 1)
    [[ -z $other_value || $current_value != "$other_value" ]] || die "$key crosses environment boundaries"
  done
  if [[ $environment != production && $other_environment != production ]]; then
    for key in POSTGRES_DB POSTGRES_USER; do
      current_value=$(env_value "$key")
      other_value=$(sed -n "s/^${key}=//p" "$other_runtime_env" | tail -n 1)
      [[ -z $other_value || $current_value != "$other_value" ]] || die "$key crosses database environment boundaries"
    done
  fi
done

required_secrets=(database_url jwt_access_secret refresh_token_pepper \
  otp_pepper sms_credential_encryption_key \
  payment_credential_encryption_key
)
if [[ $managed_postgres == true ]]; then required_secrets+=(postgres_password); fi
for secret in "${required_secrets[@]}"; do
  [[ -s "$environment_root/secrets/$secret" ]] || die "required secret file is missing: $secret"
done
for secret in sms_credential_decryption_keys payment_credential_decryption_keys; do
  [[ -f "$environment_root/secrets/$secret" ]] || die "keyring file is missing: $secret"
done

validate_manifest() {
  local file=$1
  [[ -f $file ]] || die "release manifest is missing"
  jq -e '
    .schemaVersion == 1 and
    (.sourceSha | test("^[0-9a-f]{40}$")) and
    (.ciRunId | test("^[0-9]+$")) and
    (.releaseRunId | test("^[0-9]+$")) and
    ((.images | keys | sort) == ["api", "app", "dashboard", "web"]) and
    (.images.api | test("^ghcr\\.io/[a-z0-9._-]+/mushroom-api@sha256:[0-9a-f]{64}$")) and
    (.images.web | test("^ghcr\\.io/[a-z0-9._-]+/mushroom-web@sha256:[0-9a-f]{64}$")) and
    (.images.app | test("^ghcr\\.io/[a-z0-9._-]+/mushroom-app@sha256:[0-9a-f]{64}$")) and
    (.images.dashboard | test("^ghcr\\.io/[a-z0-9._-]+/mushroom-dashboard@sha256:[0-9a-f]{64}$"))
  ' "$file" >/dev/null || die "release manifest failed immutable-reference validation"
}

release_env_from_manifest() {
  local manifest=$1
  local destination=$2
  if grep -Eq '^(API|WEB|APP|DASHBOARD)_IMAGE=' "$runtime_env"; then
    die "runtime.env must not override release image references"
  fi
  if grep -Eq '^GA4_API_SECRET_PATH=' "$runtime_env"; then
    die "runtime.env must not override the release-scoped GA4 secret path"
  fi
  # Container secret-file paths are release-owned, never inherited from mutable runtime.env.
  grep -Ev '^GA4_API_SECRET_FILE=' "$runtime_env" >"$destination"
  {
    printf '\nAPI_IMAGE=%s\n' "$(jq -r '.images.api' "$manifest")"
    printf 'WEB_IMAGE=%s\n' "$(jq -r '.images.web' "$manifest")"
    printf 'APP_IMAGE=%s\n' "$(jq -r '.images.app' "$manifest")"
    printf 'DASHBOARD_IMAGE=%s\n' "$(jq -r '.images.dashboard' "$manifest")"
  } >>"$destination"
  chmod 600 "$destination"
}

compose_for() {
  local release_dir=$1
  local network_args=()
  local postgres_args=()
  local media_args=()
  local analytics_args=()
  [[ $environment != production || $managed_postgres != true ]] || postgres_args=(--file "$postgres_overlay")
  [[ ! -f $environment_root/network.yaml ]] || network_args=(--file "$environment_root/network.yaml")
  [[ ! -f $release_dir/product-media.compose.yaml ]] || media_args=(--file "$release_dir/product-media.compose.yaml")
  [[ ! -f $release_dir/analytics.compose.yaml ]] || analytics_args=(--file "$release_dir/analytics.compose.yaml")
  docker compose \
    --project-name "$expected_project" \
    --env-file "$release_dir/release.env" \
    --file "$release_dir/compose.yaml" \
    --file "$environment_root/communications.compose.yaml" \
    "${postgres_args[@]}" \
    "${network_args[@]}" \
    "${media_args[@]}" \
    "${analytics_args[@]}" \
    "${@:2}"
}

prepare_product_media() {
  local release_dir=$1
  local mode secret
  mode=$(sed -n 's/^PRODUCT_MEDIA_STORAGE_MODE=//p' "$release_dir/release.env" | tail -n 1)
  case "${mode:-disabled}" in
    disabled) return ;;
    arvancloud) ;;
    *) die 'unsupported release media mode; use disabled or arvancloud' ;;
  esac
  for secret in arvan_access_key_id arvan_secret_access_key; do
    [[ -f "$environment_root/secrets/$secret" && ! -L "$environment_root/secrets/$secret" && -s "$environment_root/secrets/$secret" ]] \
      || die "Arvan media needs a private regular file: secrets/$secret"
  done
  cat >"$release_dir/product-media.compose.yaml" <<'YAML'
services:
  api:
    environment:
      ARVAN_ACCESS_KEY_ID_FILE: /run/secrets/arvan_access_key_id
      ARVAN_SECRET_ACCESS_KEY_FILE: /run/secrets/arvan_secret_access_key
    secrets: [arvan_access_key_id, arvan_secret_access_key]
secrets:
  arvan_access_key_id:
    file: "${MUSHROOM_ENV_ROOT:?set the environment root}/secrets/arvan_access_key_id"
  arvan_secret_access_key:
    file: "${MUSHROOM_ENV_ROOT:?set the environment root}/secrets/arvan_secret_access_key"
YAML
}

prepare_analytics() {
  local release_dir=$1
  local enabled consent measurement secret_source
  enabled=$(sed -n 's/^ANALYTICS_SERVER_ENABLED=//p' "$release_dir/release.env" | tail -n 1)
  case "${enabled:-false}" in
    false) return ;;
    true) ;;
    *) die 'ANALYTICS_SERVER_ENABLED must be true or false' ;;
  esac
  consent=$(sed -n 's/^PUBLIC_ANALYTICS_CONSENT=//p' "$release_dir/release.env" | tail -n 1)
  measurement=$(sed -n 's/^PUBLIC_GA4_MEASUREMENT_ID=//p' "$release_dir/release.env" | tail -n 1)
  [[ $consent == granted ]] || die 'GA4 server delivery requires PUBLIC_ANALYTICS_CONSENT=granted'
  [[ $measurement =~ ^G-[A-Z0-9]{1,62}$ ]] || die 'GA4 server delivery requires a valid PUBLIC_GA4_MEASUREMENT_ID'
  secret_source="$environment_root/secrets/ga4_api_secret"
  [[ -f $secret_source && ! -L $secret_source && -s $secret_source ]] \
    || die 'GA4 server delivery needs a nonempty private regular file: secrets/ga4_api_secret'
  [[ $(stat -c '%a' "$secret_source") == 600 && $(stat -c '%u' "$secret_source") == "$(id -u)" ]] \
    || die 'GA4 API secret must be owned by the deployment user with mode 0600'
  install -m 600 -- "$secret_source" "$release_dir/ga4_api_secret"
  printf 'GA4_API_SECRET_PATH=%s\n' "$release_dir/ga4_api_secret" >>"$release_dir/release.env"
  cat >"$release_dir/analytics.compose.yaml" <<'YAML'
services:
  api:
    environment:
      GA4_API_SECRET_FILE: /run/secrets/ga4_api_secret
    secrets: [ga4_api_secret]
secrets:
  ga4_api_secret:
    file: "${GA4_API_SECRET_PATH:?set the release-scoped GA4 secret path}"
YAML
}

registry_token=$(cat)
if [[ $broker == true ]]; then
  approved_requests="$state_root/approved-requests"
  install -d -m 700 "$approved_requests"
  mkdir -- "$approved_requests/${MUSHROOM_APPROVED_RUN_ID:?}" || die 'Production run has already been used'
fi
github_api() {
  if [[ $broker == true ]]; then
    printf 'Authorization: Bearer %s\n' "$registry_token" |
      curl --disable --fail --silent --show-error --max-time 15 --header @- "$1"
  else
    curl --fail --silent --show-error --max-time 15 "$1"
  fi
}
verify_approved_request_is_current() {
  local api="https://api.github.com/repos/$MUSHROOM_GITHUB_REPOSITORY"
  [[ $(github_api "$api/git/ref/heads/main" | jq -er '.object.sha') == "${MUSHROOM_APPROVED_SHA:?}" ]] \
    || die "the approved main revision is no longer current"
  github_api "$api/actions/runs/$MUSHROOM_APPROVED_RUN_ID" |
    jq -e '.run_attempt == 1 and .status == "in_progress"' >/dev/null \
    || die "the approved Production run is no longer active"
}
if [[ $broker == true ]]; then verify_approved_request_is_current; fi
registry_login() {
  [[ -n $registry_token ]] || die "ephemeral GHCR token was not supplied"
  docker_config=$(mktemp -d)
  export DOCKER_CONFIG="$docker_config"
  printf '%s' "$registry_token" | docker login ghcr.io --username "$registry_user" --password-stdin >/dev/null
}

registry_logout() {
  docker logout ghcr.io >/dev/null 2>&1 || true
  unset DOCKER_CONFIG
  rm -rf -- "$docker_config"
  docker_config=''
}

registry_pull() {
  local release_dir=$1
  registry_login
  compose_for "$release_dir" config --quiet
  compose_for "$release_dir" pull
  registry_logout
}

prepare_secret_permissions() {
  local release_dir=$1
  local api_image host_uid permission_script
  local analytics_mount=()
  api_image=$(sed -n 's/^API_IMAGE=//p' "$release_dir/release.env" | tail -n 1)
  [[ $api_image == ghcr.io/*@sha256:* ]] || die "release API image is not an immutable GHCR reference"
  host_uid=${MUSHROOM_RUNTIME_UID:-$(id -u)}
  if [[ $broker == true ]]; then
    local name path
    local files=("${required_secrets[@]}" sms_credential_decryption_keys payment_credential_decryption_keys)
    if [[ -f $release_dir/product-media.compose.yaml ]]; then files+=(arvan_access_key_id arvan_secret_access_key); fi
    for name in "${files[@]}"; do
      path="$environment_root/secrets/$name"
      [[ -f $path && ! -L $path ]] || die 'Invalid installed Production secret file'
      chown "$host_uid:65532" "$path"
      chmod 640 "$path"
    done
    if [[ -f $release_dir/analytics.compose.yaml ]]; then
      chown "$host_uid:65532" "$release_dir/ga4_api_secret"
      chmod 640 "$release_dir/ga4_api_secret"
    fi
    return
  fi
  permission_script=$(cat <<'NODE'
const { chmodSync, chownSync, lstatSync } = require('node:fs');
const ownerUid = Number.parseInt(process.env.SECRET_OWNER_UID, 10);
if (!Number.isSafeInteger(ownerUid) || ownerUid < 1) throw new Error('SECRET_OWNER_UID is invalid');
for (const name of [
  'database_url',
  'jwt_access_secret',
  'refresh_token_pepper',
  'otp_pepper',
  'sms_credential_encryption_key',
  'sms_credential_decryption_keys',
  'payment_credential_encryption_key',
  'payment_credential_decryption_keys',
  ...(process.env.PREPARE_POSTGRES_SECRET === 'true' ? ['postgres_password'] : []),
  ...(process.env.PREPARE_ARVAN_SECRETS === 'true' ? ['arvan_access_key_id', 'arvan_secret_access_key'] : []),
]) {
  const path = `/run/secrets/${name}`;
  if (name.startsWith('arvan_')) {
    const file = lstatSync(path);
    if (!file.isFile() || file.size === 0) throw new Error(`Invalid Arvan secret file: ${name}`);
  }
  chownSync(path, ownerUid, 65532);
  chmodSync(path, 0o640);
}
if (process.env.PREPARE_GA4_SECRET === 'true') {
  const path = '/run/ga4_api_secret';
  const file = lstatSync(path);
  if (!file.isFile() || file.size === 0) throw new Error('Invalid GA4 API secret file');
  chownSync(path, ownerUid, 65532);
  chmodSync(path, 0o640);
}
NODE
)

  if [[ -f $release_dir/analytics.compose.yaml ]]; then
    analytics_mount=(--mount "type=bind,src=$release_dir/ga4_api_secret,dst=/run/ga4_api_secret")
  fi

  # Compose file secrets are bind mounts and retain host ownership. Keep the deployment user as owner while granting
  # only the accepted Distroless runtime group read access; never make secret files world-readable.
  docker run --rm \
    --user 0:0 \
    --network none \
    --read-only \
    --security-opt no-new-privileges \
    --cap-drop ALL \
    --cap-add CHOWN \
    --cap-add FOWNER \
    --cap-add DAC_OVERRIDE \
    --env "SECRET_OWNER_UID=$host_uid" \
    --env "PREPARE_POSTGRES_SECRET=$managed_postgres" \
    --env "PREPARE_ARVAN_SECRETS=$(if [[ -f $release_dir/product-media.compose.yaml ]]; then printf true; else printf false; fi)" \
    --env "PREPARE_GA4_SECRET=$(if [[ -f $release_dir/analytics.compose.yaml ]]; then printf true; else printf false; fi)" \
    --mount "type=bind,src=$environment_root/secrets,dst=/run/secrets" \
    "${analytics_mount[@]}" \
    --entrypoint /nodejs/bin/node \
    "$api_image" \
    -e "$permission_script"
}

probe_url() {
  local url=$1
  local attempt
  for attempt in {1..30}; do
    if curl --fail --silent --show-error --max-time 5 "$url" >/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}

verify_release() {
  local api_binding web_binding app_binding dashboard_binding
  api_binding=$(env_value API_PORT)
  web_binding=$(env_value WEB_PORT)
  app_binding=$(env_value APP_PORT)
  dashboard_binding=$(env_value DASHBOARD_PORT)
  [[ $api_binding == 127.0.0.1:* && $web_binding == 127.0.0.1:* && $app_binding == 127.0.0.1:* && $dashboard_binding == 127.0.0.1:* ]] || {
    printf 'all rehearsal service bindings must use 127.0.0.1\n' >&2
    return 1
  }
  probe_url "http://$api_binding/v1/health/live" \
    && probe_url "http://$api_binding/v1/health/ready" \
    && probe_url "http://$web_binding/" \
    && probe_url "http://$app_binding/" \
    && probe_url "http://$dashboard_binding/"
}

verify_staging_is_current() {
  local released release_started recent_rollbacks runs
  released=$(github_api "$github_repo/actions/runs/$release_run_id")
  release_started=$(jq -er '.created_at' <<<"$released")
  recent_rollbacks=$(github_api \
    "$github_repo/actions/workflows/rollback.yml/runs?created=%3E%3D$release_started&per_page=1")
  jq -e '.total_count == 0' <<<"$recent_rollbacks" >/dev/null \
    || die "a staging or rehearsal rollback request superseded the staging evidence"
  if [[ $broker == true ]]; then
    jq -e --arg attempt "${MUSHROOM_RELEASE_ATTEMPT:?}" \
      '.status == "completed" and .conclusion == "success" and (.run_attempt | tostring) == $attempt' \
      <<<"$released" >/dev/null || die "the approved Staging attempt is no longer current"
    runs=$(github_api "$github_repo/actions/workflows/release.yml/runs?branch=main&event=workflow_run&head_sha=$source_sha&per_page=100")
    jq -e --arg run "$release_run_id" --argjson approved "$released" '
      (.workflow_runs | type) == "array" and .total_count == (.workflow_runs | length) and
      any(.workflow_runs[]; (.id | tostring) == $run and .run_attempt == $approved.run_attempt and
        .status == "completed" and .conclusion == "success") and
      all(.workflow_runs[]; (.id | tostring) == $run or
        (.run_number < $approved.run_number and .status == "completed" and .updated_at < $approved.updated_at))
    ' <<<"$runs" >/dev/null \
      || die "a newer release superseded the staging evidence"
  fi
}

activate_release() {
  local release_dir=$1 service image container expected actual
  compose_for "$release_dir" up -d --remove-orphans --wait --wait-timeout 180 || return 1
  verify_release || return 1
  if [[ -n ${MUSHROOM_GITHUB_REPOSITORY:-} ]]; then
    for service in api web app dashboard; do
      image=$(jq -er --arg service "$service" '.images[$service]' "$release_dir/release-manifest.json") || return 1
      container=$(compose_for "$release_dir" ps -q "$service") || return 1
      expected=$(docker image inspect "$image" --format '{{.Id}}') || return 1
      actual=$(docker inspect "$container" --format '{{.Image}}') || return 1
      [[ $expected =~ ^sha256:[0-9a-f]{64}$ && $actual == "$expected" ]] || return 1
    done
  fi
}

write_state() {
  local new_current=$1
  local old_current=${2:-}
  printf '%s\n' "$new_current" >"$state_root/current.tmp"
  mv -f -- "$state_root/current.tmp" "$state_root/current"
  if [[ -n $old_current && $old_current != "$new_current" ]]; then
    printf '%s\n' "$old_current" >"$state_root/previous.tmp"
    mv -f -- "$state_root/previous.tmp" "$state_root/previous"
  fi
}

current_release=''
[[ ! -f $state_root/current ]] || current_release=$(<"$state_root/current")

migration_fingerprint() {
  local image
  image=$(jq -er '.images.api' "$1/release-manifest.json")
  docker run --rm --network none --read-only --entrypoint /nodejs/bin/node "$image" -e '
    const fs = require("node:fs");
    const hash = require("node:crypto").createHash("sha256");
    for (const file of ["prisma.config.ts", "prisma.chat.config.ts", "prisma/schema.prisma", "prisma/chat/schema.prisma"]) {
      hash.update(file + "\0").update(fs.readFileSync(file)).update("\0");
    }
    for (const root of ["prisma/migrations", "prisma/chat/migrations"]) {
      for (const file of fs.readdirSync(root, { recursive: true }).sort()) {
        if (!file.endsWith("/migration.sql")) continue;
        hash.update(root + "/" + file + "\0").update(fs.readFileSync(root + "/" + file)).update("\0");
      }
    }
    console.log(hash.digest("hex"));
  '
}

same_migrations() {
  local left right
  left=$(migration_fingerprint "$1") || return 1
  right=$(migration_fingerprint "$2") || return 1
  [[ $left =~ ^[0-9a-f]{64}$ && $left == "$right" ]]
}

database_probe="$incoming_dir/release-database.mjs"
if [[ $environment == production ]]; then
  [[ -s $database_probe && ! -L $database_probe ]] || die 'Production database inspector is missing'
  command -v sha256sum >/dev/null || die 'sha256sum is required'
fi

database_image() {
  local image
  image=$(jq -er '.images.api' "$1/release-manifest.json") || return 1
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    registry_login || return 1
    local pull_status=0
    docker pull "$image" >&2 || pull_status=$?
    registry_logout
    [[ $pull_status == 0 ]] || return 1
  fi
  docker run --pull never --rm -i --network none --read-only --entrypoint /nodejs/bin/node \
    "$image" --input-type=module - image <"$database_probe"
}

database_live() {
  compose_for "$1" run --rm --no-deps -T api --input-type=module - live <"$database_probe"
}

database_state_release() {
  local recorded=$current_release
  if [[ -f $state_root/database-release ]]; then
    recorded=$(<"$state_root/database-release")
    [[ $recorded == "$releases_root/"* && -f $recorded/release-manifest.json ]] || return 1
  fi
  printf '%s' "$recorded"
}

same_history() {
  jq -en --argjson left "$1" --argjson right "$2" '$left == $right'
}

receipt_matches() {
  local receipt=$1 previous=$2 candidate=$3 before=$4 after=$5 manifest_hash
  [[ -f $receipt && ! -L $receipt ]] || return 1
  manifest_hash=$(sha256sum -- "$candidate/release-manifest.json") || return 1
  jq -e --arg hash "${manifest_hash%% *}" \
    --arg previous "$(jq -er '.images.api' "$previous/release-manifest.json")" \
    --arg candidate "$(jq -er '.images.api' "$candidate/release-manifest.json")" \
    --argjson before "$before" --argjson after "$after" '
      .version == 1 and .manifestSha256 == $hash and
      .previousApi == $previous and .candidateApi == $candidate and
      .previousFingerprint == $before.fingerprint and .candidateFingerprint == $after.fingerprint and
      .before == $before.history and .after == $after.history
    ' "$receipt" >/dev/null
}

require_production_backup() {
  local directory=/var/lib/mushroom-release file hash
  file="$directory/production-backup.json"
  [[ -d $directory && ! -L $directory && $(stat -c '%u:%a' -- "$directory") == 0:755 &&
     -f $file && ! -L $file && $(stat -c '%u:%a' -- "$file") == 0:644 ]] \
    || die 'Verified Production backup receipt is missing; use the installer backup procedure'
  hash=$(sha256sum -- "$1/release-manifest.json") || return 1
  jq -e --arg hash "${hash%% *}" --arg root "$environment_root" --argjson now "$(date +%s)" '
    .manifestSha256 == $hash and .environmentRoot == $root and (.verifiedAt | type) == "number" and
    .verifiedAt <= $now and .verifiedAt >= ($now - 86400)
  ' "$file" >/dev/null || die 'Production backup receipt is stale or points to a different release'
  if [[ $broker == true ]]; then
    jq -e --arg release "$release_run_id" --arg approval "$MUSHROOM_APPROVED_RUN_ID" \
      '.releaseRunId == $release and .approvalRunId == $approval' "$file" >/dev/null \
      || die 'Production backup receipt belongs to a different deployment request'
  fi
}

if [[ $action == rollback ]]; then
  if [[ $environment == production && -n ${MUSHROOM_GITHUB_REPOSITORY:-} ]]; then
    [[ ${EXPECTED_CURRENT_SOURCE_SHA:-} =~ ^[0-9a-f]{40}$ && -n $current_release ]] \
      || die "Production rollback requires an expected live source SHA"
    [[ $(jq -er '.sourceSha' "$current_release/release-manifest.json") == "$EXPECTED_CURRENT_SOURCE_SHA" ]] \
      || die "Production changed while rollback was pending"
  fi
  rollback_state="$state_root/previous"
  [[ ! -f $state_root/rollback-target ]] || rollback_state="$state_root/rollback-target"
  [[ -f $rollback_state ]] || die "no previous release is recorded"
  previous_release=$(<"$rollback_state")
  [[ -d $previous_release ]] || die "recorded previous release directory is missing"
  registry_pull "$previous_release"
  schema_release=$current_release
  [[ ! -f $state_root/pending-failed ]] || schema_release=$(<"$state_root/pending-failed")
  prepare_secret_permissions "$previous_release"
  if [[ $environment == production ]]; then
    schema_release=$(database_state_release) || die 'Invalid recorded database release'
    [[ -n $schema_release ]] || die 'The applied database release is unknown'
    database_schema=$(database_image "$schema_release") || die 'Cannot inspect the recorded database release'
    rollback_schema=$(database_image "$previous_release") || die 'Cannot inspect the rollback API'
    live_history=$(database_live "$previous_release") || die 'Cannot inspect the live database history'
    same_history "$live_history" "$(jq -c '.history' <<<"$database_schema")" >/dev/null \
      || die 'The live database does not match the recorded database release'
    if [[ $(jq -er '.fingerprint' <<<"$database_schema") != "$(jq -er '.fingerprint' <<<"$rollback_schema")" ]]; then
      receipt_matches "$schema_release/migration-receipt.json" "$previous_release" "$schema_release" "$rollback_schema" "$database_schema" \
        || die 'Rollback API has no migration compatibility evidence for the live database'
    fi
    # Keep the database release independent of the application pointer, including after rollback.
    printf '%s\n' "$schema_release" >"$state_root/database-release.tmp"
    mv -f -- "$state_root/database-release.tmp" "$state_root/database-release"
  else
    [[ -n $schema_release ]] && same_migrations "$schema_release" "$previous_release" \
      || die 'Application rollback requires matching migration history'
  fi
  activate_release "$previous_release" || die "previous application release did not become healthy"
  if [[ $rollback_state == "$state_root/rollback-target" ]]; then
    rm -f -- "$state_root/rollback-target" "$state_root/pending-failed"
  else
    write_state "$previous_release" "$current_release"
  fi
  printf 'rollback complete: %s -> %s\n' "$current_release" "$previous_release"
  exit 0
fi

validate_manifest "$manifest_path"
source_sha=$(jq -r '.sourceSha' "$manifest_path")
release_run_id=$(jq -r '.releaseRunId' "$manifest_path")
if [[ -n ${MUSHROOM_GITHUB_REPOSITORY:-} ]]; then
  [[ $MUSHROOM_GITHUB_REPOSITORY =~ ^[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]+$ ]] || die 'invalid repository'
  github_repo="https://api.github.com/repos/$MUSHROOM_GITHUB_REPOSITORY"
  current_main=$(github_api "$github_repo/git/ref/heads/main" | jq -er '.object.sha')
  [[ $source_sha == "$current_main" ]] || die "release is no longer the current main commit"
  if [[ $environment == production ]]; then
    verify_staging_is_current
  fi
fi
if [[ $broker == true && -n $current_release &&
      $(jq -er '.sourceSha' "$current_release/release-manifest.json") == "$source_sha" ]]; then
  die "Production already recorded a deployment of $source_sha"
fi
release_dir="$releases_root/${source_sha}-${release_run_id}"
if [[ -e $release_dir ]]; then
  release_dir=$(mktemp -d "${release_dir}-XXXXXX")
else
  mkdir -- "$release_dir"
fi
install -m 600 "$manifest_path" "$release_dir/release-manifest.json"
install -m 600 "$compose_source" "$release_dir/compose.yaml"
install -m 644 "$consent_policy_source" "$release_dir/consent-policy.json"
release_env_from_manifest "$release_dir/release-manifest.json" "$release_dir/release.env"
prepare_product_media "$release_dir"
prepare_analytics "$release_dir"

registry_pull "$release_dir"
prepare_secret_permissions "$release_dir"
if [[ -f $release_dir/product-media.compose.yaml ]]; then
  compose_for "$release_dir" run --rm --no-deps api dist/modules/commerce/media/product-media-smoke.js --confirm-write \
    || die 'Arvan product media preflight failed; inspect the storage operation above and run mushroom setup-storage for this environment'
fi
compose_for "$release_dir" run --rm --no-deps \
  --volume "$release_dir/consent-policy.json:/run/mushroom-consent-policy.json:ro" \
  --env "MUSHROOM_ENVIRONMENT=$environment" \
  --env "CONSENT_POLICY_DOCUMENT_FILE=/run/mushroom-consent-policy.json" \
  api prisma/manage-consent-policy.mjs validate

# The database may start before migration, but application services do not switch until migration succeeds.
if [[ $managed_postgres == true ]]; then
  compose_for "$release_dir" up -d --wait --wait-timeout 90 postgres
fi
compose_for "$release_dir" up -d --wait communications-postgres
migrate=true
if [[ $environment == production ]]; then
  schema_release=$(database_state_release) || die 'Invalid recorded database release'
  candidate_schema=$(database_image "$release_dir") || die 'Cannot inspect the candidate API'
  candidate_history=$(jq -ce '.history' <<<"$candidate_schema")
  live_history=$(database_live "$release_dir") || die 'Cannot inspect the live database history'
  if [[ -n $schema_release ]]; then
    database_schema=$(database_image "$schema_release") || die 'Cannot inspect the recorded database release'
    same_history "$live_history" "$(jq -ce '.history' <<<"$database_schema")" >/dev/null \
      || die 'The live database does not match the recorded database release'
    if same_history "$live_history" "$candidate_history" >/dev/null; then
      [[ $(jq -er '.fingerprint' <<<"$database_schema") == "$(jq -er '.fingerprint' <<<"$candidate_schema")" ]] \
        || die 'Candidate API schema differs without a reviewed migration'
      migrate=false
    else
      [[ -n $current_release ]] || die 'Cannot identify the active application baseline'
      if [[ -n ${MUSHROOM_GITHUB_REPOSITORY:-} ]]; then
        active_api=$(jq -er '.images.api' "$current_release/release-manifest.json")
        active_container=$(compose_for "$current_release" ps -q api)
        [[ -n $active_container ]] || die 'The recorded baseline API is not running'
        actual_api_id=$(docker inspect "$active_container" --format '{{.Image}}')
        expected_api_id=$(docker image inspect "$active_api" --format '{{.Id}}')
        [[ $expected_api_id =~ ^sha256:[0-9a-f]{64}$ && $actual_api_id == "$expected_api_id" ]] \
          || die 'The running API does not match the recorded application baseline'
      fi
      active_schema=$(database_image "$current_release") || die 'Cannot inspect the active API'
      same_history "$live_history" "$(jq -ce '.history' <<<"$active_schema")" >/dev/null \
        || die 'Deploy the API matching the current database before applying another migration'
      receipt_matches "$incoming_dir/migration-receipt.json" "$current_release" "$release_dir" "$active_schema" "$candidate_schema" \
        || die 'This database upgrade has no matching migration compatibility receipt'
      [[ $broker == true ]] || require_production_backup "$release_dir"
      install -m 600 "$incoming_dir/migration-receipt.json" "$release_dir/migration-receipt.json"
    fi
  else
    # No release state is only valid for a fresh environment with two empty databases.
    empty=$(printf '[]' | sha256sum)
    empty_history=$(jq -cn --arg hash "${empty%% *}" '{main: $hash, chat: $hash}')
    same_history "$live_history" "$empty_history" >/dev/null \
      || die 'Cannot initialize Production over a database with existing migration history'
  fi
fi
if [[ $broker == true ]]; then
  manifest_hash=$(sha256sum -- "$release_dir/release-manifest.json")
  /usr/local/libexec/mushroom-production/prepare-production-release-backup.sh \
    "${manifest_hash%% *}" --under-deploy-lock "$release_run_id" "${MUSHROOM_APPROVED_RUN_ID:?}"
  require_production_backup "$release_dir"
  verify_approved_request_is_current
  verify_staging_is_current
fi
if [[ $migrate == true ]]; then
  printf '%s\n' "$release_dir" >"$state_root/migration-in-progress"
  compose_for "$release_dir" run --rm --no-deps api node_modules/prisma/build/index.js migrate deploy
  compose_for "$release_dir" run --rm --no-deps api node_modules/prisma/build/index.js migrate deploy --config prisma.chat.config.ts
  if [[ $environment == production ]]; then
    live_history=$(database_live "$release_dir") || die 'Cannot verify database history after migration'
    same_history "$live_history" "$candidate_history" >/dev/null \
      || die 'Database migration did not produce the expected history'
    printf '%s\n' "$release_dir" >"$state_root/database-release.tmp"
    mv -f -- "$state_root/database-release.tmp" "$state_root/database-release"
  fi
  rm -f -- "$state_root/migration-in-progress"
elif [[ ! -f $state_root/database-release ]]; then
  printf '%s\n' "$schema_release" >"$state_root/database-release.tmp"
  mv -f -- "$state_root/database-release.tmp" "$state_root/database-release"
fi
if [[ -f $environment_root/bootstrap/first-run.json ]]; then
  # Only this one-time helper receives the first administrator password; normal API startup never does.
  docker run --rm --user 0:0 --network none --read-only --cap-drop ALL \
    --cap-add CHOWN --cap-add FOWNER --cap-add DAC_OVERRIDE \
    --env "SECRET_OWNER_UID=${MUSHROOM_RUNTIME_UID:-$(id -u)}" \
    --mount "type=bind,src=$environment_root/bootstrap/first-run.json,dst=/run/first-run.json" \
    --entrypoint /nodejs/bin/node \
    "$(jq -r '.images.api' "$release_dir/release-manifest.json")" \
    -e 'const fs=require("node:fs");fs.chownSync("/run/first-run.json",Number(process.env.SECRET_OWNER_UID),65532);fs.chmodSync("/run/first-run.json",0o640);'
  compose_for "$release_dir" run --rm --no-deps \
    --volume "$environment_root/bootstrap/first-run.json:/run/mushroom-installation/first-run.json:ro" \
    --env "MUSHROOM_ENVIRONMENT=$environment" api prisma/bootstrap-installation.mjs
  : >"$state_root/bootstrap-complete"
  : >"$environment_root/bootstrap/complete"
  rm -- "$environment_root/bootstrap/first-run.json"
fi
compose_for "$release_dir" run --rm --no-deps \
  --volume "$release_dir/consent-policy.json:/run/mushroom-consent-policy.json:ro" \
  --env "MUSHROOM_ENVIRONMENT=$environment" \
  --env "CONSENT_POLICY_DOCUMENT_FILE=/run/mushroom-consent-policy.json" \
  --env "CONSENT_POLICY_RELEASE_REF=${source_sha}:${release_run_id}" \
  api prisma/manage-consent-policy.mjs publish
compose_for "$release_dir" run --rm --no-deps \
  api prisma/manage-consent-policy.mjs verify

if [[ -n $current_release ]]; then
  printf '%s\n' "$current_release" >"$state_root/rollback-target.tmp"
  mv -f -- "$state_root/rollback-target.tmp" "$state_root/rollback-target"
fi

printf '%s\n' "$release_dir" >"$state_root/pending-failed"
if ! activate_release "$release_dir"; then
  if [[ $environment == staging && -n $current_release && -d $current_release ]] && same_migrations "$release_dir" "$current_release"; then
    printf 'candidate verification failed; restoring previous staging application release\n' >&2
    activate_release "$current_release" \
      || die "candidate and automatic staging application rollback both failed"
    rm -f -- "$state_root/rollback-target" "$state_root/pending-failed"
  fi
  die "candidate application release did not pass verification"
fi

if [[ $broker == true ]]; then
  # The existing local installer uses the runtime account for operator-only Compose and recovery.
  chown "0:${MUSHROOM_RUNTIME_GID}" "$release_dir/release.env"
  chmod 640 "$release_dir/release.env"
  chmod 644 "$release_dir/compose.yaml"
  chmod 711 "$release_dir"
fi
write_state "$release_dir" "$current_release"
rm -f -- "$state_root/rollback-target" "$state_root/pending-failed"
printf 'deployment complete: %s %s\n' "$environment" "$release_dir"
