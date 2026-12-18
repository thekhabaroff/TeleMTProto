"""Private verified snapshots. Only the host CLI may stop services or restore files."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone, timedelta
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import uuid
import zlib

BASE_DIR = Path('/opt/mtproto')
SITE = Path('/var/www/html')
VOLUME = Path('/mnt/telemt-data')
DB = 'telemt/mtproto.db'
FILES = (DB, '.env', 'telemt/config.toml', 'version', 'site/index.html', 'site/connect.html')
SERVICES = ('telemt', 'filter', 'caddy', 'controller', 'telemtproto')
KINDS = ('manual', 'change', 'update', 'daily', 'rollback')
AUTOMATIC_RETENTION = {'change': 20, 'update': 10}
ID = re.compile(r'snapshot-[0-9a-f]{32}')
FAILURES = (ValueError, KeyError, TypeError, OSError, sqlite3.Error)


def _safe(path):
    if path.is_symlink() or path.resolve() != path or (
        path.exists() and not path.is_dir() and (not path.is_file() or path.stat().st_nlink != 1)
    ):
        raise ValueError('Недопустимый путь или ссылка')
    return path


def _root():
    root = _safe(BASE_DIR / 'backups')
    root.mkdir(exist_ok=True, mode=0o700)
    root.chmod(0o700)
    return root


@contextmanager
def lock(recovery=False):
    with _safe(_root() / '.lock').open('a') as stream:
        os.fchmod(stream.fileno(), 0o600)
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not recovery and _safe(_root() / '.restore').exists():
            raise ValueError('Завершите откат через sudo mtproto restore --recover')
        yield


def _docker(*args):
    return subprocess.run(['docker', *args], capture_output=True, text=True,
                          timeout=150, check=True).stdout.strip()


def _volume():
    if VOLUME.is_dir():
        return _safe(VOLUME)
    try:
        path = _docker('inspect', '--format',
                       '{{range .Mounts}}{{if and (eq .Destination "/data") (eq .Type "volume")}}{{.Source}}{{end}}{{end}}',
                       'telemt')
        if path and Path(path).is_absolute():
            return _safe(Path(path))
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _live_files():
    files = {key: _safe(SITE / Path(key).name if key.startswith('site/') else BASE_DIR / key)
             for key in FILES}
    trees = {'caddy': _safe(BASE_DIR / 'data/caddy'), 'volume': _volume()}
    for key, root in trees.items():
        if root and root.is_dir():
            for path in root.rglob('*'):
                if _safe(path).is_file():
                    files[key + '/' + str(path.relative_to(root))] = path
    missing = [key for key, path in trees.items() if not path or not path.is_dir()]
    missing.extend(key for key, path in files.items() if not path.is_file())
    return files, trees, missing


def _conn(path):
    return closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True))


def _digest(path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(data, sort_keys=True).encode())
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)
    _sync(path.parent)


def _read(folder):
    data = json.loads(_safe(folder / 'manifest.json').read_text())
    if (data['format'] != 1 or data['kind'] not in KINDS or DB not in data['files']
            or not isinstance(data['files'], dict)):
        raise ValueError('Несовместимый формат копии')
    return data


def _folder(identifier):
    if not isinstance(identifier, str) or not ID.fullmatch(identifier):
        raise ValueError('Неизвестный номер копии')
    return _safe(_root() / identifier)


def _checked(folder):
    data = _read(folder)
    for name, info in data['files'].items():
        if (name != str(Path(name)) or '..' in Path(name).parts
                or (name not in FILES and not name.startswith(('caddy/', 'volume/')))):
            raise ValueError('Посторонний файл')
        path = _safe(folder / name)
        if path.stat().st_size != info['size'] or _digest(path) != info['sha256']:
            raise ValueError('Контрольная сумма не совпала')
    with closing(sqlite3.connect((folder / DB).as_uri() + '?immutable=1', uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or not {
            'panel_sessions', 'mt_users', 'panel_admin'
        }.issubset(tables):
            raise ValueError('Неверная структура базы')
    return data


def _summary(identifier, data):
    return dict(id=identifier, kind=data['kind'], created=data['created'], verified=data['verified'],
                size=sum(info['size'] for info in data['files'].values()),
                parts=sorted(set(key.split('/')[0] for key in data['files'])),
                missing=data['missing'], valid=bool(data['verified']))


def _snapshot(kind, now=None):
    if kind not in KINDS:
        raise ValueError('Неизвестный вид копии')
    files, trees, missing = _live_files()
    identifier = 'snapshot-' + uuid.uuid4().hex
    directory = Path(tempfile.mkdtemp(dir=_root()))
    try:
        data = dict(format=1, created=(now or datetime.now(timezone.utc)).isoformat(),
                    kind=kind, missing=missing, verified=None, files={})
        for name, source in files.items():
            if name in missing:
                continue
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            for parent in target.parents:
                if parent == directory:
                    break
                parent.chmod(0o700)
            stat = source.stat()
            if name == DB:
                for suffix in ('-wal', '-shm', '-journal'):
                    _safe(Path(str(source) + suffix))
                with _conn(source) as src, closing(sqlite3.connect(target)) as dst:
                    src.backup(dst)
                    dst.execute('PRAGMA journal_mode=DELETE')
                target.chmod(0o600)
            else:
                with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as src, target.open('xb') as dst:
                    os.fchmod(dst.fileno(), 0o600)
                    shutil.copyfileobj(src, dst)
                if stat.st_mtime_ns != source.stat().st_mtime_ns:
                    raise ValueError('Файл изменился во время копирования')
            with target.open('rb') as saved:
                os.fsync(saved.fileno())
            _sync(target.parent)
            data['files'][name] = dict(size=target.stat().st_size, sha256=_digest(target),
                                       uid=stat.st_uid, gid=stat.st_gid, mode=stat.st_mode & 0o777)
        if DB not in data['files']:
            raise ValueError('База не найдена')
        _write(directory / 'manifest.json', data)
        _checked(directory)
        data['verified'] = datetime.now(timezone.utc).isoformat()
        _write(directory / 'manifest.json', data)
        directory.rename(_folder(identifier))
        _sync(_root())
        return _summary(identifier, data)
    finally:
        if directory.exists():
            shutil.rmtree(directory)


def create_backup(kind='manual'):
    with lock():
        return _snapshot_and_rotate(kind)


def _snapshot_and_rotate(kind):
    result = _snapshot(kind)
    limit = AUTOMATIC_RETENTION.get(kind)
    if limit and result['valid'] and not result['missing']:
        complete = [entry for entry in list_backups()['items']
                    if entry.get('kind') == kind and entry.get('valid') and not entry.get('missing')]
        for entry in complete[limit:]:
            shutil.rmtree(_folder(entry['id']))
    return result


MIGRATION = re.compile(r'structure-migration-([0-9]{8}T[0-9]{6}Z)-[1-9][0-9]*')
MIGRATION_KEEP = 5


def _complete_migration(folder):
    """Recognize automatic backups without extracting any archive members."""
    if not _safe(folder).is_dir() or folder.is_mount():
        return False
    entries = {item.name for item in folder.iterdir()}
    dirs = {'legacy-root', 'caddy-data', 'caddy-config', 'telemt'}
    files = {'.env', 'project-before.tar.gz', 'database-before.sqlite'}
    if not (files | dirs) <= entries or entries - files - dirs - {
        'host-config', 'www-index-before.html', '.completed', 'login.headers', 'panel.html'
    }:
        return False
    # Moved files may be the only copy of a retired service or local customization.
    for name in dirs | (entries & {'host-config'}):
        child = _safe(folder / name)
        if not child.is_dir() or (not name.startswith('caddy-') and any(child.iterdir())):
            return False
    for name in entries - dirs - {'host-config'}:
        file = _safe(folder / name)
        if not file.is_file() or not file.stat().st_size:
            return False
    if '.completed' in entries:
        if (folder / '.completed').read_text().strip() != folder.name:
            return False
    elif {'host-config', 'login.headers', 'panel.html'} <= entries:
        # Legacy versions created host-config only after COMMITTED=1.
        with (folder / 'login.headers').open('rb') as headers, (folder / 'panel.html').open('rb') as page:
            if b' 302' not in headers.readline(128) or b'<title>mtproto proxy</title>' not in page.read(4096).lower():
                return False
    else:
        return False
    with gzip.open(folder / 'project-before.tar.gz', 'rb') as stream:
        with tarfile.open(fileobj=stream, mode='r|') as archive:
            members = {member.name.removeprefix('./') for member in archive if member.isfile() and member.size}
        # Tar may stop at its end marker before gzip validates the checksum.
        while stream.read(1024 * 1024):
            pass
    if not {'.env', 'app/update.sh'} <= members or not members & {'compose', 'compose.yaml', 'docker-compose.yml'}:
        return False
    uri = (folder / 'database-before.sqlite').as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return (db.execute('PRAGMA quick_check').fetchall() == [('ok',)]
                and bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mt_users'").fetchone()))


def _ordinary_tree(directory):
    for child in directory.iterdir():
        if child.is_symlink() or child.is_mount():
            return False
        if child.is_dir():
            if not _ordinary_tree(child):
                return False
        elif not child.is_file() or child.stat().st_nlink != 1:
            return False
    return True


def rotate_migrations(current):
    """Run after commit, under update.sh's exclusive backup lock."""
    root = _root()
    match = MIGRATION.fullmatch(current or '')
    if not match or (root / '.restore').exists() or not _safe(root / current / '.completed').is_file():
        raise ValueError('Ротация требует завершённого обновления')
    # is_mount() alone misses bind mounts on the same filesystem.
    mountinfo = Path('/proc/self/mountinfo')
    mounted = set()
    if mountinfo.exists():
        for line in mountinfo.read_bytes().splitlines():
            target = Path(os.fsdecode(line.split()[4]))
            if root in target.parents:
                mounted.add(target.relative_to(root).parts[0])
    if current in mounted:
        raise ValueError('В текущей копии есть точка монтирования')
    datetime.strptime(match[1], '%Y%m%dT%H%M%SZ')
    if not _complete_migration(root / current) or not _ordinary_tree(root / current):
        raise ValueError('Текущая копия неполна, прежние каталоги сохранены')
    kept, removed = 1, 0
    for folder in sorted(root.iterdir(), reverse=True):
        stamp = MIGRATION.fullmatch(folder.name)
        if not stamp or stamp[1] >= match[1] or folder.name in mounted:
            continue
        try:
            datetime.strptime(stamp[1], '%Y%m%dT%H%M%SZ')
            if not _complete_migration(folder) or not _ordinary_tree(folder):
                continue
        except (*FAILURES, tarfile.TarError, EOFError, zlib.error):
            continue
        if kept < MIGRATION_KEEP:
            kept += 1
        else:
            shutil.rmtree(folder)
            removed += 1
    return dict(removed=removed)


