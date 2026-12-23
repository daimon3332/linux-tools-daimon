from source import read_source
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = read_source(ROOT)
BASH = os.environ.get('BASH_BIN', '/bin/bash')


def function(name):
    start = re.search(r'(?m)^' + name + r'\(\) \{\n', SOURCE)
    # config_nginx contains a heredoc whose server block also closes at column 0.
    body = SOURCE.index('nginx 配置检测失败', start.end()) if name == 'config_nginx' else start.end()
    return SOURCE[start.start():SOURCE.index('\n}\n', body) + 2]


class Base(unittest.TestCase):
    def setUp(self):
        (ROOT / '.tmp').mkdir(exist_ok=True)
        holder = tempfile.TemporaryDirectory(dir=ROOT / '.tmp')
        self.addCleanup(holder.cleanup)
        self.work = Path(holder.name)

    def run_bash(self, names, script, stdin='', replace=()):
        body = '\n'.join(function(name) for name in names) + '\n' + script
        for old, new in replace:
            body = body.replace(old, new)
        entry = self.work / 'entry.sh'
        entry.write_bytes(body.encode())
        return subprocess.run([BASH, entry.as_posix()], input=stdin.encode(), capture_output=True, timeout=30,
                              env=dict(os.environ, WORK=self.work.as_posix()))


class SavedConnections(Base):
    def delete(self, number):
        saved = self.work / 'connections'
        saved.write_bytes(b'a|h1|root|22|x\nb|h2|root|22|y\nc|h3|root|22|z\n')
        self.run_bash(['saved_connection', 'delete_connection'],
                      'CONFIG_FILE="$WORK/connections"; KEY_DIR="$WORK/keys"; delete_connection\n', number + '\n')
        return [line.split('|')[0] for line in saved.read_text().splitlines()]

    def test_only_one_existing_number_is_deleted(self):
        self.assertEqual(self.delete('2'), ['a', 'c'])
        for number in ('', '0', '4', '1,3', '$', '1d;2', '/a/', '-1'):
            with self.subTest(number=number):
                self.assertEqual(self.delete(number), ['a', 'b', 'c'])


