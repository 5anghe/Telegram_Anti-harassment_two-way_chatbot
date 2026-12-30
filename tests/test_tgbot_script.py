"""Exercise the standalone installer without a Docker daemon or Telegram connection."""

from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
from types import ModuleType

import pytest


pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='Linux deployment script')
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tgbot.sh'


@pytest.fixture
def script(monkeypatch):
    # The downloadable file is self-contained. Load its heredoc without starting the menu.
    source = SCRIPT.read_text(encoding='utf-8').split("3<<'PY'\n", 1)[1].rsplit('\nPY', 1)[0]
    module = ModuleType('tgbot_manager')
    exec(compile(source, str(SCRIPT), 'exec'), module.__dict__)
    monkeypatch.setattr(module, 'run', lambda *args: pytest.fail('unexpected Docker invocation'))
    return module


def test_entrypoint_and_compose_template(script):
    subprocess.run(['bash', '-n', str(SCRIPT)], check=True)
    result = subprocess.run(['bash', str(SCRIPT), '--help'], capture_output=True, check=True)
    assert b'tgbot' in result.stdout
    assert script.COMPOSE == (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')


def test_edit_keeps_other_settings_and_eliminates_duplicate_keys(script):
    untouched = "# keep\r\nCUSTOM='line one\r\nADMIN_IDS=7\r\nline three'\r\n"
    env = 'export ADMIN_IDS=1\r\n' + untouched + 'ADMIN_IDS=2'
    updated = script.edit_env(env, {'ADMIN_IDS': '3,4', 'OPENAI_API_KEY': 'demo$test#x'})
    assert updated == "ADMIN_IDS='3,4'\r\n" + untouched + "OPENAI_API_KEY='demo$test#x'\r\n"
    with pytest.raises(script.Problem):
        script.edit_env(env, {'ADMIN_IDS': '1\nEXTRA=1'})


def test_redacts_old_and_current_secrets(script):
    old = '12345678:' + 'X' * 35
    log = (f'https://api.telegram.org/bot{old}/getUpdates\n'
           'TURNSTILE_SECRET_KEY=previous\nerror for sample%2Fvalue\nADMIN_IDS=67890')
    result = script.redact(log, [('OPENAI_API_KEY', 'sample/value'), ('ADMIN_IDS', '67890')])
    assert 'getUpdates' in result
    for secret in (old, 'previous', 'sample', '67890'):
        assert secret not in result


def test_config_failure_restores_original_env(script, tmp_path, monkeypatch):
    manager = script.Manager(tmp_path)
    original = b'ADMIN_IDS=321\n# original\n'
    manager.env_file.write_bytes(original)

    def reject():
        assert manager.env_file.read_bytes() != original
        raise script.Problem('config rejected')

    monkeypatch.setattr(manager, 'model', reject)
    with pytest.raises(script.Problem, match='config rejected'):
        manager.change_config(('test', 'latest', {}), None, {'ADMIN_IDS': '654'})
    assert manager.env_file.read_bytes() == original
    assert manager.env_file.stat().st_mode & 0o777 == 0o600


def test_snapshot_with_active_wal_and_restore(script, tmp_path, monkeypatch):
    manager = script.Manager(tmp_path)
    db = manager.database({})
    db.parent.mkdir()
    with closing(sqlite3.connect(db)) as conn:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        conn.execute('INSERT INTO users VALUES (1)')
        conn.commit()
        first = manager.snapshot(db)
        conn.execute('INSERT INTO users VALUES (2)')
        conn.commit()
    monkeypatch.setattr(script, 'ask', lambda prompt: '1')
    monkeypatch.setattr(script, 'confirm', lambda prompt: True)
    manager.restore(('test', 'latest', {}), None)
    previous, = set(manager.backups.glob('bot-*.db')) - {first}
    for path, expected in ((db, 1), (previous, 2)):
        assert path.stat().st_mode & 0o077 == 0
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute('PRAGMA quick_check').fetchone() == ('ok',)
            assert conn.execute('SELECT COUNT(*) FROM users').fetchone() == (expected,)


@pytest.mark.parametrize('content', [b'', b'not a database'])
def test_bad_snapshot_does_not_replace_database(script, tmp_path, monkeypatch, content):
    manager = script.Manager(tmp_path)
    db = manager.database({})
    db.parent.mkdir()
    db.write_bytes(b'original')
    manager.backups.mkdir()
    (manager.backups / 'bot-bad.db').write_bytes(content)
    monkeypatch.setattr(script, 'ask', lambda prompt: '1')
    monkeypatch.setattr(script, 'confirm', lambda prompt: True)
    with pytest.raises(script.Problem):
        manager.restore(('test', 'latest', {}), None)
    assert db.read_bytes() == b'original'