def verify_backup(backup_id):
    with lock():
        folder = _folder(backup_id)
        try:
            data = _checked(folder)
        except FAILURES:
            if folder.is_dir():
                _write(folder / '.invalid', True)
            return dict(id=backup_id, valid=False)
        data['verified'] = datetime.now(timezone.utc).isoformat()
        _write(folder / 'manifest.json', data)
        (folder / '.invalid').unlink(missing_ok=True)
        return _summary(backup_id, data)


def list_backups():
    items = []
    for path in _root().iterdir():
        if not path.is_dir() or path.is_symlink():
            continue
        if ID.fullmatch(path.name):
            try:
                item = _summary(path.name, _read(path))
                if (path / '.invalid').exists():
                    item.update(valid=False, verified=None)
                items.append(item)
            except FAILURES:
                items.append(dict(id=path.name, valid=False))
        elif re.fullmatch(r'[a-z-]+-\d{8}T\d+Z(?:-\d+)?', path.name):
            parts = [key for key in ('.env', 'mtproto.db', 'config.toml', 'project-before.tar.gz')
                     if (path / key).is_file()]
            items.append(dict(id=path.name, kind='legacy', parts=parts, valid=False))
    return dict(items=sorted(items, key=lambda x: x.get('created', ''), reverse=True),
                free=shutil.disk_usage(_root()).free)