class PackageRemoval(Base):
    def remove(self, *packages):
        return self.run_bash(['package_installed', 'remove'], r'''
command() { [ "$1" = -v ] && { [ "$2" = apt ]; return; }; builtin command "$@"; }
dpkg-query() { case "$3" in good|stuck) echo installed ;; gone) echo not-installed ;; *) return 1 ;; esac; }
apt() { echo "purge $3" >> "$WORK/calls"; [ "$3" != stuck ]; }
remove ''' + ' '.join(packages) + '\n')

    def test_missing_packages_are_skipped_and_failures_reported(self):
        self.assertEqual(self.remove('good', 'gone', 'unknown').returncode, 0)
        self.assertEqual((self.work / 'calls').read_text(), 'purge good\n')
        self.assertEqual(self.remove('stuck', 'good').returncode, 1)

    def test_docker_data_kept_when_removal_fails(self):
        script = r'''
root_use() { :; }; docker() { :; }; getent() { return 1; }
rm() { echo "rm $*" >> "$WORK/calls"; }
command() { [ "$1" = -v ] && { [ "$2" != dockerd ] || [ "$ENGINE" = left ]; return; }; builtin command "$@"; }
remove() { [ "$ENGINE" != failed ]; }
for ENGINE in failed left; do docker_uninstall_environment && exit 9; done
[ ! -e "$WORK/calls" ] || exit 8
ENGINE=gone; docker_uninstall_environment
'''
        result = self.run_bash(['docker_uninstall_environment'], script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('/var/lib/docker', (self.work / 'calls').read_text())


class UserCronScripts(Base):
    def test_only_generated_scripts_are_regenerated(self):
        (self.work / 'mine.sh').write_bytes(b'#!/bin/bash\necho mine\n')
        (self.work / 'made.sh').write_bytes(b'#!/bin/bash\n# DAIMON_CHAIN_BACKUP_VERSION=1\nTASK_KIND="root"\n')
        # A generated script of a kind this version cannot write must be kept.
        (self.work / 'old.sh').write_bytes(b'#!/bin/bash\n# DAIMON_CHAIN_BACKUP_VERSION=1\nTASK_KIND="other"\n')
        result = self.run_bash(['crontab_sync_user_script', 'crontab_sync_script_content_ok'], r'''
crontab_sync_user_script custom "$WORK/mine.sh" || exit 1
crontab_sync_script_content_ok custom "$WORK/mine.sh" || exit 2
crontab_sync_user_script custom "$WORK/made.sh" && exit 3
crontab_sync_user_script root "$WORK/mine.sh" && exit 4
crontab_sync_user_script custom "$WORK/old.sh" || exit 5
exit 0
''')
        self.assertEqual(result.returncode, 0, result.stderr)


class DockerPortRules(Base):
    STUBS = r'''
DAIMON_SCRIPT_DIR="$WORK/scripts"
daimon_require_cmd() { :; }; check_crontab_installed() { :; }
docker() {
    case "$1" in
        port) [ "$2" = web ] && printf '80/tcp -> 0.0.0.0:8080\n80/tcp -> [::]:8080\n53/udp -> 0.0.0.0:5353\n' ;;
        inspect) echo "172.17.0.2 172.18.0.2 " ;;
    esac
}
rsync_cron_read() { cat "$WORK/cron"; }
crontab() { cat > "$WORK/cron"; }
iptables() {
    [ "$1" = -w ] && shift
    local op="$1"; shift
    case "$op" in
        -nL) return 0 ;;
        -S) sed 's/^/-A DOCKER-USER /' "$WORK/rules" ;;
        -C) shift; grep -qxF -- "$*" "$WORK/rules" ;;
        -I) shift; { printf '%s\n' "$*"; cat "$WORK/rules"; } > "$WORK/r" && mv "$WORK/r" "$WORK/rules" ;;
        -D) shift; grep -qxF -- "$*" "$WORK/rules" || return 1; grep -vxF -- "$*" "$WORK/rules" > "$WORK/r"; mv "$WORK/r" "$WORK/rules" ;;
    esac
}
'''
    NAMES = ['docker_published_ports', 'docker_port_rule', 'docker_port_rules_save', 'block_container_port', 'clear_container_rules']

    def call(self, script):
        return self.run_bash(self.NAMES, self.STUBS + script)

    def test_block_and_clear(self):
        legacy = '-p tcp -d 172.18.0.2 -j DROP\n'
        (self.work / 'rules').write_bytes(('-s 10.0.0.0/8 -j RETURN\n' + legacy).encode())
        (self.work / 'cron').write_bytes(b'1 1 * * * mine\n@reboot iptables-restore < /etc/iptables/rules.v4\n')
        result = self.call('block_container_port web 192.0.2.1 && block_container_port web 192.0.2.1\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        rules = (self.work / 'rules').read_text().splitlines()
        self.assertEqual(len(rules), 6)
        for port in ('8080', '5353'):
            accept, drop = [next(i for i, r in enumerate(rules) if port in r and r.endswith(end)) for end in ('ACCEPT', 'DROP')]
            self.assertLess(accept, drop)
        cron = (self.work / 'cron').read_text()
        self.assertIn('1 1 * * * mine\n', cron)
        self.assertNotIn('iptables-restore', cron)
        self.assertEqual(cron.count('docker-port-rules.sh'), 1)
        saved = (self.work / 'scripts/docker-port-rules.sh').read_text(encoding='utf-8')
        self.assertNotIn('10.0.0.0/8', saved)
        self.assertEqual(saved.count('daimon-port'), 4)
        # Replaying inserts in front one by one, so the file must hold them in reverse.
        self.assertTrue(saved.split("<<'RULES'\n")[1].splitlines()[0].endswith('DROP'))

        result = self.call('clear_container_rules web 192.0.2.1\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / 'rules').read_text(), '-s 10.0.0.0/8 -j RETURN\n')
        self.assertEqual((self.work / 'cron').read_text(), '1 1 * * * mine\n')
        self.assertFalse((self.work / 'scripts/docker-port-rules.sh').exists())

    def test_unknown_container_changes_nothing(self):
        (self.work / 'rules').write_bytes(b'')
        (self.work / 'cron').write_bytes(b'')
        result = self.call('block_container_port missing 192.0.2.1\n')
        self.assertEqual(result.returncode, 1)
        self.assertNotIn('已阻止', result.stdout.decode())
        self.assertEqual((self.work / 'rules').read_text(), '')


class NginxSites(Base):
    def setUp(self):
        super().setUp()
        for name in ('etc/sites-available', 'etc/sites-enabled', 'domain/www'):
            (self.work / name).mkdir(parents=True)
        for name in ('fullchain.pem', 'privkey.pem'):
            (self.work / 'domain/www' / name).write_bytes(b'x')
        self.site = self.work / 'etc/sites-available/site'
        self.site.write_bytes(b'server_name old.example.com;\n')

    def config(self, answer, valid):
        return self.run_bash(
            ['config_nginx'], r'''
validate_domain() { :; }; validate_name() { :; }; validate_port() { :; }
nginx_domain_cert_dir_for_domain() { echo "$WORK/domain/www"; }
install_nginx() { :; }; systemctl() { :; }; ln() { :; }
nginx() { return ''' + ('0' if valid else '1') + r'''; }
config_nginx www.example.com site 8080
''', answer + '\n', [('/etc/nginx', self.work.as_posix() + '/etc')])

    def test_existing_site_needs_confirmation(self):
        self.config('n', True)
        self.assertEqual(self.site.read_text(), 'server_name old.example.com;\n')
        self.assertEqual(self.config('y', True).returncode, 0)
        self.assertIn('proxy_pass http://127.0.0.1:8080;', self.site.read_text(encoding='utf-8'))

    def test_existing_site_restored_when_invalid(self):
        self.assertEqual(self.config('y', False).returncode, 1)
        self.assertEqual(self.site.read_text(), 'server_name old.example.com;\n')

    def test_certificate_directory_not_shared_between_domains(self):
        script = r'''
nginx_domain_config_matches() { return 1; }
openssl() { case "${*: -1}" in www.a.com) echo 'Hostname www.a.com does match certificate' ;; *) echo 'Hostname does NOT match certificate' ;; esac; }
for name in www.a.com www.b.com; do nginx_domain_cert_dir_for_domain "$name"; done
'''
        result = self.run_bash(['nginx_domain_cert_dir_taken', 'nginx_domain_cert_dir_for_domain'], script)
        self.assertEqual(result.stdout.decode().split(), ['/root/domain/www', '/root/domain/www.b.com'])

    def test_failed_operation_returns_to_the_menu(self):
        result = self.run_bash(['nginx_menu_run'], r'''
set -e
operation() { false; echo unreachable; }
nginx_menu_run operation
echo menu
false
echo unreachable
''')
        self.assertIn('menu', result.stdout.decode())
        self.assertNotIn('unreachable', result.stdout.decode())
        self.assertEqual(result.returncode, 1)


class PublicKeyArguments(unittest.TestCase):
    def test_all_valid_key_types_are_dispatched(self):
        pattern = re.search(r'(?m)^\s*(\S+)\) import_sshkey "\$1" ;;', SOURCE)[1]
        for key in ('ssh-ed25519 A', 'ecdsa-sha2-nistp256 A', 'sk-ssh-ed25519@openssh.com A'):
            result = subprocess.run([BASH, '-c', f'case "$1" in {pattern}) ;; *) exit 1 ;; esac', '_', key])
            self.assertEqual(result.returncode, 0, key)


if __name__ == '__main__':
    unittest.main()
