// BBC RMS Recent Tracks, using the public CloudFront distribution directly.
const {Gio, GLib} = imports.gi;
const URL = 'https://d27609m9be2rgo.cloudfront.net/v2/services/bbc_radio_three/segments/latest?experience=domestic&offset=0&limit=5';

function clean(value) {
    return typeof value === 'string' ? value.replace(/[\s\x00-\x1f]+/g, ' ').trim() : '';
}

function shorten(text, max) {
    return text.length <= max ? text : text.slice(0, max - 1).trimEnd() + '…';
}

function titleLines(title) {
    if (title.length <= 45)
        return title;
    const space = title.lastIndexOf(' ', 45);
    const pos = space < 24 ? 45 : space;
    return title.slice(0, pos) + '\n' + shorten(title.slice(pos).trimStart(), 45);
}

var Tracks = class Tracks {
    constructor(changed) {
        this._changed = changed;
        this._timer = 0;
        this._expire = 0;
        this._proc = null;
        this.current = null;
        this.recent = [];
        this.message = '获取当前曲目';
        this._last = 0;
    }

    setActive(active) {
        if (active === Boolean(this._timer))
            return;
        this._clearExpiry();
        if (active) {
            this.refresh();
            this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 20, () => {
                this.refresh();
                return GLib.SOURCE_CONTINUE;
            });
        } else {
            GLib.source_remove(this._timer);
            this._timer = 0;
            this._cancel();
            this._last = 0;
            this._update([], '获取当前曲目');
        }
    }

    refresh() {
        if (this._proc || GLib.get_monotonic_time() - this._last < 8000000)
            return;
        this._last = GLib.get_monotonic_time();
        if (!this.current && !this.recent.length)
            this._update([], '正在获取曲目…');
        let proc;
        try {
            proc = Gio.Subprocess.new(['/usr/bin/curl', '-q', '--noproxy', '*', '-fsS',
                '--max-time', '9', '--max-filesize', '65536', '--include', URL],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
        } catch (e) {
            this._update([], '曲目信息暂不可用');
            return;
        }
        this._proc = proc;
        proc.communicate_utf8_async(null, null, (child, result) => {
            if (this._proc !== child)
                return;
            this._proc = null;
            let items;
            try {
                const [, raw] = child.communicate_utf8_finish(result);
                const split = raw.indexOf('\r\n\r\n');
                const age = /^age:\s*(\d+)/im.exec(raw.slice(0, split));
                if (!child.get_successful() || split < 0 || (age && Number(age[1]) > 90))
                    throw new Error('No fresh data');
                items = JSON.parse(raw.slice(split + 4)).data.filter(t =>
                    t.segment_type === 'music' && t.titles && t.offset).map(t => {
                    const artist = clean(t.titles.primary);
                    const title = clean(t.titles.secondary);
                    const text = [artist, title, clean(t.titles.tertiary)].filter(Boolean).join(' — ');
                    return {id: t.id || t.urn || text, text, ...searchInfo(artist, title),
                        now: t.offset.now_playing === true,
                        line: [shorten(artist, 42), shorten(title, 45)].filter(Boolean).join('\n'),
                        artist: shorten(artist, 32),
                        title: titleLines(title)};
                }).filter(t => t.text);
            } catch (e) {
                this._update([], '曲目信息暂不可用');
                return;
            }
            this._update(items, 'BBC 暂未标注当前曲目');
            if (!this._timer) {
                this._clearExpiry();
                this._expire = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 45, () => {
                    this._expire = 0;
                    this._update([], '获取当前曲目');
                    return GLib.SOURCE_REMOVE;
                });
            }
        });
    }

    _update(items, message) {
        this.current = items.find(t => t.now) || null;
        this.recent = items.filter(t => !t.now).slice(0, 4);
        this.message = message;
        this._changed();
    }

    get label() {
        const track = this.current;
        if (!track)
            return this.message;
        return '正在播出 · ' + track.artist + (track.title ? '\n' + track.title : '');
    }

    _clearExpiry() {
        if (this._expire) {
            GLib.source_remove(this._expire);
            this._expire = 0;
        }
    }

    _cancel() {
        if (this._proc) {
            this._proc.force_exit();
            this._proc = null;
        }
    }

    destroy() {
        this._changed = () => {};
        this._clearExpiry();
        this.setActive(false);
        this._cancel();
    }
};