def daily_backup(now=None):
    now = now or datetime.now(timezone.utc)
    cutoff = now.replace(hour=3, minute=0, second=0, microsecond=0)
    if now < cutoff:
        cutoff -= timedelta(days=1)
    with lock():
        previous = [item for item in list_backups()['items']
                    if item.get('kind') == 'daily' and item['valid']]
        if previous and datetime.fromisoformat(previous[0]['created']) >= cutoff:
            return None
        result = _snapshot('daily', now)
        if not result['missing']:
            for item in [entry for entry in previous if not entry['missing']][6:]:
                shutil.rmtree(_folder(item['id']))
        return result


def _plan(backup_id):
    folder = _folder(backup_id)
    data = _checked(folder)
    files, trees, missing = _live_files()
    if data['missing'] or missing or not set(FILES).issubset(data['files']):
        raise ValueError('Неполная копия или установка')
    if (folder / 'version').read_bytes() != files['version'].read_bytes():
        raise ValueError('Установите соответствующий выпуск панели')
    if shutil.disk_usage(_root()).free < sum(path.stat().st_size for path in files.values()) + sum(
        item['size'] for item in data['files'].values()
    ):
        raise ValueError('Недостаточно места для восстановления и отката')
    plan = _summary(backup_id, data)
    plan['warning'] = 'Новые записи будут потеряны. Отозванные ключи могут снова заработать.'
    current = {key: _digest(files[key]) for key in FILES if key != DB}
    plan['plan_hash'] = hashlib.sha256(json.dumps(
        [backup_id, data['files'], current], sort_keys=True
    ).encode()).hexdigest()
    return plan


