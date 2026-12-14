// Shared by the GNOME button and the current-session AppIndicator.
const {Gio, GLib} = imports.gi;

var Collection = class Collection {
    constructor(path, player, tracks, update, notify) {
        this.path = path;
        this.player = player;
        this.tracks = tracks;
        this.update = update;
        this.notify = notify;
        this.previous = null;
        this.marker = null;
        this.heard = new Map();
        this.pending = new Set();
        this.saved = new Set();
        this.closed = false;
    }

    _run(action, payload, callback = null) {
        try {
            const p = Gio.Subprocess.new(['/usr/bin/python3', '-I', this.path + '/library.py',
                action, this.player.ring || '', JSON.stringify(payload)],
            Gio.SubprocessFlags.STDOUT_PIPE);
            p.communicate_utf8_async(null, null, (child, res) => {
                let result = null;
                try {
                    const [, out] = child.communicate_utf8_finish(res);
                    if (child.get_successful() && out)
                        result = JSON.parse(out);
                } catch (e) {
                    logError(e, 'R3 收藏操作失败');
                }
                if (!this.closed && callback)
                    callback(result);
            });
        } catch (e) {
            if (callback)
                callback(null);
        }
    }

    sync() {
        if (this.closed)
            return;
        const track = this.tracks.current;
        const player = this.player;
        const id = player.state === 'playing' && track ? track.id : null;
        const old = this.previous;
        const marker = player.state === 'playing' ? (id || '') : '!stopped';
        if (this.marker === marker)
            return;
        this.marker = marker;
        player.mark(marker);
        const now = Date.now();
        if (old) {
            old.end = now;
            this._run('freeze', old);
        }
        this.previous = null;
        if (id) {
            const first = this.heard.get(id);
            const entry = {id, start: now, first: first ? first.first : now};
            this.previous = entry;
            this.heard.set(id, entry);
            if (this.heard.size > 12)
                this.heard.delete(this.heard.keys().next().value);
        }
    }

    caption(track) {
        if (!track)
            return this.pending.has('anonymous') ? '正在保存片段…' : '保存最近 30 秒';
        if (this.pending.has(track.id))
            return '正在收藏…';
        if (this.saved.has(track.id))
            return '★ 已收藏 · 查看收藏夹';
        return this.heard.has(track.id) && this.player.ring ?
            '☆ 收藏当前作品和 30 秒片段' : '☆ 收藏当前作品';
    }

    recentCaption(track) {
        const star = this.saved.has(track.id) ? '★' : this.pending.has(track.id) ? '…' : '☆';
        return star + ' ' + track.line;
    }

    save(track) {
        if (!track && this.player.state !== 'playing')
            return;
        const now = Date.now();
        const id = track ? track.id : 'clip-' + now;
        const key = track ? id : 'anonymous';
        if (this.pending.has(key))
            return;
        if (this.saved.has(id)) {
            this.open();
            return;
        }
        const heard = this.heard.get(id);
        const data = {id, time: now, artist: track ? track.fullArtist : 'BBC Radio 3',
            title: track ? track.fullTitle : '', main: track ? track.main : '',
            alt: track ? track.alt : '', live: !track || (heard && !heard.end),
            first: heard ? heard.first : (!track ? now : 0),
            start: heard ? heard.start : (!track ? this.player.connectedAt : 0),
            end: heard && heard.end ? heard.end : now, known: Boolean(track)};
        this.pending.add(key);
        this.update();
        this._run('save', data, result => {
            this.pending.delete(key);
            if (track && result && result.ok && (!data.live || result.seconds >= 30))
                this.saved.add(id);
            this.update();
            this.notify(result ? result.message : '未能写入收藏夹，请检查可用空间。');
        });
    }

    open() {
        this._run('show', {}, () => {
            this.saved.clear();
            this.update();
        });
    }

    destroy() {
        this.closed = true;
        this.player.mark('!stopped');
        if (this.player.ring)
            this._run('cleanup', {});
    }
};
