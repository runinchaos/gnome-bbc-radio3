"""One-way, opt-in Nutstore mirror. The live database stays on local storage."""
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from library import HOME, CLIPS, entries, export

AUDIO = '音频片段'
DB = 'favorites.sqlite3'
STATE = HOME / 'nutstore.json'


def configured_root():
    if STATE.is_file():
        try:
            value = json.loads(STATE.read_text()).get('root')
            if value and Path(value).is_absolute():
                return Path(value)
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    return None


ROOT = configured_root()
DEST = ROOT / 'BBC-R3' if ROOT else None


def enabled():
    return STATE.is_file()


def filename(row):
    name = row['artist'] + ' - ' + row['title']
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', ' ', name)
    name = ' '.join(name.split()).encode()[:180].decode(errors='ignore').rstrip(' .')
    return f"R3-{row['id']:05d} · {name}.m4a"


def checksum(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(262144), b''):
            h.update(chunk)
    return h.hexdigest()


def write_file(src, target):
    # A temporary file in the destination directory allows atomic publication
    # even when the user keeps Nutstore on another filesystem.
    with tempfile.NamedTemporaryFile(dir=target.parent,prefix='.r3-',suffix='.tmp',delete=False) as f:
        tmp = Path(f.name)
        try:
            with src.open('rb') as source:
                shutil.copyfileobj(source, f)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)


def snapshot(local, out):
    with closing(sqlite3.connect(local.as_uri()+'?mode=ro', uri=True, timeout=8)) as db:
        with closing(sqlite3.connect(out)) as copy:
            db.backup(copy)
            copy.row_factory = sqlite3.Row
            if copy.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('收藏库校验未通过')
            return entries(copy)


def publish(enable=False):
    if not enable and not enabled():
        return
    with (HOME/'nutstore.lock').open('a') as guard, tempfile.TemporaryDirectory(dir=HOME) as tmp:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if not ROOT or not ROOT.is_dir():
            raise OSError('请指定本机的坚果云同步根目录')
        if DEST.is_symlink() or (DEST/AUDIO).is_symlink():
            raise ValueError('同步路径不能是符号链接')
        stage = Path(tmp)
        previous = json.loads(STATE.read_text()) if enabled() else {}
        if not enabled() and DEST.exists() and any(DEST.iterdir()):
            raise ValueError('BBC-R3 已有文件，请先核对备份')
        rows = snapshot(HOME/DB, stage/DB)
        if previous and not rows and previous.get('count') and not (
                # AUTOINCREMENT survives a deliberate delete of the last favorite.
                has_history(stage/DB)):
            raise ValueError('本机收藏库为空，请先恢复备份')
        sources, paths = {}, {}
        for row in rows:
            if not row['clip']:
                continue
            src = CLIPS/row['clip']
            if row['clip'] != f"R3-{row['id']:05d}.m4a" or src.is_symlink() or not src.is_file():
                raise ValueError('收藏音频缺失，请检查本地文件')
            key = AUDIO+'/'+filename(row)
            paths[row['clip']] = key
            sources[key] = src
        for kind in ('csv','html'):
            name = '收藏夹.'+kind
            export(rows, stage/name, kind, paths)
            sources[name] = stage/name
        sources[DB] = stage/DB
        old = previous.get('files', {})
        current, changed, stale = {}, [], []
        for key, src in sources.items():
            dst = DEST/key
            if dst.is_symlink():
                raise ValueError('同步文件不能是符号链接')
            prior = old.get(key,{})
            audio = key.startswith(AUDIO+'/')
            # Audio is immutable until the local clip is upgraded.
            if audio and dst.is_file() and prior.get('stamp') == stamp(src,dst):
                current[key] = prior
                continue
            h = checksum(src)
            remote = checksum(dst) if dst.exists() else None
            if remote != h:
                if remote and remote != prior.get('hash'):
                    raise ValueError('检测到外部修改，已保留坚果云文件：'+key)
                changed.append(key)
            current[key] = {'hash':h}
        # Only remove files previously exported by this installation and
        # still byte-identical, never unrelated files in the same directory.
        for key in old.keys()-current.keys():
            if re.fullmatch(r'音频片段/R3-\d{5,} · [^/]+\.m4a',key):
                dst = DEST/key
                if dst.is_file() and not dst.is_symlink() and checksum(dst)==old[key]['hash']:
                    stale.append(dst)
        (DEST/AUDIO).mkdir(parents=True,exist_ok=True)
        if not enabled():
            STATE.write_text(json.dumps({'root':str(ROOT)}))
        for key in changed:
            write_file(sources[key], DEST/key)
        for key, src in sources.items():
            if key.startswith(AUDIO+'/'):
                current[key]['stamp'] = stamp(src, DEST/key)
        for dst in stale:
            dst.unlink(missing_ok=True)
        save_state(stage, rows, current)
        return len(rows),len(paths),len(changed)


