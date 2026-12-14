"""Local R3 library. Only an explicit save writes audio outside the RAM ring."""
import csv
import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote
sys.path.insert(0, str(Path(__file__).resolve().parent))
import works

os.umask(0o077)
HOME = Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share') / 'bbc-radio3'
CLIPS = HOME / 'clips'
RATE = 48000 * 2 * 2
MAX = 30 * RATE


def connect():
    CLIPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(HOME / 'favorites.sqlite3', timeout=8)
    db.row_factory = sqlite3.Row
    db.execute('''CREATE TABLE IF NOT EXISTS favorites(
        id INTEGER PRIMARY KEY AUTOINCREMENT, work_id TEXT UNIQUE, artist TEXT, title TEXT,
        catalog TEXT, url TEXT, first INTEGER, saved INTEGER, clip TEXT DEFAULT '',
        seconds REAL DEFAULT 0, bbc_id TEXT)''')
    db.execute('''CREATE TABLE IF NOT EXISTS aliases(
        signature TEXT PRIMARY KEY, fav INTEGER REFERENCES favorites(id) ON DELETE CASCADE)''')
    db.execute('PRAGMA foreign_keys=ON')
    return db


def stamp(ms):
    return dt.datetime.fromtimestamp(ms / 1000).strftime('%Y-%m-%d %H:%M:%S') if ms else ''


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def valid_ring(text):
    if not text:
        return None
    p = Path(text)
    allowed = [Path('/dev/shm'), Path('/run/user') / str(os.getuid())]
    if (p.parent not in allowed or not re.fullmatch(r'bbc-radio3-[0-9a-f-]{36}', p.name)
            or p.is_symlink() or not p.is_dir() or p.stat().st_uid != os.getuid()):
        return None
    return p


def recent_file(ring, track_id):
    return ring / ('last-' + digest(track_id) + '.raw')


