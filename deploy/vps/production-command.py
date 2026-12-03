#!/usr/bin/python3 -I
"""Accept only a verified release or an owner-dispatched application rollback."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tempfile

ROOT = Path('/usr/local/libexec/mushroom-production')
REPO = 'Drshirmardi/mushroom'
API = f'https://api.github.com/repos/{REPO}'
OWNER = 170181062
PROTOCOL_VERSION = 1


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def github(token, endpoint):
    data = subprocess.run(
        ['/usr/bin/curl', '--disable', '--silent', '--show-error', '--fail', '--max-time', '20',
         '--header', '@-', API + endpoint],
        input=f'Authorization: Bearer {token}\n', text=True, capture_output=True, check=True,
    )
    return json.loads(data.stdout)


def validate_request(request, get):
    action = request['action']
    run_id = request['runId']
    run = get(f'/actions/runs/{run_id}')
    head = get('/git/ref/heads/main')['object']['sha']
    require(run['head_repository']['full_name'].lower() == REPO.lower() and
            run['head_branch'] == 'main' and run['head_sha'] == head and
            run['run_attempt'] == 1 and run['status'] == 'in_progress',
            'Production request is stale or no longer active')
    if action == 'deploy':
        require(run['path'] == '.github/workflows/production.yml' and run['event'] == 'workflow_run',
                'Unexpected Production workflow')
        manifest = json.loads(request['manifest'])
        release_id = manifest['releaseRunId']
        ci_id = manifest['ciRunId']
        attempt = request['releaseAttempt']
        require(matches(release_id, r'[1-9][0-9]*') and manifest['sourceSha'] == head, 'Invalid release identity')
        require(matches(ci_id, r'[1-9][0-9]*'), 'Invalid source CI run')
        require(set(manifest['images']) == {'api', 'web', 'app', 'dashboard'} and all(
            matches(ref, rf'ghcr\.io/drshirmardi/mushroom-{service}@sha256:[0-9a-f]{{64}}')
            for service, ref in manifest['images'].items()), 'Unexpected release image repositories')
        digest = hashlib.sha256((request['manifest'] + '\0' + request['receipt']).encode()).hexdigest()
        require(matches(attempt, r'[1-9][0-9]{0,8}'), 'Invalid Staging attempt')
        job_name = f'Promote {release_id}.{attempt} {digest}'
        release = get(f'/actions/runs/{release_id}')
        require(release['path'] == '.github/workflows/release.yml' and release['event'] == 'workflow_run' and
                release['head_repository']['full_name'].lower() == REPO.lower() and release['head_branch'] == 'main' and
                release['head_sha'] == head and release['status'] == 'completed' and
                str(release['run_attempt']) == attempt and release['conclusion'] == 'success',
                'Release is not the successful current main release')
        staging_jobs = get(f'/actions/runs/{release_id}/attempts/{attempt}/jobs?per_page=100')['jobs']
        require(sum(job['name'] == 'deploy-staging' and job['conclusion'] == 'success' for job in staging_jobs) == 1,
                'Successful Staging deployment missing')
        ci = get(f'/actions/runs/{ci_id}')
        require(ci['path'] == '.github/workflows/ci.yml' and ci['event'] == 'push' and
                ci['head_repository']['full_name'].lower() == REPO.lower() and ci['head_branch'] == 'main' and
                ci['head_sha'] == head and ci['status'] == 'completed' and ci['conclusion'] == 'success',
                'Successful main CI run missing')
    else:
        require(run['path'] == '.github/workflows/production-rollback.yml' and run['event'] == 'workflow_dispatch' and
                run['actor']['id'] == OWNER and matches(request['expectedCurrent'], r'[0-9a-f]{40}'),
                'Unexpected Production rollback request')
        job_name = f"Rollback {request['expectedCurrent']}"
    jobs = get(f'/actions/runs/{run_id}/jobs?per_page=100')['jobs']
    require(any(job['name'] == job_name and job['status'] == 'in_progress' for job in jobs),
            'This exact request is not the running Production job')
    return head


def production_runtime():
    spec = json.loads(Path('/etc/mushroom/installation.json').read_text())['environments']['production']
    account = pwd.getpwnam(spec['user'])
    home = Path(spec['home'])
    require(account.pw_uid > 0 and account.pw_gid > 0 and home == Path(account.pw_dir) and
            home.is_absolute() and home.resolve() == home,
            'Invalid installed Production runtime account')
    return account, home


def readiness(root, installed, docker_root, backup_root):
    import fcntl
    import stat

    for name in ('production-command.py', 'production-ssh-entry.sh', 'deploy-release.sh',
                 'prepare-production-release-backup.sh', 'compose.yaml', 'release-database.mjs'):
        path = installed / name
        require(path.is_file() and not path.is_symlink() and path.stat().st_uid == 0 and
                not path.stat().st_mode & 0o022, f'Unsafe or missing installed file: {name}')
    for name in ('runtime.env', 'communications.compose.yaml', 'consent-policy.json'):
        require((root / name).is_file(), f'Missing Production runtime file: {name}')

    state = root / 'state'
    require(state.is_dir() and not state.is_symlink(), 'Production state directory missing')
    checks = {'environment': root, 'docker': docker_root, 'backup': backup_root}
    for name, path in checks.items():
        require(path.is_dir(), f'Production {name} capacity path is missing')
    require(not (root / '.deploy.lock').exists(), 'Legacy Production deployment lock is active')
    require((state / 'recovery-lock-compatible').is_file(), 'Production recovery lock is not initialized')
    lock_path = state / 'deploy.lock'
    require(lock_path.is_file() and not lock_path.is_symlink(), 'Production deploy lock is missing or unsafe')
    with os.fdopen(os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as lock:
        require(stat.S_ISREG(os.fstat(lock.fileno()).st_mode), 'Production deploy lock is not a regular file')
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Production deployment or recovery is active') from None
        for marker in ('database-maintenance', 'migration-in-progress'):
            require(not (state / marker).exists(), 'Production database requires recovery review')
        capacity = {}
        for name, path in checks.items():
            space = os.statvfs(path)
            capacity[name] = {'filesystem': path.stat().st_dev, 'freeBytes': space.f_bavail * space.f_frsize,
                              'freeInodes': space.f_favail}
    return {'version': PROTOCOL_VERSION, 'capacity': capacity}


def report_readiness():
    _, home = production_runtime()
    key = Path('/etc/mushroom/backup-keys/production.key')
    require(key.is_file() and not key.is_symlink() and key.stat().st_uid == 0 and
            not key.stat().st_mode & 0o077, 'Production backup identity is missing or unsafe')
    docker = subprocess.run(
        ['/usr/bin/docker', 'info', '--format', '{{.DockerRootDir}}'],
        env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root'},
        stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True, timeout=15,
    )
    docker_root = Path(docker.stdout.strip())
    require(docker_root.is_absolute() and docker_root.is_dir(), 'Invalid Docker data directory')
    print(json.dumps(readiness(home / 'mushroom/production', ROOT, docker_root,
                               Path('/var/backups/mushroom/production'))))
    return 0


def main():
    require(os.geteuid() == 0, 'Expected the installed Production SSH command')
    if sys.argv[1:] == ['--readiness']:
        return report_readiness()
    require(len(sys.argv) == 1, 'Expected the installed Production SSH command')
    data = sys.stdin.buffer.read(32769)
    require(len(data) <= 32768, 'Production request is too large')
    request = json.loads(data)
    require(isinstance(request, dict) and set(request) ==
            {'action', 'runId', 'expectedCurrent', 'releaseAttempt', 'registryUser', 'token', 'manifest', 'receipt'},
            'Invalid Production request fields')
    require(all(isinstance(value, str) for value in request.values()) and
            request['action'] in ('deploy', 'rollback') and matches(request['runId'], r'[1-9][0-9]{0,19}') and
            matches(request['token'], r'[A-Za-z0-9._-]{1,2048}') and
            matches(request['registryUser'], r'[A-Za-z0-9_.-]+(?:\[bot\])?'),
            'Invalid Production request')
    approved_sha = validate_request(request, lambda endpoint: github(request['token'], endpoint))
    account, home = production_runtime()
    with tempfile.TemporaryDirectory(prefix='mushroom-production-', dir='/run') as tmp:
        manifest = Path(tmp) / 'release-manifest.json'
        if request['action'] == 'deploy':
            manifest.write_bytes(request['manifest'].encode())
            if request['receipt']:
                (Path(tmp) / 'migration-receipt.json').write_bytes(request['receipt'].encode())
        probe = Path(tmp) / 'release-database.mjs'
        probe.write_bytes((ROOT / probe.name).read_bytes())
        environment = {
            'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root',
            'MUSHROOM_ROOT': str(home / 'mushroom'), 'MUSHROOM_GITHUB_REPOSITORY': REPO,
            'MUSHROOM_PRODUCTION_BROKER': '1', 'MUSHROOM_RUNTIME_UID': str(account.pw_uid),
            'MUSHROOM_RUNTIME_GID': str(account.pw_gid),
            'MUSHROOM_APPROVED_RUN_ID': request['runId'], 'EXPECTED_CURRENT_SOURCE_SHA': request['expectedCurrent'],
            'MUSHROOM_APPROVED_SHA': approved_sha, 'MUSHROOM_RELEASE_ATTEMPT': request['releaseAttempt'],
        }
        deploy = request['action'] == 'deploy'
        return subprocess.run(
            ['/bin/bash', ROOT / 'deploy-release.sh', request['action'], 'production',
             manifest if deploy else '-', ROOT / 'compose.yaml', request['registryUser'], tmp,
             home / 'mushroom/production/consent-policy.json' if deploy else '-'],
            input=request['token'], text=True, env=environment, cwd=ROOT, check=False,
        ).returncode


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        # Exception details can contain request data or credentials.
        print('Production request refused: ' + (str(error) if type(error) is ValueError else type(error).__name__),
              file=sys.stderr)
        sys.exit(1)