// Search by catalogue number when possible. BBC movement annotations and
// translated nicknames often suppress results for an otherwise known work.
function searchInfo(artist, title) {
    // A film score may be indexed under its movie, with a different
    // composer credit from the medley. Preserve the full title for the work matcher.
    const film = title.match(/[(（]\s*from\s+(?:the\s+(?:film|movie|musical)\s+)?["“‘']?(.+?)["”’']?\s*[)）]\s*$/i);
    const shortTitle = title.replace(/\s*[(（]from\s+.+[)）]\s*$/i, '').trim();
    const movie = film ? film[1].trim() : shortTitle.replace(/\s+medley$/i, '').trim();
    const catalog = title.match(/\b(Op|WoO|BWV|HWV|K|KV|RV|D|S|BuxWV|WAB|Hob|TWV)\.?\s*((?:[IVX]+:)?\d+[a-z]?(?:[.:]\d+[a-z]?)?)(?:\s*(?:,?\s*No\.?|\/)\s*(\d+[a-z]?))?\b/i);
    let work = title;
    if (catalog && artist) {
        work = catalog[1] + ' ' + catalog[2] + (catalog[3] ? ' No ' + catalog[3] : '');
    } else {
        work = title.replace(/\s*\([^)]*(?:mvt|movt|movement|arr\.|excerpt|finale)[^)]*\)\s*$/i, '')
            .replace(/\s+['‘“"].+['’”"]\s*$/u, '')
            .replace(/\s+[-–—:]\s*(?:[IVX]+\.|\d+\.|\d+(?:st|nd|rd|th)\s+(?:mvt|movement)).*$/i, '');
    }
    const isScore = Boolean(film) || /\bmedley$/i.test(title);
    const main = isScore && movie ? movie : [artist, work.trim() || title].filter(Boolean).join(' ');
    const reduced = (isScore ? shortTitle : work.split(/\s+[-–—:]\s+|\s+\(/)[0]).trim();
    const lastName = artist.split(/\s+(?:&|and)\s+/i)[0].split(/\s+/).pop();
    const alt = catalog && lastName ? lastName + ' ' + work : reduced;
    return {main, alt, fullArtist: artist, fullTitle: title};
}

const cache = new Map();
const pending = new Set();
const base = 'https://classical.music.apple.com/cn/';

function openClassical(track, appContext, path) {
    if (!track)
        return;
    const key = JSON.stringify([track.fullArtist, track.fullTitle]);
    if (pending.has(key))
        return;
    const search = base + 'search?term=' + encodeURIComponent(track.main);
    const launch = url => {
        pending.delete(key);
        if (!/^https:\/\/classical\.music\.apple\.com\/cn\/(work\/[A-Za-z0-9_-]+|search\?term=[a-zA-Z0-9%_.~!-]+)$/.test(url))
            url = search;
        if (url.startsWith(base + 'work/')) {
            if (cache.size >= 64)
                cache.delete(cache.keys().next().value);
            cache.set(key, url);
        }
        Gio.AppInfo.launch_default_for_uri_async(url, appContext, null, (_, result) => {
            try {
                Gio.AppInfo.launch_default_for_uri_finish(result);
            } catch (e) {
                logError(e, '无法打开 Apple Music 古典乐');
            }
        });
    };
    if (cache.has(key)) {
        launch(cache.get(key));
        return;
    }
    pending.add(key);
    try {
        const proc = Gio.Subprocess.new(['/usr/bin/python3', '-I', path + '/works.py',
            track.fullArtist, track.fullTitle, track.main, track.alt],
        Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
        proc.communicate_utf8_async(null, null, (child, result) => {
            let url = search;
            try {
                const [, output] = child.communicate_utf8_finish(result);
                if (child.get_successful())
                    url = output.trim();
            } catch (e) {
                logError(e, '作品查询失败，改用搜索');
            }
            launch(url);
        });
    } catch (e) {
        launch(search);
    }
}
