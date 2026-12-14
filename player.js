// Shared by the Shell button and the one-session AppIndicator.
const {Gio, GLib} = imports.gi;
const ROOT = 'https://as-hls-ww-live.akamaized.net/pool_23461179/live/ww/bbc_radio_three/bbc_radio_three.isml/';
const SETTINGS = 'org.gnome.shell.extensions.bbc-radio3';
const SECOND = 1000000;

var Player = class Player {
    constructor(path, changed) {
        const source = Gio.SettingsSchemaSource.new_from_directory(
            path + '/schemas', Gio.SettingsSchemaSource.get_default(), false);
        this._settings = new Gio.Settings({settings_schema: source.lookup(SETTINGS, false)});
        this.rate = this._settings.get_int('bitrate') === 96 ? 96 : 320;
        this._changed = changed;
        this._proc = null;
        this._timer = 0;
        this._failures = 0;
        this.active = false;
        this.state = 'idle';
        this.status = '未收听';
        this.connectedAt = 0;
        this.ring = null;
        const runtime = GLib.get_user_runtime_dir();
        const dir = (runtime.startsWith('/run/user/') ? runtime : '/dev/shm') + '/bbc-radio3-' + GLib.uuid_string_random();
        // Keep rolling audio off persistent storage.
        if ((dir.startsWith('/run/user/') || dir.startsWith('/dev/shm/')) &&
            GLib.mkdir_with_parents(dir, 0o700) === 0)
            this.ring = dir;
    }

    mark(id) {
        if (!this.ring)
            return;
        try {
            GLib.file_set_contents(this.ring + '/current', id);
        } catch (e) {
            logError(e, 'R3 缓存标记失败');
        }
    }

    get url() {
        return ROOT + 'bbc_radio_three-audio=' + this.rate + '000.norewind.m3u8';
    }

    _show(state, text) {
        this.state = state;
        this.status = text;
        this._changed();
    }

    toggle() {
        if (this.active)
            this.stop();
        else
            this.start();
    }

    select(rate) {
        if (this.rate === rate || (rate !== 320 && rate !== 96))
            return;
        this.rate = rate;
        this._settings.set_int('bitrate', rate);
        if (this.active)
            this.start();
        else
            this._changed();
    }

    start() {
        this._failures = 0;
        this.active = true;
        this._connect();
    }

    _connect() {
        this._clear();
        this._show('connecting', '正在连接…');
        const launcher = new Gio.SubprocessLauncher({
            flags: Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
        });
        // Clear only this child's proxy environment. Never change the desktop proxy.
        for (const key of ['http_proxy', 'https_proxy', 'all_proxy'])
            for (const variant of [key, key.toUpperCase()])
                launcher.unsetenv(variant);

        let proc;
        try {
            this.connectedAt = Date.now();
            const args = [
                '/usr/bin/ffmpeg', '-nostdin', '-nostats', '-loglevel', 'error',
                '-progress', 'pipe:1', '-stats_period', '1', '-tls_verify', '1',
                '-rw_timeout', '12000000', '-i', this.url, '-map', '0:a:0',
                '-f', 'pulse', '-name', 'BBC Radio 3', '-stream_name',
                'Radio 3 · ' + this.rate + ' kbps', '-buffer_duration', '1000', 'default',
            ];
            if (this.ring) {
                // The PulseAudio sink clocks the same decoded stream. No microphone
                // or desktop audio is opened. Completed segments wrap in tmpfs.
                args.push('-y', '-map', '0:a:0', '-c:a', 'pcm_s16le', '-ar', '48000',
                    '-ac', '2', '-f', 'segment', '-segment_time', '1', '-segment_wrap',
                    '45', '-segment_format', 's16le', this.ring + '/%03d.pcm');
            }
            proc = launcher.spawnv(args);
        } catch (e) {
            this.active = false;
            this._show('error', '无法启动 FFmpeg');
            return;
        }
        this._proc = proc;
        if (this.ring) {
            try {
                GLib.file_set_contents(this.ring + '/pid', proc.get_identifier());
            } catch (e) {
                logError(e, 'R3 缓存状态写入失败');
            }
        }
        const stream = new Gio.DataInputStream({base_stream: proc.get_stdout_pipe()});
        let lastTick = GLib.get_monotonic_time();
        let lastAudio = 0;
        const read = () => stream.read_line_async(GLib.PRIORITY_DEFAULT, null, (input, res) => {
            let line;
            try {
                [line] = input.read_line_finish_utf8(res);
            } catch (e) {
                if (this._proc === proc)
                    this._retry();
                return;
            }
            if (this._proc !== proc || line === null)
                return;
            if (line.startsWith('out_time_us=')) {
                const audio = Number(line.slice(12));
                if (audio > lastAudio) {
                    lastAudio = audio;
                    lastTick = GLib.get_monotonic_time();
                    if (audio > 15 * SECOND)
                        this._failures = 0;
                    if (this.state !== 'playing' && audio >= 500000)
                        this._show('playing', '直播中 · ' + this.rate + ' kbps');
                }
            }
            read();
        });
        read();
        proc.wait_async(null, (child, res) => {
            child.wait_finish(res);
            if (this._proc === child) {
                this._proc = null;
                this._retry();
            }
        });
        // A stale HLS manifest can leave ffmpeg alive but no longer delivering sound.
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 3, () => {
            if (GLib.get_monotonic_time() - lastTick < 22 * SECOND)
                return GLib.SOURCE_CONTINUE;
            this._timer = 0;
            this._retry();
            return GLib.SOURCE_REMOVE;
        });
    }

    _retry() {
        this._clear();
        const delay = Math.min(30, 2 ** Math.min(++this._failures, 5));
        this._show('retry', '播放中断 · ' + delay + ' 秒后重试');
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, delay, () => {
            this._timer = 0;
            this._connect();
            return GLib.SOURCE_REMOVE;
        });
    }

    _clear() {
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = 0;
        }
        if (this._proc) {
            const child = this._proc;
            this._proc = null;
            child.force_exit();
        }
    }

    stop() {
        this.active = false;
        this._clear();
        this._show('idle', '未收听');
    }

    destroy() {
        this._changed = () => {};
        this.stop();
    }
};