def plan_restore(backup_id):
    with lock():
        return _plan(backup_id)


def _apply(identifier, revoke):
    folder = _folder(identifier)
    data = _checked(folder)
    files, trees, missing = _live_files()
    if data['missing'] or not all(trees.values()) or not set(FILES).issubset(data['files']):
        raise ValueError('Нет полного набора данных')
    for name in sorted(data['files'], key=lambda k: k != DB):
        info = data['files'][name]
        if name in files:
            dest = files[name]
        else:
            tree, relative = name.split('/', 1)
            dest = _safe(trees[tree] / relative)
            dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
            tmp = Path(stream.name)
        try:
            shutil.copyfile(folder / name, tmp)
            if _digest(tmp) != info['sha256']:
                raise ValueError('Ошибка копирования')
            if name == DB:
                if revoke:
                    with closing(sqlite3.connect(tmp)) as db:
                        db.execute('PRAGMA trusted_schema=OFF')
                        db.execute('DELETE FROM panel_sessions')
                        db.commit()
                for suffix in ('-shm', '-wal', '-journal'):
                    _safe(Path(str(dest) + suffix)).unlink(missing_ok=True)
            if name == DB and dest.exists():
                os.chown(tmp, dest.stat().st_uid, dest.stat().st_gid)
            else:
                os.chown(tmp, info['uid'], info['gid'])
            with tmp.open('rb') as staged:
                os.fsync(staged.fileno())
            tmp.chmod(info['mode'] & 0o666)
            os.replace(tmp, dest)
            _sync(dest.parent)
        finally:
            tmp.unlink(missing_ok=True)
    for name in files.keys() - data['files'].keys():
        if name.startswith(('caddy/', 'volume/')):
            files[name].unlink(missing_ok=True)


def _running():
    names = _docker('ps', '--format', '{{.Names}}').splitlines()
    return [service for service in SERVICES if service in names]


def _recover():
    journal = _root() / '.restore'
    state = json.loads(_safe(journal).read_text())
    if not set(state['running']).issubset(SERVICES):
        raise ValueError('Неизвестный сервис')
    if state.get('rollback'):
        running = _running()
        if running:
            _docker('stop', *reversed(running))
        _apply(state['rollback'], False)
    if state['running']:
        _docker('start', *state['running'])
    journal.unlink()
    _sync(journal.parent)
    return {'recovered': True}


def restore_backup(backup_id, plan_hash):
    with lock():
        if _plan(backup_id)['plan_hash'] != plan_hash:
            raise ValueError('Повторите проверку плана')
        journal = _root() / '.restore'
        state = dict(running=_running())
        _write(journal, state)
        try:
            if state['running']:
                _docker('stop', *reversed(state['running']))
            if _running() or _plan(backup_id)['plan_hash'] != plan_hash:
                raise ValueError('Не удалось остановить запись или план изменился')
            old = _snapshot('rollback')
            if old['missing']:
                raise ValueError('Нет полной копии для отката')
            state['rollback'] = old['id']
            _write(journal, state)
            _apply(backup_id, True)
            journal.unlink()
            _sync(journal.parent)
            return dict(rollback=old['id'], stopped=state['running'],
                        next='Проверьте доступы и sudo mtproto access до запуска сервисов.')
        except BaseException:
            _recover()
            raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['create', 'list', 'verify', 'restore', 'pre-update', 'rotate-migrations'])
    parser.add_argument('id', nargs='?')
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    if args.action == 'restore':
        if args.recover:
            with lock(recovery=True):
                return _recover()
        plan = plan_restore(args.id)
        if args.check:
            return plan
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        if input('Для остановки сервисов и замены данных введите ID копии: ') != args.id:
            raise ValueError('Отменено')
        return restore_backup(args.id, plan['plan_hash'])
    if args.action == 'rotate-migrations':
        if not os.path.samestat(os.fstat(9), _safe(_root() / '.lock').stat()):
            raise ValueError('Не найдена блокировка обновления')
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return rotate_migrations(args.id)
    if args.action == 'pre-update':
        return _snapshot_and_rotate('update')  # updater owns the lock
    if args.action == 'verify':
        return verify_backup(args.id)
    return list_backups() if args.action == 'list' else create_backup()


if __name__ == '__main__':
    try:
        result = main()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get('valid') is False:
            raise SystemExit(1)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, tarfile.TarError, EOFError, zlib.error) as exc:
        raise SystemExit('Операция прервана. ' + str(exc)) from exc