def has_history(dbpath):
    with closing(sqlite3.connect(dbpath)) as db:
        return db.execute("SELECT 1 FROM sqlite_sequence WHERE name='favorites'").fetchone()


def stamp(a,b):
    return [v for s in (a.stat(),b.stat()) for v in (s.st_size,s.st_mtime_ns,s.st_ino)]


def save_state(stage, rows, files):
    temp = stage/'state.json'
    temp.write_text(json.dumps(dict(root=str(ROOT),count=len(rows),files=files),ensure_ascii=False))
    os.replace(temp,STATE)


def restore():
    """Explicit recovery on a fresh installation. Never overwrite local data."""
    HOME.mkdir(parents=True,exist_ok=True)
    with (HOME/'nutstore.lock').open('a') as guard, tempfile.TemporaryDirectory(dir=HOME) as tmp:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if (HOME/DB).exists() or (CLIPS.exists() and any(CLIPS.iterdir())):
            raise ValueError('本地已有收藏库或音频，拒绝覆盖')
        stage=Path(tmp)
        if (DEST/DB).is_symlink() or (DEST/AUDIO).is_symlink():
            raise ValueError('备份路径异常')
        shutil.copyfile(DEST/DB,stage/DB)
        with closing(sqlite3.connect(stage/DB)) as db:
            db.row_factory=sqlite3.Row
            db.execute('PRAGMA trusted_schema=OFF')
            if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():
                raise ValueError('备份校验未通过')
            rows=entries(db)
        files={DB:{'hash':checksum(stage/DB)}}
        for name in ('收藏夹.csv','收藏夹.html'):
            if (DEST/name).is_file():
                files[name]={'hash':checksum(DEST/name)}
        for row in rows:
            if row['url'] and not re.match(r'https://classical\.music\.apple\.com/cn/(work/|search\?)',row['url']):
                raise ValueError('作品链接异常')
            if not row['clip']:
                continue
            key=AUDIO+'/'+filename(row)
            if row['clip']!=f"R3-{row['id']:05d}.m4a" or (DEST/key).is_symlink():
                raise ValueError('音频路径异常')
            local=stage/row['clip']
            shutil.copyfile(DEST/key,local)
            files[key]={'hash':checksum(local)}
        CLIPS.mkdir(exist_ok=True)
        for row in rows:
            if row['clip']:
                os.link(stage/row['clip'],CLIPS/row['clip'])
        os.link(stage/DB,HOME/DB)
        save_state(stage,rows,files)
        return len(rows)


def try_sync():
    try:
        publish()
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as e:
        return '坚果云目录未更新 · '+str(e)
    return ''


if __name__=='__main__':
    if len(sys.argv) == 3 and sys.argv[1] in ('enable', 'restore'):
        ROOT = Path(sys.argv[2]).expanduser().resolve(strict=True)
        if not ROOT.is_dir() or ROOT == HOME or HOME in ROOT.parents:
            sys.exit('请选择独立的坚果云同步根目录')
        if enabled() and configured_root() not in (None, ROOT):
            sys.exit('已绑定其他同步目录，无法直接切换')
        DEST = ROOT / 'BBC-R3'
        print(publish(enable=True) if sys.argv[1]=='enable' else restore())
    elif sys.argv[1:]==['sync']:
        print(try_sync())
    else:
        sys.exit('nutstore.py enable <sync-root> | restore <sync-root> | sync')