def window(ring, start, end):
    """Return the last 30 s of complete, time-ordered PCM blocks in this track."""
    if not ring or not start:
        return b''
    files = []
    for path in ring.glob('[0-9][0-9][0-9].pcm'):
        try:
            st = path.stat()
            when = st.st_mtime_ns / 1e6
            if start <= when <= end and st.st_size and not path.is_symlink():
                files.append((when, path, st.st_size))
        except FileNotFoundError:
            continue
    blocks, size = [], 0
    latest = end
    for when, path, length in sorted(files, reverse=True):
        # Do not stitch across long interruptions or include a partial block
        # from a preceding work. A wrap overwrites old segments in place.
        if latest - when > 4500:
            break
        try:
            block = path.read_bytes()
            if len(block) != length or path.stat().st_mtime_ns/1e6 > end:
                continue
        except FileNotFoundError:
            continue
        samples = min(len(block)//4, max(0, int((when-start)*48)))
        if samples:
            blocks.append(block[-samples*4:])
            size += samples*4
        latest = when
        if size >= MAX:
            break
    return b''.join(reversed(blocks))[-MAX:]


def freeze(ring, data):
    if not ring:
        return
    raw = window(ring, data['start'], data['end'])
    if len(raw) < RATE//3:
        return
    dest = recent_file(ring, data['id'])
    if dest.exists() and dest.stat().st_size > len(raw):
        return
    with tempfile.NamedTemporaryFile(dir=ring, delete=False) as tmp:
        tmp.write(raw)
    os.replace(tmp.name, dest)
    for old in sorted(ring.glob('last-*.raw'), key=lambda p: p.stat().st_mtime, reverse=True)[4:]:
        old.unlink(missing_ok=True)


def take(ring, data):
    if not ring or not data.get('start'):
        return b''
    if not data.get('live'):
        frozen = recent_file(ring, data['id'])
        if frozen.is_file():
            return frozen.read_bytes()[-MAX:]
    return window(ring, data['start'], data['end'])


def complete(ring, data, raw):
    if not ring or not data.get('live') or data.get('start') is None:
        return raw
    # If just tuned in, keep the beginning and fill only while the same
    # broadcast item remains current. Metadata-only favorites never wait.
    deadline = time.monotonic() + 34
    if len(raw) >= MAX or data['time'] - data['start'] > 35500:
        return raw
    while len(raw) < MAX and time.monotonic() < deadline:
        try:
            if (ring / 'current').read_text() != (data['id'] if data['known'] else ''):
                break
            time.sleep(.35)
            if (ring / 'current').read_text() != (data['id'] if data['known'] else ''):
                break
            new = window(ring, data['start'], time.time()*1000)
            if len(new) > len(raw):
                raw = new
        except OSError:
            break
    # The work lookup may have overlapped a track transition.
    if data['known'] and len(raw) < MAX:
        try:
            frozen = recent_file(ring, data['id'])
            if frozen.stat().st_mtime_ns/1e6 >= data['time']:
                raw = max(raw, frozen.read_bytes()[-MAX:], key=len)
        except OSError:
            pass
    return raw


def get_work(d):
    if not d['known']:
        return None, '', ''
    tags = {}
    def query(q):
        page = works.fetch(q)
        try:
            for slug, _, name, sub, _ in works.works(page):
                if sub:
                    tags[slug] = sub
        except (TypeError, ValueError, KeyError, IndexError, AttributeError):
            pass
        return page
    url = works.resolve(d['artist'], d['title'], d['main'], d['alt'], load=query)
    slug = url.split('/work/')[-1] if '/work/' in url else None
    cat = works.CAT.search(d['title']) or works.CAT.search(tags.get(slug, ''))
    return slug, url, cat[0] if cat else ''


def signature(d):
    if not d['known']:
        return d['id']
    def tidy(v):
        return ' '.join(re.findall(r'\w+', v.casefold()))
    return digest(tidy(d['artist']) + '\n' + tidy(d['title']))


def register(db, d, work):
    slug, url, cat = work
    sign = signature(d)
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM favorites WHERE work_id=? OR id=(SELECT fav FROM aliases WHERE signature=?) ORDER BY work_id IS NOT NULL DESC LIMIT 1', (slug, sign)).fetchone()
        if row:
            fid = row['id']
            if not row['work_id'] and slug:
                db.execute('UPDATE favorites SET work_id=?,url=?,catalog=? WHERE id=?',(slug,url,cat,fid))
            if d['first'] and (not row['first'] or row['first'] > d['first']):
                db.execute('UPDATE favorites SET first=? WHERE id=?',(d['first'],fid))
        else:
            title = d['title'] or '电台片段 · ' + stamp(d['time'])
            fid = db.execute('''INSERT INTO favorites(work_id,artist,title,catalog,url,first,saved,bbc_id)
                VALUES(?,?,?,?,?,?,?,?)''',(slug,d['artist'],title,cat,url,d['first'],d['time'],d['id'])).lastrowid
        db.execute('INSERT OR REPLACE INTO aliases VALUES(?,?)',(sign,fid))
    return fid, bool(row)


def attach(db, fid, raw):
    if len(raw) < RATE//3:
        return False
    name = f'R3-{fid:05d}.m4a'
    with tempfile.NamedTemporaryFile(suffix='.m4a',dir=CLIPS,delete=False) as tf:
        temp = Path(tf.name)
    try:
        subprocess.run(['/usr/bin/ffmpeg','-hide_banner','-loglevel','error','-nostdin','-y',
            '-f','s16le','-ar','48000','-ac','2','-i','pipe:0','-c:a','aac','-b:a','96k',
            '-movflags','+faststart',str(temp)],input=raw,check=True,timeout=15)
        with db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT clip,seconds FROM favorites WHERE id=?',(fid,)).fetchone()
            if row is None or (row['clip'] and (CLIPS/row['clip']).is_file() and row['seconds'] >= len(raw)/RATE):
                return False
            os.replace(temp, CLIPS/name)
            db.execute('UPDATE favorites SET clip=?, seconds=? WHERE id=?',(name,len(raw)/RATE,fid))
        return True
    finally:
        temp.unlink(missing_ok=True)


def save(ring, d):
    raw = take(ring, d)
    db = connect()
    row = db.execute('SELECT f.* FROM favorites f JOIN aliases a ON a.fav=f.id WHERE a.signature=?',(signature(d),)).fetchone()
    info = (row['work_id'],row['url'],row['catalog']) if row and row['work_id'] else get_work(d)
    fid, existed = register(db,d,info)
    row = db.execute('SELECT * FROM favorites WHERE id=?',(fid,)).fetchone()
    if row is None:
        return {'ok':False,'message':'已取消收藏'}
    if not (row['seconds'] >= 30 and (CLIPS/row['clip']).is_file()):
        raw = complete(ring,d,raw)
        try:
            attach(db,fid,raw)
        except (OSError, subprocess.SubprocessError):
            return {'ok':True,'message':'作品已收藏，音频保存失败。可稍后重试。'}
    row = db.execute('SELECT * FROM favorites WHERE id=?',(fid,)).fetchone()
    if not row:
        return {'ok':False,'message':'已取消收藏'}
    label = '已在收藏夹' if existed else '已收藏'
    if row['clip']:
        label += ' · ' + ('30' if row['seconds']==30 else f"{row['seconds']:.1f}") + ' 秒片段'
    else:
        label += ' · 无对应音频缓存'
    return {'ok':True,'message':label+'\n'+row['title'],'id':fid,'seconds':row['seconds']}


def entries(db):
    return db.execute('SELECT * FROM favorites ORDER BY saved DESC,id DESC').fetchall()


def remove(db, fid):
    with db:
        row=db.execute('SELECT clip FROM favorites WHERE id=?',(fid,)).fetchone()
        db.execute('DELETE FROM favorites WHERE id=?',(fid,))
    if row and row['clip']==f'R3-{fid:05d}.m4a':
        (CLIPS/row['clip']).unlink(missing_ok=True)


def export(rows, file, kind, paths=None):
    with file.open('w',encoding='utf-8-sig' if kind=='csv' else 'utf-8',newline='') as f:
        if kind=='csv':
            writer=csv.writer(f)
            writer.writerow(['作曲家或署名','作品','编号','首次收听','收藏时间','Work ID','Apple Music 古典乐','BBC 片段 ID','音频文件','时长（秒）'])
            for r in rows:
                cells=[r['artist'],r['title'],r['catalog'],stamp(r['first']),stamp(r['saved']),r['work_id'] or '',r['url'],r['bbc_id'],(paths[r['clip']] if paths is not None else str(CLIPS/r['clip'])) if r['clip'] else '',round(r['seconds'],2)]
                writer.writerow(["'"+s if isinstance(s,str) and s.startswith(('=','+','-','@')) else s for s in cells])
            return
        e=html.escape
        f.write('''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BBC-R3 · 我的收藏</title>
<style>
*{box-sizing:border-box}body{margin:auto;padding:38px 20px 56px;max-width:760px;
background:#f5f4ef;color:#1c2834;font:16px/1.55 system-ui,sans-serif}
header{display:flex;align-items:center;gap:12px}
header b{padding:5px 10px;background:#862044;color:white;letter-spacing:2px}
header span{margin-left:auto;color:#62605b;font-size:14px}
h1{font:600 30px/1.3 system-ui;margin:24px 0 16px}
article{padding:20px;margin:15px 0;border:1px solid #dfded9;border-radius:15px;background:white}
h2{font:600 22px/1.28 Georgia,serif;overflow-wrap:anywhere;margin:6px 0 10px}
strong,a{color:#862044}a{text-underline-offset:4px;font-weight:500}
small{font-size:13px;color:#59616a;display:block}
nav{display:flex;flex-wrap:wrap;gap:10px 20px;margin-top:16px;font-size:14px}
audio{display:block;width:100%;margin-top:16px;height:42px}
input{font:inherit;width:100%;padding:11px 14px;border-radius:10px;border:1px solid #ccc}
</style><body><header><b>R3</b> BBC Radio 3''')
        f.write(f'<span>{len(rows)} 项收藏</span></header><h1>我的收藏</h1>')
        f.write('<input hidden type="search" placeholder="搜索作曲家、作品或编号" aria-label="搜索收藏">')
        if not rows:
            f.write('<p>还没有收藏</p>')
        for r in rows:
            cat = ' · '+r['catalog'] if r['catalog'] and r['catalog'].lower() not in r['title'].lower() else ''
            f.write(f'<article><strong>{e(r["artist"]+cat)}</strong><h2>{e(r["title"])}</h2>')
            first='　首次收听 '+stamp(r['first'])[:10] if r['first'] else ''
            f.write(f'<small>收藏于 {stamp(r["saved"])[:16]}{first}</small>')
            src=''
            if r['clip']:
                src=e(quote(paths[r['clip']]) if paths is not None else (CLIPS/r['clip']).as_uri())
                f.write(f'<audio preload="none" controls src="{src}"></audio>')
            f.write('<nav>')
            if r['url']:
                f.write(f'<a href="{e(r["url"])}">{"Apple Music 古典乐作品页" if r["work_id"] else "在古典乐中搜索"} ↗</a>')
            if src:
                f.write(f'<a href="{src}">打开片段 · {r["seconds"]:g} 秒</a>')
            f.write('</nav></article>')
        if paths is not None and paths:
            f.write('<small>如在线预览无法播放，请在「音频片段」中打开同名 M4A，或下载整个 BBC-R3 文件夹。</small>')
        f.write('''<script>
const field=document.querySelector("input"),items=Array.from(document.querySelectorAll("article"));
field.hidden=items.length<2;
field.oninput=()=>{const words=field.value.toLowerCase().trim().split(/\\s+/);
items.forEach(item=>item.hidden=!words.every(w=>item.textContent.toLowerCase().includes(w)))};
document.addEventListener("play",ev=>document.querySelectorAll("audio").forEach(a=>{if(a!==ev.target)a.pause()}),true);
</script></body></html>''')


def main():
    action, path, payload = sys.argv[1:]
    ring, data = valid_ring(path), json.loads(payload)
    if action == 'freeze':
        freeze(ring, data)
    elif action == 'save':
        result = save(ring,data)
        if result['ok'] and (HOME/'nutstore.json').is_file():
            from nutstore import try_sync
            problem=try_sync()
            if problem:
                result['message']+='\n'+problem
        print(json.dumps(result,ensure_ascii=False))
    elif action == 'show':
        from library_ui import show
        show(ring)
    elif action == 'cleanup' and ring:
        shutil.rmtree(ring,ignore_errors=True)


if __name__=='__main__':
    main()
