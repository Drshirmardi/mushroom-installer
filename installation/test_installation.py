import base64
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import manager


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='mushroom-installer-test-')
        self.root = Path(self.temporary.name)
        self.config = {'repository': 'owner/private-repo', 'sshHost': '203.0.113.2', 'sshPort': '2222',
                       'publicIp': '203.0.113.2', 'email': 'ops@example.test', 'steps': {},
                       'environments': {name: {
                           'user': 'mushroom-prod' if name == 'production' else 'mushroom-deploy',
                           'home': str(self.root / name),
                           'domains': {service: f'{name}-{service}.example.test' for service in ['api', 'web', 'app', 'dashboard']},
                       } for name in ['dev', 'staging', 'production']}}

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, environment, **kwargs):
        return manager.write_environment(self.config, environment, base=self.root / environment, **kwargs)

    def test_storage_profiles_collect_only_selected_hidden_credentials(self):
        for mode, prefix, region in [('r2', 'R2', 'auto'), ('arvancloud', 'ARVAN', 'default')]:
            with self.subTest(mode=mode):
                root = self.write('dev')
                original = (root / 'runtime.env').read_bytes()
                answers = [mode, 'https://s3.example.test', 'private-bucket']
                if mode == 'arvancloud':
                    answers.append(region)
                answers += ['5000', 'synthetic-key', 'synthetic-secret']
                with patch('manager.ask', side_effect=answers) as prompts:
                    values, credentials = manager.media_configuration(manager.load_env(root / 'runtime.env'), root)
                self.assertEqual(values['PRODUCT_MEDIA_STORAGE_MODE'], mode)
                self.assertEqual(values[f'{prefix}_REGION'], region)
                self.assertEqual(credentials, {f'{prefix.lower()}_access_key_id': 'synthetic-key',
                                               f'{prefix.lower()}_secret_access_key': 'synthetic-secret'})
                self.assertTrue(all(call.kwargs.get('secret') for call in prompts.call_args_list[-2:]))
                self.assertNotIn('synthetic-secret', json.dumps(values))
                self.assertEqual((root / 'runtime.env').read_bytes(), original)

    def test_analytics_collects_hidden_secret_separate_from_public_settings(self):
        root = self.write('dev')
        with patch('manager.ask', side_effect=['server', 'G-TEST123', 'true', 'synthetic-ga-secret']) as prompts:
            values, credentials = manager.analytics_configuration(manager.load_env(root / 'runtime.env'), root)
        self.assertTrue(prompts.call_args_list[-1].kwargs['secret'])
        self.assertEqual(credentials, {'ga4_api_secret': 'synthetic-ga-secret'})
        self.assertEqual(values['ANALYTICS_SERVER_ENABLED'], 'true')
        self.assertEqual(values['PUBLIC_ANALYTICS_CONSENT'], 'granted')
        self.assertNotIn('synthetic-ga-secret', json.dumps(values))
        self.assertNotIn('synthetic-ga-secret', json.dumps(self.config))

    def test_analytics_disabled_preserves_secret_and_other_settings(self):
        root = self.write('dev')
        path = root / 'secrets/ga4_api_secret'
        path.write_text('preserved')
        with patch('manager.ask', return_value='disabled'):
            values, credentials = manager.analytics_configuration({'R2_BUCKET': 'preserved'}, root)
        self.assertEqual(values['R2_BUCKET'], 'preserved')
        self.assertEqual(values['PUBLIC_ANALYTICS_CONSENT'], 'denied')
        self.assertEqual(values['ANALYTICS_SERVER_ENABLED'], 'false')
        self.assertNotIn('GA4_API_SECRET_FILE', values)
        self.assertEqual(credentials, {})
        self.assertEqual(path.read_text(), 'preserved')

    def test_analytics_existing_secret_needs_explicit_replacement(self):
        root = self.write('dev')
        path = root / 'secrets/ga4_api_secret'
        path.write_text('preserved')
        for replace in ['no', 'yes']:
            with self.subTest(replace=replace), patch('manager.ask', side_effect=['server', 'G-TEST123', 'false', replace, 'replacement']):
                values, credentials = manager.analytics_configuration({}, root)
            self.assertEqual(credentials, {} if replace == 'no' else {'ga4_api_secret': 'replacement'})
            self.assertEqual(path.read_text(), 'preserved')

    def test_analytics_supports_production_and_staging_with_environment_scoped_secret(self):
        for env in ['production', 'staging']:
            with self.subTest(environment=env):
                root = Path(self.config['environments'][env]['home']) / 'mushroom' / env
                (root / 'secrets').mkdir(parents=True)
                (root / 'runtime.env').write_text(f'MUSHROOM_ENVIRONMENT={env}\n')
                measurement = 'G-PRODUCTION123' if env == 'production' else 'G-STAGING123'
                with patch('manager.ask', side_effect=['server', measurement, 'false', 'synthetic-ga-secret']), \
                        patch('manager.os.chown', create=True), patch('manager.save'), \
                        redirect_stdout(io.StringIO()) as output:
                    manager.configure_analytics(self.config, env)
                values = manager.load_env(root / 'runtime.env')
                self.assertEqual(values['ANALYTICS_SERVER_ENABLED'], 'true')
                self.assertEqual(values['PUBLIC_GA4_MEASUREMENT_ID'], measurement)
                self.assertEqual(values['GA4_API_SECRET_FILE'], '/run/secrets/ga4_api_secret')
                self.assertEqual((root / 'secrets/ga4_api_secret').read_text(), 'synthetic-ga-secret')
                self.assertNotIn('synthetic-ga-secret', (root / 'runtime.env').read_text())
                self.assertNotIn('synthetic-ga-secret', output.getvalue())

    def test_analytics_rejects_symlinked_secret_and_invalid_values(self):
        root = self.write('dev')
        with patch('manager.terminal_input', side_effect=['bad\nsecret', 'valid-secret']), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(manager.ask('hidden', secret=True, validator=manager.analytics_secret), 'valid-secret')
        self.assertNotIn('bad', output.getvalue())
        if os.name == 'posix':
            target = self.root / 'outside'
            target.write_text('preserve')
            (root / 'secrets/ga4_api_secret').symlink_to(target)
            with patch('manager.ask', side_effect=['server', 'G-TEST123', 'true']), self.assertRaises(manager.InstallationError):
                manager.analytics_configuration({}, root)
            self.assertEqual(target.read_text(), 'preserve')

    def test_analytics_configuration_writes_private_file_then_public_runtime_without_state_secrets(self):
        root = Path(self.config['environments']['dev']['home']) / 'mushroom/dev'
        manager.write_environment(self.config, 'dev', base=root)
        with patch('manager.ask', side_effect=['server', 'G-TEST123', 'true', 'synthetic-ga-secret']), \
                patch('manager.os.chown', create=True), patch('manager.save') as save, redirect_stdout(io.StringIO()) as output:
            manager.configure_analytics(self.config, 'dev')
        self.assertEqual((root / 'secrets/ga4_api_secret').read_text(), 'synthetic-ga-secret')
        self.assertNotIn('synthetic-ga-secret', (root / 'runtime.env').read_text())
        self.assertNotIn('synthetic-ga-secret', output.getvalue())
        self.assertNotIn('synthetic-ga-secret', json.dumps(save.call_args.args))
        if os.name == 'posix':
            self.assertEqual((root / 'secrets/ga4_api_secret').stat().st_mode & 0o777, 0o600)

    def test_bale_configuration_uses_private_files_and_defaults_disabled(self):
        root = self.write('dev')
        public = manager.load_env(root / 'runtime.env')
        self.assertEqual(public.get('BALE_AUTH_ENABLED'), 'false')
        token = '123456789:syntheticBaleTestToken123'
        with patch('manager.ask', side_effect=['enabled', 'health_test_bot', token]) as prompts, \
                patch('manager.secrets.token_urlsafe', return_value='a' * 64):
            values, credentials = manager.bale_configuration(public, root)
        self.assertEqual(values['BALE_AUTH_ENABLED'], 'true')
        self.assertEqual(values['BALE_BOT_USERNAME'], 'health_test_bot')
        self.assertEqual(values['BALE_BOT_TOKEN_FILE'], '/run/optional-secrets/bale_bot_token')
        self.assertEqual(values['BALE_WEBHOOK_SECRET_FILE'], '/run/optional-secrets/bale_webhook_secret')
        self.assertEqual(credentials, {'bale_bot_token': token, 'bale_webhook_secret': 'a' * 64})
        self.assertTrue(prompts.call_args_list[-1].kwargs.get('secret'))
        self.assertNotIn(token, json.dumps(values))
        self.assertNotIn('a' * 64, json.dumps(values))
        self.assertNotIn(token, json.dumps(self.config))

    def test_bale_secret_reuse_disable_and_replacement(self):
        root = self.write('dev')
        old = '123456789:existingBaleTestToken'
        (root / 'secrets/bale_bot_token').write_text(old)
        (root / 'secrets/bale_webhook_secret').write_text('b' * 64)
        with patch('manager.ask', side_effect=['enabled', 'health_test_bot', 'no']):
            values, credentials = manager.bale_configuration(manager.load_env(root / 'runtime.env'), root)
        self.assertEqual(credentials, {})
        self.assertEqual(values['BALE_AUTH_ENABLED'], 'true')
        self.assertEqual((root / 'secrets/bale_bot_token').read_text(), old)
        with patch('manager.ask', return_value='disabled'):
            disabled, credentials = manager.bale_configuration(values, root)
        self.assertEqual(disabled['BALE_AUTH_ENABLED'], 'false')
        self.assertEqual(credentials, {})
        self.assertEqual((root / 'secrets/bale_webhook_secret').read_text(), 'b' * 64)

    def test_bale_writes_secrets_before_enabling_and_never_saves_secret_state(self):
        root = Path(self.config['environments']['dev']['home']) / 'mushroom/dev'
        manager.write_environment(self.config, 'dev', base=root)
        token = '123456789:syntheticBaleTestToken123'
        with patch('manager.ask', side_effect=['enabled', 'health_test_bot', token]), \
                patch('manager.os.chown', create=True), patch('manager.save') as save, \
                redirect_stdout(io.StringIO()) as output:
            manager.configure_bale(self.config, 'dev')
        self.assertEqual(manager.load_env(root / 'runtime.env')['BALE_AUTH_ENABLED'], 'true')
        self.assertEqual((root / 'secrets/bale_bot_token').read_text(), token)
        self.assertTrue((root / 'secrets/bale_webhook_secret').is_file())
        self.assertNotIn(token, (root / 'runtime.env').read_text())
        self.assertNotIn(token, output.getvalue())
        self.assertNotIn(token, json.dumps(save.call_args.args))
        self.assertEqual((root / 'secrets/bale_bot_token').stat().st_mode & 0o777, 0o600)

    def test_bale_rejects_invalid_secrets_symlinks_and_nondev_environment(self):
        for environment in ('staging', 'production'):
            with self.assertRaises(manager.InstallationError):
                manager.configure_bale(self.config, environment)
        root = self.write('dev')
        with patch('manager.ask', side_effect=['enabled', 'health_test_bot', 'not-a-bale-token']):
            with self.assertRaises(manager.InstallationError):
                manager.bale_configuration(manager.load_env(root / 'runtime.env'), root)
        if os.name == 'posix':
            target = self.root / 'outside-bale-token'
            target.write_text('unchanged')
            (root / 'secrets/bale_bot_token').symlink_to(target)
            with patch('manager.ask', side_effect=['enabled', 'health_test_bot']):
                with self.assertRaises(manager.InstallationError):
                    manager.bale_configuration(manager.load_env(root / 'runtime.env'), root)
            self.assertEqual(target.read_text(), 'unchanged')

    def test_bale_webhook_refuses_to_replace_unrelated_subscription(self):
        root = Path(self.config['environments']['dev']['home']) / 'mushroom/dev'
        manager.write_environment(self.config, 'dev', base=root)
        values = manager.load_env(root / 'runtime.env')
        values.update(BALE_AUTH_ENABLED='true', BALE_BOT_USERNAME='health_test_bot')
        manager.atomic_write(root / 'runtime.env', ''.join(f'{key}={value}\n' for key, value in values.items()))
        manager.atomic_write(root / 'secrets/bale_bot_token', '123456789:syntheticBaleTestToken123')
        manager.atomic_write(root / 'secrets/bale_webhook_secret', 'c' * 64)
        with patch('manager.bale_bot_api', return_value={'url': 'https://unrelated.example.test/updates'}) as remote:
            with self.assertRaisesRegex(manager.InstallationError, 'Existing Bale webhook'):
                manager.register_bale_webhook(self.config, 'dev')
        self.assertEqual(remote.call_count, 1)

    def test_bale_webhook_registration_is_explicit_and_does_not_print_credentials(self):
        root = Path(self.config['environments']['dev']['home']) / 'mushroom/dev'
        manager.write_environment(self.config, 'dev', base=root)
        values = manager.load_env(root / 'runtime.env')
        values.update(BALE_AUTH_ENABLED='true', BALE_BOT_USERNAME='health_test_bot')
        manager.atomic_write(root / 'runtime.env', ''.join(f'{key}={value}\n' for key, value in values.items()))
        manager.atomic_write(root / 'secrets/bale_bot_token', '123456789:syntheticBaleTestToken123')
        manager.atomic_write(root / 'secrets/bale_webhook_secret', 'd' * 64)
        expected = values['PUBLIC_API_URL'] + '/v1/integrations/bale/webhook/' + 'd' * 64
        with patch('manager.bale_bot_api', side_effect=[{'url': ''}, True, {'url': expected}]) as remote, \
                patch('manager.ask', return_value='yes'), redirect_stdout(io.StringIO()) as output:
            manager.register_bale_webhook(self.config, 'dev')
        self.assertEqual([call.args[1] for call in remote.call_args_list], ['getWebhookInfo', 'setWebhook', 'getWebhookInfo'])
        self.assertEqual(remote.call_args_list[1].args[2], {'url': expected})
        self.assertNotIn('d' * 64, output.getvalue())
        self.assertNotIn('syntheticBaleTestToken123', output.getvalue())

    def test_bale_doctor_accepts_disabled_or_complete_private_configuration(self):
        root = self.write('dev')
        values = manager.load_env(root / 'runtime.env')
        manager.validate_bale_runtime(values, root, 'dev')
        values.update(BALE_AUTH_ENABLED='true', BALE_BOT_USERNAME='health_test_bot',
                      BALE_BOT_TOKEN_FILE='/run/optional-secrets/bale_bot_token',
                      BALE_WEBHOOK_SECRET_FILE='/run/optional-secrets/bale_webhook_secret')
        manager.atomic_write(root / 'secrets/bale_bot_token', '123456789:syntheticBaleTestToken123')
        manager.atomic_write(root / 'secrets/bale_webhook_secret', 'z' * 64)
        manager.validate_bale_runtime(values, root, 'dev')
        self.assertNotIn('syntheticBaleTestToken123', json.dumps(values))

    def test_bale_doctor_rejects_malformed_or_unsafe_enabled_configuration(self):
        root = self.write('dev')
        values = manager.load_env(root / 'runtime.env')
        values.update(BALE_AUTH_ENABLED='true', BALE_BOT_USERNAME='health_test_bot',
                      BALE_BOT_TOKEN_FILE='/run/optional-secrets/bale_bot_token',
                      BALE_WEBHOOK_SECRET_FILE='/run/optional-secrets/bale_webhook_secret')
        token = '123456789:syntheticBaleTestToken123'
        manager.atomic_write(root / 'secrets/bale_bot_token', token)
        manager.atomic_write(root / 'secrets/bale_webhook_secret', 's' * 64)
        for key, bad_value in (
            ('BALE_BOT_TOKEN_FILE', '/tmp/token'),
            ('BALE_WEBHOOK_SECRET_FILE', '/tmp/webhook'),
            ('APP_ORIGINS', 'https://unrelated.example.test'),
            ('PUBLIC_API_URL', 'http://insecure.example.test'),
            ('BALE_BOT_USERNAME', '../../unsafe'),
        ):
            with self.subTest(setting=key):
                invalid = dict(values, **{key: bad_value})
                with self.assertRaises(manager.InstallationError) as error:
                    manager.validate_bale_runtime(invalid, root, 'dev')
                self.assertNotIn(token, str(error.exception))
        with self.assertRaises(manager.InstallationError):
            manager.validate_bale_runtime(values, root, 'production')
        (root / 'secrets/bale_bot_token').chmod(0o644)
        with self.assertRaisesRegex(manager.InstallationError, '0600'):
            manager.validate_bale_runtime(values, root, 'dev')
        (root / 'secrets/bale_bot_token').chmod(0o600)
        (root / 'secrets/bale_webhook_secret').unlink()
        with self.assertRaisesRegex(manager.InstallationError, 'missing or unsafe'):
            manager.validate_bale_runtime(values, root, 'dev')

    def test_storage_switch_requires_transfer_confirmation_before_any_write(self):
        root = self.write('dev')
        values = manager.load_env(root / 'runtime.env')
        values['PRODUCT_MEDIA_STORAGE_MODE'] = 'r2'
        original = (root / 'runtime.env').read_bytes()
        with patch('manager.ask', side_effect=['arvancloud', 'no']), self.assertRaises(manager.InstallationError):
            manager.media_configuration(values, root)
        self.assertEqual((root / 'runtime.env').read_bytes(), original)
        self.assertEqual(values['PRODUCT_MEDIA_STORAGE_MODE'], 'r2')

    def test_disabling_storage_retains_existing_profiles_and_keys(self):
        root = self.write('dev')
        key = root / 'secrets/r2_access_key_id'
        key.write_text('retained-key')
        values = {**manager.load_env(root / 'runtime.env'), 'PRODUCT_MEDIA_STORAGE_MODE': 'r2', 'R2_BUCKET': 'retained-bucket'}
        with patch('manager.ask', return_value='disabled'):
            result, credentials = manager.media_configuration(values, root)
        self.assertEqual(result['R2_BUCKET'], 'retained-bucket')
        self.assertEqual(credentials, {})
        self.assertEqual(key.read_text(), 'retained-key')

    def test_storage_rejects_symlink_secret_and_unprepared_environment(self):
        with self.assertRaises(manager.InstallationError):
            manager.configure_storage(self.config, 'production')
        root = self.write('dev')
        if not hasattr(os, 'symlink') or os.name != 'posix':
            return
        target = self.root / 'unrelated-secret'
        target.write_text('preserve')
        (root / 'secrets/arvan_access_key_id').symlink_to(target)
        with patch('manager.ask', side_effect=['arvancloud', 'https://s3.example.test', 'private-bucket', 'default', '5000']), self.assertRaises(manager.InstallationError):
            manager.media_configuration(manager.load_env(root / 'runtime.env'), root)
        self.assertEqual(target.read_text(), 'preserve')

    def test_production_arvan_settings_store_keys_only_in_secret_files(self):
        root = Path(self.config['environments']['production']['home']) / 'mushroom/production'
        (root / 'secrets').mkdir(parents=True)
        (root / 'runtime.env').write_text('PRODUCT_MEDIA_STORAGE_MODE=disabled\n')
        answers = ['arvancloud', 'https://s3.example.test', 'private-bucket', 'default',
                   '5000', 'synthetic-arvan-id', 'synthetic-arvan-secret']
        with patch('manager.ask', side_effect=answers), patch('manager.os.chown', create=True), patch('manager.save'):
            manager.configure_storage(self.config, 'production')
        self.assertEqual(manager.load_env(root / 'runtime.env')['PRODUCT_MEDIA_STORAGE_MODE'], 'arvancloud')
        self.assertEqual((root / 'secrets/arvan_secret_access_key').read_text(), 'synthetic-arvan-secret')
        self.assertNotIn('synthetic-arvan', (root / 'runtime.env').read_text())
        self.assertNotIn('synthetic-arvan', json.dumps(self.config))

    def test_bad_terminal_bytes_retry_without_accepting_or_printing_them(self):
        bad_bytes = UnicodeDecodeError('utf-8', b'private\xffvalue', 7, 8, 'invalid start byte')
        for secret, target in [(False, 'builtins.input'), (True, 'manager.getpass.getpass')]:
            with self.subTest(secret=secret), patch(target, side_effect=[bad_bytes, '\udcff', 'live']) as reader, redirect_stdout(io.StringIO()) as output:
                self.assertEqual(manager.ask('Runtime', 'disabled', lambda v: manager.choice(v, ['disabled', 'live']), secret), 'live')
                self.assertEqual(reader.call_count, 3)
                self.assertEqual(output.getvalue().count('no value was accepted'), 2)
                self.assertNotIn('private', output.getvalue())

    def test_password_input_recovery_preserves_spaces_and_normalizes_confirmation(self):
        password = '  رمز مدیر ' + 'e\u0301' + ' طولانی  '
        with patch('manager.ask', side_effect=['+989100000001', 'کلینیک']), patch('manager.getpass.getpass', side_effect=[
            UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid start byte'), password, password.replace('e\u0301', '\u00e9'),
        ]), redirect_stdout(io.StringIO()) as output:
            details = manager.admin_details()
        self.assertEqual(details['password'], password.replace('e\u0301', '\u00e9'))
        self.assertNotIn(password, output.getvalue())

    @unittest.skipUnless(os.name == 'posix', 'Requires Linux pseudo-terminal')
    def test_actual_terminal_recovers_invalid_bytes_for_visible_and_hidden_answers(self):
        import select
        for secret in (False, True):
            with self.subTest(secret=secret):
                master, slave = os.openpty()
                answer = 'پاسخ فارسی طولانی با فاصله'
                command = [sys.executable, '-X', 'utf8', '-c',
                           'import sys, hashlib, fcntl, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); '
                           f'sys.path.insert(0, {str(Path(manager.__file__).parent)!r}); '
                           f'import manager; value = manager.terminal_input("value: ", secret={secret}); '
                           'print("HASH=" + hashlib.sha256(value.encode()).hexdigest())']
                child = subprocess.Popen(command, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
                os.close(slave)
                output = b''
                def receive(marker):
                    nonlocal output
                    deadline = time.monotonic() + 10
                    while marker not in output:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not select.select([master], [], [], remaining)[0]:
                            self.fail('Terminal did not produce expected prompt')
                        output += os.read(master, 65536)
                try:
                    receive(b'value: ')
                    os.write(master, b'\xff\n')
                    receive(b'no value was accepted.')
                    # Wait for the retry prompt before sending a secret so echo is already disabled.
                    receive(b'no value was accepted.\r\nvalue: ')
                    os.write(master, answer.encode('utf-8') + b'\n')
                    receive(b'HASH=' + hashlib.sha256(answer.encode()).hexdigest().encode())
                    self.assertEqual(child.wait(timeout=10), 0)
                    if secret:
                        self.assertNotIn(answer.encode(), output)
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait()
                    os.close(master)

    def test_failure_messages_identify_location_without_exception_values(self):
        for error in [ValueError('private-token'), PermissionError(13, 'private-token', '/private/password'),
                      UnicodeDecodeError('utf-8', b'private\xfftoken', 7, 8, 'invalid start byte')]:
            try:
                raise error
            except Exception as raised:
                message = manager.failure_message(raised)
            self.assertIn(type(error).__name__, message)
            self.assertIn('test_installation.py:', message)
            self.assertNotIn('private', message)
        self.assertIn('errno=13', manager.failure_message(PermissionError(13, 'private-token')))
        self.assertIn('interactively', manager.failure_message(EOFError()))
        self.assertIn('interrupted', manager.failure_message(KeyboardInterrupt()))

    def test_terminal_eof_and_interrupt_do_not_loop(self):
        for error in (EOFError(), KeyboardInterrupt()):
            with patch('builtins.input', side_effect=error) as reader:
                with self.assertRaises(type(error)):
                    manager.ask('Runtime')
                self.assertEqual(reader.call_count, 1)

    def test_dev_configuration_recovers_encoding_error_and_accepts_no_backup(self):
        answers = ['dev', UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid start byte'),
                   'example.test', '203.0.113.2', '', '', '', 'owner', 'ops@example.test',
                   '', '', '', '', 'live', 'live', 'PHP_VPG_PURCHASE', 'no']
        with patch('builtins.input', side_effect=answers), redirect_stdout(io.StringIO()):
            config = manager.new_configuration()
        self.assertEqual(list(config['environments']), ['dev'])
        self.assertFalse(config['environments']['dev']['backupEnabled'])
        self.assertEqual(config['environments']['dev']['runtime']['SADAD_REDIRECT_PROFILE'], 'PHP_VPG_PURCHASE')

    def test_setup_profiles_create_only_the_selected_host_environments(self):
        profiles = {'production': ['production'], 'testing': ['dev', 'staging'],
                    'dev': ['dev'], 'staging': ['staging']}
        for profile, environments in profiles.items():
            answers = [profile, 'example.test', '203.0.113.2', '', '', '', 'owner', 'ops@example.test']
            with self.subTest(profile=profile), patch('builtins.input', side_effect=answers), \
                    patch.object(manager, 'environment_configuration', return_value={'domains': {}}) as configure:
                result = manager.new_configuration()
                self.assertEqual(list(result['environments']), environments)
                self.assertEqual([call.args[1] for call in configure.call_args_list], environments)
                self.assertNotIn('productionAutoDeploy', result)

    def test_add_environment_keeps_host_roles_separate_and_resumes_existing_state(self):
        with patch.object(manager, 'install') as install:
            for existing, new in (('production', 'dev'), ('staging', 'production')):
                config = {'environments': {existing: {}}}
                with self.assertRaisesRegex(manager.InstallationError, 'separate VPSes'):
                    manager.add_environment(config, new)
            install.assert_not_called()
            # A pre-existing mixed host can still resume its own environment.
            manager.add_environment(self.config, 'production')
            install.assert_called_once_with(self.config, selected='production')

    def test_handoff_only_reports_credentials_and_ports_for_this_host(self):
        host_key = 'ssh-ed25519 AAAA fixture\n'
        for environments, present, absent in (
            (['production'], ('PRODUCTION_VPS_PORT = 2222', 'PRODUCTION_VPS_USER = mushroom-prod-ci', 'PRODUCTION_CD_ENABLED:',
                              'select main explicitly and remove deployment approval rules'),
             ('\nVPS_PORT', '\nVPS_HOST', 'VPS_DEV_CD_ENABLED', '\nVPS_CD_ENABLED', 'RELEASE_APPROVER',
              'PRODUCTION_OWNER_ID', 'PRODUCTION_APPROVAL_DEPLOY_ENABLED')),
            (['dev', 'staging'], ('\nVPS_PORT = 2222', 'VPS_DEV_CD_ENABLED:', '\nVPS_CD_ENABLED:', 'RELEASE_APPROVER'),
             ('PRODUCTION_', 'mushroom-prod-ci')),
            (['dev'], ('VPS_DEV_CD_ENABLED:',), ('\nVPS_CD_ENABLED', 'RELEASE_APPROVER', 'PRODUCTION_')),
            (['staging'], ('\nVPS_CD_ENABLED:',), ('VPS_DEV_CD_ENABLED', 'PRODUCTION_')),
        ):
            config = {'environments': dict.fromkeys(environments, {}), 'sshHost': '203.0.113.20',
                      'sshPort': '2222', 'repository': 'owner/project', 'approver': 'owner'}
            with self.subTest(environments=environments), patch.object(manager, 'STATE', self.root), \
                    patch.object(manager, 'production_key_is_managed', return_value=False), \
                    patch.object(Path, 'read_text', return_value=host_key), redirect_stdout(io.StringIO()) as output:
                manager.github_handoff(config)
            for value in present:
                self.assertIn(value, output.getvalue())
            for value in absent:
                self.assertNotIn(value, output.getvalue())
            self.assertNotRegex(output.getvalue(), r'_ENABLED\s*=')

    def test_restricted_production_install_uses_canonical_command_and_preserves_operator_key(self):
        authorized = self.root / 'authorized_keys'
        key = self.root / 'deployment.pub'
        with patch.object(manager, 'PRODUCTION_CI_AUTHORIZED_KEYS', authorized), \
                patch.object(manager, 'production_key_is_managed', return_value=False), \
                patch.object(manager, 'deployment_public_key', return_value=key) as create, \
                patch.object(manager.shutil, 'which', return_value='/usr/sbin/visudo'), patch.object(manager, 'run') as run:
            manager.install_production_command()
            create.assert_called_once_with('mushroom-prod-ci')
            run.assert_called_once_with(['bash', str(manager.BUNDLE / 'deploy/vps/install-production-command.sh'), str(key)])
            authorized.write_text('operator-managed\n')
            run.reset_mock()
            create.reset_mock()
            with redirect_stdout(io.StringIO()):
                manager.install_production_command()
            run.assert_not_called()
            create.assert_not_called()
            self.assertEqual(authorized.read_text(), 'operator-managed\n')

    def test_memory_preflight_accepts_nominal_vps_ram_and_retains_lower_boundary(self):
        class PackageStepReached(Exception):
            pass
        for environments, nominal in [(['dev'], 4), (['staging', 'production'], 2)]:
            cutoff = nominal * 1024 * 1024 * 9 // 10
            for visible, accepted in [(int(nominal * .95 * 1024**2), True),
                                      (nominal * 1_000_000_000 // 1024, True),
                                      (cutoff, True), (cutoff - 1, False),
                                      (int(nominal * .5 * 1024**2), False)]:
                with self.subTest(environments=environments, visible=visible):
                    config = {'steps': {}, 'environments': dict.fromkeys(environments, {})}
                    with patch('manager.run', return_value=''), patch.object(Path, 'read_text', return_value=f'MemTotal: {visible} kB\n'), \
                            patch('manager.shutil.disk_usage') as disk, \
                            patch('manager.install_packages', side_effect=PackageStepReached) as packages, redirect_stdout(io.StringIO()):
                        disk.return_value.free = 20 * 1024**3
                        with self.assertRaises(PackageStepReached if accepted else manager.InstallationError) as raised:
                            manager.install(config)
                        self.assertEqual(packages.called, accepted)
                        if not accepted:
                            self.assertIn(f'{nominal} GiB-class', str(raised.exception))
                            self.assertIn('detected:', str(raised.exception))
                        self.assertEqual(config['steps'], {})

    def test_memory_allowance_does_not_bypass_free_disk_guard(self):
        with patch('manager.run', return_value=''), patch.object(Path, 'read_text', return_value='MemTotal: 3984588 kB\n'), \
                patch('manager.shutil.disk_usage') as disk, patch('manager.install_packages') as packages:
            disk.return_value.free = 9 * 1024**3
            with self.assertRaisesRegex(manager.InstallationError, '10 GiB free disk'):
                manager.install({'steps': {}, 'environments': {'dev': {}}})
            packages.assert_not_called()

    def test_first_run_generates_all_independent_secrets_and_no_public_credentials(self):
        root = self.write('dev', first_run={'phone': '+989100000001', 'password': 'not-an-example-password'})
        values = manager.load_env(root / 'runtime.env')
        self.assertEqual(values['DEV_WORKSPACE_PATH'], str(root / 'workspace'))
        self.assertEqual(values['APP_ORIGINS'].split(','), [values[f'PUBLIC_{app}_URL'] for app in ['WEB', 'APP', 'DASHBOARD']])
        self.assertEqual(values['TRUSTED_PROXIES'], '127.0.0.1/32,172.30.33.1/32')
        auth = [(root / 'secrets' / name).read_text() for name in ['jwt_access_secret', 'refresh_token_pepper', 'otp_pepper']]
        self.assertEqual(len(set(auth)), 3)
        self.assertTrue(all(len(base64.urlsafe_b64decode(value + '=' * (-len(value) % 4))) >= 32 for value in auth))
        for name in ['sms_credential_encryption_key', 'payment_credential_encryption_key']:
            self.assertEqual(len(base64.b64decode((root / 'secrets' / name).read_text(), validate=True)), 32)
        self.assertEqual((root / 'secrets/payment_credential_decryption_keys').read_text(), '')
        self.assertNotIn('not-an-example-password', (root / 'runtime.env').read_text())
        if os.name != 'nt':
            self.assertEqual((root / 'secrets/otp_pepper').stat().st_mode & 0o777, 0o600)

    def test_retry_preserves_secrets_custom_runtime_and_first_admin_password(self):
        root = self.write('dev', first_run={'password': 'first-password'})
        before = {path.name: path.read_bytes() for path in (root / 'secrets').iterdir()}
        (root / 'runtime.env').write_text((root / 'runtime.env').read_text().replace('LOG_LEVEL=info', 'LOG_LEVEL=warn'))
        self.write('dev', first_run={'password': 'replacement-password'})
        self.assertEqual(before, {path.name: path.read_bytes() for path in (root / 'secrets').iterdir()})
        self.assertEqual(manager.load_env(root / 'runtime.env')['LOG_LEVEL'], 'warn')
        self.assertEqual(json.loads((root / 'bootstrap/first-run.json').read_text())['password'], 'first-password')

    def test_reconfigure_preserves_main_domain_callback_and_updates_api_default(self):
        for custom in (False, True):
            with self.subTest(custom=custom):
                spec = self.config['environments']['dev']
                root = Path(spec['home']) / 'mushroom/dev'
                manager.write_environment(self.config, 'dev', base=root)
                values = manager.load_env(root / 'runtime.env')
                callback = 'https://merchant.example.test/v1/payments/providers/sadad/callback'
                values['SADAD_RETURN_URL'] = callback if custom else values['PUBLIC_API_URL'] + '/v1/payments/providers/sadad/callback'
                manager.atomic_write(root / 'runtime.env', ''.join(f'{k}={v}\n' for k, v in values.items()))
                def answer(label, default='', *args, **kwargs):
                    return 'new-api.example.test' if label == 'dev api hostname' else default
                with patch('manager.ask', side_effect=answer), patch('manager.check_dns'), patch('manager.save'), patch('manager.github_handoff'), patch.object(manager.os, 'chown', create=True), redirect_stdout(io.StringIO()):
                    manager.configure(self.config, 'dev')
                saved = manager.load_env(root / 'runtime.env')
                expected = callback if custom else 'https://new-api.example.test/v1/payments/providers/sadad/callback'
                self.assertEqual(saved['SADAD_RETURN_URL'], expected)
                self.assertEqual(saved['PUBLIC_API_URL'], 'https://new-api.example.test')

    def test_completed_bootstrap_is_not_recreated(self):
        root = self.write('dev')
        (root / 'bootstrap/complete').touch()
        self.write('dev', first_run={'password': 'new-password'})
        self.assertFalse((root / 'bootstrap/first-run.json').exists())

    def test_missing_established_encryption_secret_is_not_regenerated(self):
        root = self.write('dev')
        missing = root / 'secrets/payment_credential_encryption_key'
        missing.unlink()
        with self.assertRaisesRegex(manager.InstallationError, 'automatic regeneration is refused'):
            self.write('dev')
        self.assertFalse(missing.exists())

    def test_cross_environment_values_and_credentials_do_not_overlap(self):
        dev = self.write('dev')
        staging = self.write('staging')
        first, second = manager.load_env(dev / 'runtime.env'), manager.load_env(staging / 'runtime.env')
        for name in ['COMPOSE_PROJECT_NAME', 'MUSHROOM_ENV_ROOT', 'POSTGRES_DB', 'POSTGRES_USER', 'API_PORT', 'PUBLIC_WEB_URL']:
            self.assertNotEqual(first[name], second[name])
        for name in manager.SECRET_NAMES:
            if name.endswith('_decryption_keys'):
                continue
            self.assertNotEqual((dev / 'secrets' / name).read_bytes(), (staging / 'secrets' / name).read_bytes())

    def test_production_requires_external_tls_database_and_creates_no_local_postgres(self):
        with self.assertRaises(manager.InstallationError):
            self.write('production', db_url='postgresql://user:password@postgres:5432/main')
        root = self.write('production', db_url='postgresql://user:encoded%40password@db.example.test/main?sslmode=require')
        self.assertFalse((root / 'secrets/postgres_password').exists())
        self.assertNotIn('POSTGRES_USER', manager.load_env(root / 'runtime.env'))
        self.assertNotIn('POSTGRES_DB', manager.load_env(root / 'runtime.env'))
        self.assertNotIn('db.example.test', (root / 'runtime.env').read_text())

    def test_policy_hash_and_environment_are_checked_before_copy(self):
        body = 'Reviewed fixture, not legal content.'
        document = {'schemaVersion': 1, 'policyKey': 'MEDICAL_INTAKE_PROCESSING', 'versionNumber': 1,
                    'locale': 'fa-IR', 'title': 'Fixture', 'body': body,
                    'contentHash': hashlib.sha256(body.encode()).hexdigest(), 'allowedEnvironments': ['production']}
        path = self.root / 'policy.json'
        path.write_text(json.dumps(document))
        self.assertEqual(manager.validate_policy(path, 'production'), document)
        with self.assertRaises(manager.InstallationError):
            manager.validate_policy(path, 'staging')
        document['body'] += 'tampered'
        path.write_text(json.dumps(document))
        with self.assertRaises(manager.InstallationError):
            manager.validate_policy(path, 'production')

    def test_hostnames_and_urls_reject_shell_and_caddy_injection(self):
        for value in ['https://example.test', 'example.test {', 'a.example.test\nfoo', '-bad.example.test', 'example.test;id', 'a..test']:
            with self.subTest(value=value), self.assertRaises(manager.InstallationError):
                manager.hostname(value)
        for value in ['postgresql://u:p@db/x\nPGPASSWORD=bad', 'postgresql://u:$bad@db/x', 'http://u:p@db/x', 'postgresql://u:p%0APGHOST=bad@db/x']:
            with self.subTest(value=value), self.assertRaises(manager.InstallationError):
                manager.database_url(value)

    def test_atomic_write_preserves_old_contents_on_replace_failure(self):
        path = self.root / 'state'
        path.write_text('old')
        with patch.object(manager.os, 'replace', side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                manager.atomic_write(path, 'new')
        self.assertEqual(path.read_text(), 'old')
        self.assertEqual(list(self.root.glob('.mushroom-*')), [])

    @unittest.skipIf(os.name == 'nt', 'POSIX symlink/permission behavior')
    def test_atomic_write_rejects_symlink(self):
        original = self.root / 'original'
        original.write_text('unchanged')
        link = self.root / 'link'
        link.symlink_to(original)
        with self.assertRaises(manager.InstallationError):
            manager.atomic_write(link, 'replacement')
        self.assertEqual(original.read_text(), 'unchanged')

    def test_subprocess_failures_do_not_expose_credentials(self):
        with patch.object(manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], 3, 'SECRET', 'SECRET')):
            with self.assertRaises(manager.InstallationError) as error:
                manager.run(['docker', 'SECRET'], sensitive=True)
            self.assertNotIn('SECRET', str(error.exception))

    def test_archive_contains_only_allowlisted_files_and_no_secrets_or_test_outputs(self):
        archive = build.build(self.root / 'installer.tar.gz')
        with tarfile.open(archive) as value:
            names = value.getnames()
            self.assertEqual(set(names), {'mushroom-installer/' + name for name in build.FILES})
            self.assertFalse(any(name.endswith('/.env') or '/secrets/' in name or '/dist/' in name for name in names))
            relocated = self.root / 'relocated'
            value.extractall(relocated, filter='data')
            process = subprocess.run([sys.executable, '-B', str(relocated / 'mushroom-installer/installation/manager.py'), '--help'], capture_output=True)
            self.assertEqual(process.returncode, 0)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        self.assertTrue(archive.with_suffix('.gz.sha256').read_text().startswith(digest))

    def test_unknown_environment_state_cannot_control_compose_outside_release_root(self):
        spec = self.config['environments']['production']
        root = Path(spec['home']) / 'mushroom/production/state'
        root.mkdir(parents=True)
        (root / 'current').write_text('/tmp/foreign-release')
        with self.assertRaises(manager.InstallationError):
            manager.compose_command(self.config, 'production')

    def test_panel_compose_uses_analytics_overlay_from_active_release(self):
        home = Path(self.config['environments']['production']['home'])
        root = home / 'mushroom/production'
        release = root / 'releases/current'
        release.mkdir(parents=True)
        (root / 'state').mkdir()
        (root / 'state/current').write_text(str(release))
        (release / 'compose.yaml').touch()
        overlay = release / 'analytics.compose.yaml'

        self.assertNotIn(overlay, manager.compose_command(self.config, 'production'))
        (release / 'product-media.compose.yaml').touch()
        overlay.touch()
        command = manager.compose_command(self.config, 'production')
        self.assertEqual(command[-4:], ['--file', release / 'product-media.compose.yaml', '--file', overlay])

    def test_restore_rejects_real_database_without_running_commands(self):
        target = self.root / 'target.env'
        target.write_text('postgresql://u:p@db.example.test/production?sslmode=require')
        with patch.object(manager, 'run') as run:
            with self.assertRaises(manager.InstallationError):
                manager.restore(self.config, 'production', 'fixture.dump.age', target)
            run.assert_not_called()

    def test_dns_waits_instead_of_claiming_success_for_proxy_or_unrelated_ipv6(self):
        with patch.object(manager.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('203.0.113.99', 443))]):
            with self.assertRaisesRegex(manager.InstallationError, 'DNS pending'):
                manager.check_dns(self.config)

    def test_firewall_preserves_sshd_and_socket_management_ports_before_enable(self):
        calls = []
        def command(args, **kwargs):
            calls.append(args)
            if args[0] == 'ss':
                return 'LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=10,fd=3))\n'
            if args[0] == 'sshd':
                return 'port 22\nport 2222\n'
            if args[0] == 'systemctl':
                return '[::]:2222 (Stream)'
            return ''
        with patch.object(manager, 'run', side_effect=command):
            manager.firewall(self.config)
        enable = calls.index(['ufw', '--force', 'enable'])
        for port in ['22', '2222', '80', '443']:
            self.assertLess(calls.index(['ufw', 'allow', f'{port}/tcp']), enable)

    def test_firewall_rejects_wrong_service_port_without_mutation(self):
        self.config['sshPort'] = '443'
        with patch.object(manager, 'run', side_effect=['LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("caddy"))', 'port 22\n', '']) as run:
            with self.assertRaisesRegex(manager.InstallationError, 'firewall unchanged'):
                manager.firewall(self.config)
        self.assertFalse(any(call.args[0][0] == 'ufw' for call in run.call_args_list))

    def test_missing_compose_is_installed_without_replacing_existing_docker_engine(self):
        calls = []
        def command(args, **kwargs):
            calls.append(args)
            if args[0] == 'apt-cache':
                return '  Candidate: 2.24.6\n'
            if args[:2] == ['apt-get', '-s']:
                return 'Inst docker-compose-plugin (fixture)\n'
            return ''
        with patch.object(manager, 'ubuntu_suite', return_value='noble'), \
             patch.object(manager, 'run', side_effect=command), patch.object(manager.shutil, 'which', return_value='/usr/bin/docker'), \
             patch.object(manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)):
            manager.install_packages()
        self.assertIn(['apt-get', 'install', '-y', '--no-remove', '--no-install-recommends', 'docker-compose-plugin'], calls)
        self.assertFalse(any('docker-ce' in args for args in calls))

    def test_compose_installation_refuses_to_remove_existing_engine(self):
        calls = []
        def command(args, **kwargs):
            calls.append(args)
            if args[0] == 'apt-cache':
                return '  Candidate: 2.24.6\n'
            if args[:2] == ['apt-get', '-s']:
                return 'Remv docker.io\nInst docker-compose-plugin\n'
            return ''
        with patch.object(manager, 'ubuntu_suite', return_value='resolute'), \
             patch.object(manager, 'run', side_effect=command), patch.object(manager.shutil, 'which', return_value='/usr/bin/docker'), \
             patch.object(manager.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1)):
            with self.assertRaisesRegex(manager.InstallationError, 'preserved'):
                manager.install_packages()
        self.assertNotIn(['apt-get', 'install', '-y', '--no-remove', '--no-install-recommends', 'docker-compose-plugin'], calls)

    def test_only_supported_ubuntu_release_and_codename_pairs_select_a_suite(self):
        for version, suite in (('24.04', 'noble'), ('26.04', 'resolute')):
            with self.subTest(version=version), patch.object(manager.updater.platform, 'freedesktop_os_release',
                    return_value={'ID': 'ubuntu', 'VERSION_ID': version, 'VERSION_CODENAME': suite}):
                self.assertEqual(manager.ubuntu_suite(), suite)
        for release in (
            {'ID': 'mint', 'ID_LIKE': 'ubuntu', 'VERSION_ID': '26.04', 'VERSION_CODENAME': 'resolute'},
            {'ID': 'ubuntu', 'VERSION_ID': '26.04', 'VERSION_CODENAME': 'noble'},
            {'ID': 'ubuntu', 'VERSION_ID': '25.10', 'VERSION_CODENAME': 'questing'},
        ):
            with self.subTest(release=release), patch.object(manager.updater.platform, 'freedesktop_os_release', return_value=release):
                with self.assertRaises(manager.InstallationError):
                    manager.ubuntu_suite()

    def test_network_allocator_avoids_existing_routes_and_keeps_prior_choices(self):
        def command(args, **kwargs):
            if args[:3] == ['docker', 'network', 'ls']:
                return 'fixture-network\n'
            if args[:3] == ['docker', 'network', 'inspect']:
                return json.dumps([{'Name': 'another-project', 'IPAM': {'Config': [{'Subnet': '172.30.33.0/24'}]}}])
            return json.dumps([{'dst': '172.30.40.0/24', 'dev': 'eth1'}])
        with patch.object(manager, 'run', side_effect=command), patch.object(manager, 'STATE', self.root):
            manager.allocate_networks(self.config)
            self.assertEqual(self.config['environments']['dev']['subnet'], '172.30.41.0/24')
            manager.allocate_networks(self.config)
            self.assertEqual(self.config['environments']['dev']['subnet'], '172.30.41.0/24')

    def test_network_allocator_handles_docker_default_networks_with_null_ipam(self):
        networks = [{'Name': 'host', 'IPAM': {'Config': None}},
                    {'Name': 'none', 'IPAM': {'Config': []}},
                    {'Name': 'missing-config', 'IPAM': {}},
                    {'Name': 'null-ipam', 'IPAM': None}, {'Name': 'missing-ipam'},
                    {'Name': 'bridge', 'IPAM': {'Config': [{'Subnet': '172.17.0.0/16'}]}},
                    {'Name': 'foreign', 'IPAM': {'Config': [{'Subnet': '172.30.33.0/24'},
                                                         {'Subnet': 'fd00::/64'}]}}]
        def command(args, **kwargs):
            if args[:3] == ['docker', 'network', 'ls']:
                return 'fixture-network\n'
            if args[:3] == ['docker', 'network', 'inspect']:
                return json.dumps(networks)
            self.assertEqual(args, ['ip', '-json', '-4', 'route', 'show'])
            return '[]'
        with patch.object(manager, 'run', side_effect=command) as commands, patch.object(manager, 'STATE', self.root):
            manager.allocate_networks(self.config)
            first = {name: spec['subnet'] for name, spec in self.config['environments'].items()}
            manager.allocate_networks(self.config)
        self.assertEqual(first['dev'], '172.30.40.0/24')
        self.assertEqual(len(set(first.values())), 3)
        self.assertEqual(first, {name: spec['subnet'] for name, spec in self.config['environments'].items()})
        self.assertEqual(json.loads((self.root / 'installation.json').read_text())['environments']['dev']['subnet'], first['dev'])
        self.assertFalse(any(call.args[0][0:3] in [['docker', 'network', 'rm'], ['docker', 'network', 'create']] for call in commands.call_args_list))

    def test_cli_redacts_unexpected_errors_but_preserves_argparse_exit(self):
        with patch.object(manager, 'main', side_effect=TypeError('private-value')), redirect_stderr(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as raised:
                manager.cli()
        self.assertEqual(raised.exception.code, 1)
        self.assertIn('TypeError', output.getvalue())
        self.assertNotIn('private-value', output.getvalue())
        self.assertNotIn('Traceback', output.getvalue())
        with patch.object(manager, 'main', side_effect=SystemExit(2)), redirect_stderr(io.StringIO()) as output:
            with self.assertRaises(SystemExit) as raised:
                manager.cli()
        self.assertEqual(raised.exception.code, 2)
        self.assertEqual(output.getvalue(), '')

    def test_port_allocator_avoids_existing_services_without_stopping_them(self):
        with patch.object(manager, 'run', return_value='LISTEN 0 128 127.0.0.1:3303 0.0.0.0:*\n'), \
             patch.object(manager, 'STATE', self.root):
            manager.allocate_ports(self.config)
        self.assertEqual(self.config['environments']['dev']['basePort'], 3400)
        root = self.write('dev')
        self.assertEqual(manager.load_env(root / 'runtime.env')['API_PORT'], '127.0.0.1:3403')

    @unittest.skipIf(os.name == 'nt', 'requires Linux file ownership')
    def test_failed_database_switch_restores_old_connection(self):
        environment = 'staging'
        self.config['environments'][environment]['home'] = str(self.root)
        root = self.root / 'mushroom/staging'
        state = root / 'state'
        state.mkdir(parents=True)
        (state / 'deploy.lock').touch()
        (state / 'recovery-lock-compatible').touch()
        source = root / 'secrets/database_url'
        manager.atomic_write(source, 'postgresql://app:fixture@postgres/mushroom_staging')
        private = self.root / 'private'
        private.mkdir()
        maintenance = state / 'database-maintenance'
        calls = []

        def compose_run(command, **kwargs):
            calls.append(command)
            if 'up' in command:
                self.assertTrue(maintenance.exists())
                self.assertIn('/mushroom_staging', source.read_text())
                self.assertNotIn('_restore_test', source.read_text())

        with patch.object(manager, 'STATE', private), \
             patch.object(manager, 'compose_command', return_value=['compose']), \
             patch.object(manager, 'configure_proxy'), \
             patch.object(manager, 'run', side_effect=compose_run), \
             patch.object(manager, 'check_recovery_schema',
                          side_effect=manager.InstallationError('migration mismatch')):
            manager.atomic_write(manager.recovery_record(environment, 'candidate'),
                                 'postgresql://app:fixture@postgres/mushroom_staging_restore_test')
            with self.assertRaisesRegex(manager.InstallationError, 'migration mismatch'):
                manager.activate_application_recovery(self.config, environment, 'candidate')
            self.assertFalse(manager.recovery_record(environment, 'in-progress').exists())
        self.assertFalse(maintenance.exists())
        self.assertEqual(calls[0], ['compose', 'stop', 'api'])
        self.assertTrue(source.read_text().endswith('/mushroom_staging'))

    def test_failed_backup_never_records_success_or_leaves_plaintext(self):
        import contextlib
        state = self.root / 'state'
        (state / 'backup-keys').mkdir(parents=True)
        (state / 'backup-keys/production.key').write_text('fixture private key')
        # Redirect only the fixed backup destination into this disposable fixture.
        original_path = manager.Path
        def path(value):
            return self.root / 'backups' if str(value) == '/var/backups/mushroom' else original_path(value)
        (self.root / 'backups/production').mkdir(parents=True)
        with patch.object(manager, 'STATE', state), patch.object(manager, 'Path', side_effect=path), \
             patch.object(manager, 'run', return_value='age1fixture'), \
             patch.object(manager, 'pg_client', return_value=contextlib.nullcontext((['fixture-pg'], []))), \
             patch.object(manager, 'binary_pipeline', side_effect=manager.InstallationError('fixture failure')):
            with self.assertRaises(manager.InstallationError):
                manager.backup(self.config, 'production')
        self.assertFalse((self.root / 'backups/production/last-success').exists())
        self.assertEqual(list((self.root / 'backups/production').iterdir()), [])

    def test_binary_pipeline_rejects_a_failed_producer_even_if_consumer_succeeds(self):
        with self.assertRaises(manager.InstallationError):
            manager.binary_pipeline([sys.executable, '-c', 'import sys;sys.stdout.write("partial");sys.exit(2)'],
                                    [sys.executable, '-c', 'import sys;sys.stdin.buffer.read()'])

    def test_proxy_preserves_existing_files_if_validation_fails(self):
        directory = self.root / 'caddy'
        directory.mkdir()
        main = directory / 'Caddyfile'
        default = ':80 {\n root * /usr/share/caddy\n file_server\n}\n'
        main.write_text(default)
        sites = directory / 'mushroom.caddy'
        sites.write_text('previous config')
        with patch.object(manager, 'run', side_effect=manager.InstallationError('fixture validation failure')):
            with self.assertRaises(manager.InstallationError):
                manager.configure_proxy(self.config, directory)
        self.assertEqual(main.read_text(), default)
        self.assertEqual(sites.read_text(), 'previous config')

    def test_proxy_will_not_replace_foreign_sites(self):
        directory = self.root / 'caddy'
        directory.mkdir()
        main = directory / 'Caddyfile'
        main.write_text('foreign.example.test { reverse_proxy localhost:8080 }')
        with patch.object(manager, 'run') as run:
            with self.assertRaisesRegex(manager.InstallationError, 'preserved'):
                manager.configure_proxy(self.config, directory)
            run.assert_not_called()
        self.assertFalse((directory / 'mushroom.caddy').exists())

    @unittest.skipUnless(shutil.which('caddy'), 'Caddy validation is exercised in Ubuntu CI')
    def test_real_caddy_validates_generated_tls_and_chat_event_proxy_configuration(self):
        directory = self.root / 'caddy'
        directory.mkdir()
        (directory / 'Caddyfile').write_text(':80 {\n root * /usr/share/caddy\n file_server\n}\n')
        original = manager.run
        def command(args, **kwargs):
            if args[0] == 'caddy':
                return original(args, **kwargs, env={**os.environ, 'XDG_DATA_HOME': str(self.root / 'data'),
                                                      'XDG_CONFIG_HOME': str(self.root / 'config')})
            self.assertEqual(args[0], 'systemctl')
            return ''
        with patch.object(manager, 'run', side_effect=command):
            manager.configure_proxy(self.config, directory)
        source = (directory / 'mushroom.caddy').read_text()
        self.assertIn('reverse_proxy 127.0.0.1:3303', source)
        self.assertNotIn('/xmpp-websocket', source)
        self.assertIn('tls ops@example.test', source)

    @unittest.skipUnless(shutil.which('age') and shutil.which('age-keygen'), 'age tools are tested in the Ubuntu installer CI job')
    def test_encrypted_backup_roundtrip_with_real_age_and_tamper_detection(self):
        import contextlib
        state = self.root / 'state'
        (state / 'backup-keys').mkdir(parents=True)
        key = state / 'backup-keys/production.key'
        subprocess.run(['age-keygen', '-o', str(key)], check=True, capture_output=True)
        original_path = manager.Path
        def path(value):
            return self.root / 'backups' if str(value) == '/var/backups/mushroom' else original_path(value)
        directory = self.root / 'backups/production'
        directory.mkdir(parents=True)
        previous = directory / '20000101T000000Z-00000000.dump.age'
        previous.write_bytes(b'old synthetic encrypted fixture')
        os.utime(previous, (0, 0))
        foreign = directory / 'operator-owned.dump.age'
        foreign.write_bytes(b'preserve operator fixture')
        fixture = 'Private fixture dump bytes; never store as plaintext.'
        with patch.object(manager, 'STATE', state), patch.object(manager, 'Path', side_effect=path), \
             patch.object(manager, 'pg_client', return_value=contextlib.nullcontext(([sys.executable, '-c', f'print({fixture!r})', '--'], []))), \
             redirect_stdout(io.StringIO()):
            manager.backup(self.config, 'production')
        self.assertFalse(previous.exists())
        self.assertTrue(foreign.exists())
        archive = next(path for path in directory.glob('*.dump.age') if path != foreign)
        self.assertNotIn(fixture.encode(), archive.read_bytes())
        result = subprocess.run(['age', '-d', '-i', str(key), str(archive)], check=True, capture_output=True)
        self.assertEqual(result.stdout, fixture.encode() + b'\n')
        self.assertTrue((directory / 'last-success').exists())
        archive.write_bytes(archive.read_bytes()[:-10])
        corrupted = subprocess.run(['age', '-d', '-i', str(key), str(archive)], capture_output=True)
        self.assertNotEqual(corrupted.returncode, 0)


    def test_panel_refuses_non_interactive_terminal_without_running_actions(self):
        with patch.object(manager.sys, 'stdin', io.StringIO('1\nq\n')), \
                patch.object(manager, 'run_panel') as runner:
            with self.assertRaisesRegex(manager.InstallationError, 'interactive terminal'):
                manager.panel(self.config)
            runner.assert_not_called()

    def test_panel_renders_state_without_exposing_secret_values(self):
        environment_root = Path(self.config['environments']['dev']['home']) / 'mushroom/dev'
        manager.write_environment(self.config, 'dev', base=environment_root)
        secret = (environment_root / 'secrets/jwt_access_secret').read_text().strip()
        text = manager.render_panel(self.config, manager.panel_menu(self.config))
        self.assertIn('dev', text)
        self.assertIn('prepared', text)
        self.assertIn('[q] quit', text)
        self.assertIn('Doctor checks', text)
        self.assertIn('╔', text)
        self.assertIn('ENVIRONMENT', text)
        self.assertIn('OPERATIONS', text)
        self.assertIn('CONFIGURATION & DEPLOYMENT', text)
        self.assertIn('* Requires typed confirmation', text)
        self.assertNotIn(secret, text)
        operations = text.split('OPERATIONS', 1)[1].split('CONFIGURATION & DEPLOYMENT', 1)[0]
        visible_keys = [int(value) for value in re.findall(r'\[(\d+)\]', operations)]
        self.assertEqual(visible_keys, sorted(visible_keys))

    def test_panel_menu_keys_are_unique_and_storage_selects_an_environment(self):
        menu = manager.panel_menu(self.config)
        self.assertEqual(len({action.key for action in menu}), len(menu))
        self.assertTrue(all(callable(action.handler) and action.label for action in menu))
        self.assertTrue(any(action.handler is manager.panel_storage for action in menu))
        self.assertTrue(any(action.handler is manager.panel_bale for action in menu))
        self.assertTrue(any(action.handler is manager.panel_bale_webhook and action.destructive for action in menu))
        production_only = {'environments': {'production': self.config['environments']['production']}}
        self.assertTrue(any(action.handler is manager.panel_storage
                            for action in manager.panel_menu(production_only)))
        self.assertFalse(any(action.handler in (manager.panel_bale, manager.panel_bale_webhook)
                             for action in manager.panel_menu(production_only)))

    def test_panel_dispatches_only_listed_actions_and_writes_audit_log(self):
        calls = []
        action = manager.PanelAction('1', 'fixture action',
                                     lambda config, environment=None: calls.append(environment))
        answers = iter(['9', '1', 'q'])
        output = io.StringIO()
        with patch.object(manager, 'STATE', self.root):
            manager.run_panel(self.config, actions=[action], reader=lambda prompt: next(answers),
                              emit=lambda text: output.write(text))
        self.assertEqual(calls, [None])
        self.assertIn('Unknown selection: 9', output.getvalue())
        log = (self.root / 'panel.log').read_text(encoding='utf-8')
        self.assertIn('action=1 environment=-', log)
        self.assertNotIn('jwt', log)
        if os.name != 'nt':
            self.assertEqual((self.root / 'panel.log').stat().st_mode & 0o777, 0o600)

    def test_panel_destructive_action_needs_exact_typed_confirmation(self):
        calls = []
        action = manager.PanelAction('7', 'fixture restart',
                                     lambda config, environment=None: calls.append(environment), True, True)
        answers = iter(['7', 'dev', 'wrong', '7', 'dev', 'dev', 'q'])
        with patch.object(manager, 'STATE', self.root), patch.object(manager, 'panel_audit') as audit:
            manager.run_panel(self.config, actions=[action], reader=lambda prompt: next(answers),
                              emit=lambda text: None)
        self.assertEqual(calls, ['dev'])
        self.assertEqual(audit.call_count, 1)

    def test_panel_environment_choice_is_canonical_and_rejects_injection(self):
        self.assertEqual(manager.choose_environment(self.config, lambda prompt: 'DEV'), 'dev')
        self.assertIsNone(manager.choose_environment(self.config, lambda prompt: ''))
        with self.assertRaises(manager.InstallationError):
            manager.choose_environment(self.config, lambda prompt: 'dev; rm -rf /')

    def test_compose_command_uses_selected_users_home(self):
        compose = (Path(self.config['environments']['dev']['home']) /
                   'mushroom/dev/workspace/deploy/vps/compose.dev.yaml')
        compose.parent.mkdir(parents=True)
        compose.touch()
        command = manager.compose_command(self.config, 'dev')
        self.assertEqual(command[:12], ['runuser', '-u', 'mushroom-deploy', '--', 'sh', '-c',
                                       'cd "$1" || exit 1; shift; exec "$@"', 'mushroom-compose',
                                       self.config['environments']['dev']['home'], 'env',
                                       f"HOME={self.config['environments']['dev']['home']}",
                                       'USER=mushroom-deploy'])
        self.assertIn('LOGNAME=mushroom-deploy', command)

    def test_log_menu_selects_live_service_and_returns_after_interrupt(self):
        answers = iter(['2', '1', '0'])
        calls = []
        def execute(args, **kwargs):
            calls.append(args)
            if kwargs.get('capture'):
                return 'api\nweb\n'
            raise KeyboardInterrupt
        with patch.object(manager, 'compose_command', return_value=['docker']), patch.object(manager, 'run', side_effect=execute):
            manager.panel_logs(self.config, 'dev', reader=lambda _: next(answers), emit=lambda _: None)
        self.assertEqual(calls[1], ['docker', 'logs', '--tail', '100', '--follow', 'api'])

    def test_log_menu_recent_all_services(self):
        answers = iter(['1', '2', '', '0'])
        with patch.object(manager, 'compose_command', return_value=['docker']), patch.object(manager, 'run', side_effect=['api\nweb\n', '']) as run:
            manager.panel_logs(self.config, 'dev', reader=lambda _: next(answers), emit=lambda _: None)
        self.assertEqual(run.call_args_list[1].args[0], ['docker', 'logs', '--tail', '100'])

    def test_panel_exits_cleanly_on_end_of_input(self):
        def reader(prompt):
            raise EOFError()
        with patch.object(manager, 'STATE', self.root):
            manager.run_panel(self.config, actions=[], reader=reader, emit=lambda text: None)

    def test_docker_log_rotation_defaults_and_preserves_existing_file(self):
        target = self.root / 'daemon.json'
        with patch.object(manager, 'run') as run:
            self.assertTrue(manager.configure_docker_logging(target))
        self.assertEqual(run.call_args.args[0], ['systemctl', 'restart', 'docker'])
        self.assertEqual(json.loads(target.read_text(encoding='utf-8')),
                         {'log-driver': 'json-file', 'log-opts': {'max-size': '10m', 'max-file': '5'}})
        target.write_text('{"operator": true}', encoding='utf-8')
        with patch.object(manager, 'run') as run:
            self.assertFalse(manager.configure_docker_logging(target))
        self.assertEqual(target.read_text(encoding='utf-8'), '{"operator": true}')
        run.assert_not_called()
        deferred = self.root / 'daemon-deferred.json'
        with patch.object(manager, 'run') as run, redirect_stdout(io.StringIO()):
            self.assertTrue(manager.configure_docker_logging(deferred, restart=False))
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
