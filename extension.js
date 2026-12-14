// GNOME Shell 42
const {Clutter, Gio, GObject, St} = imports.gi;
const Main = imports.ui.main;
const PanelMenu = imports.ui.panelMenu;
const PopupMenu = imports.ui.popupMenu;
const Me = imports.misc.extensionUtils.getCurrentExtension();
const {Collection} = Me.imports.collection;
const {Player} = Me.imports.player;
const {Tracks, openClassical} = Me.imports.tracks;

function copy(text) {
    St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
}

const RadioButton = GObject.registerClass(
class BbcRadioThreeButton extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'BBC Radio 3');
        this._tracks = new Tracks(() => this._syncTracks());
        this._player = new Player(Me.path, () => this._sync());
        this._library = new Collection(Me.path, this._player, this._tracks,
            () => this._syncTracks(), msg => Main.notify('BBC Radio 3', msg));
        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        this._icon = new St.Icon({style_class: 'system-status-icon'});
        box.add_child(this._icon);
        box.add_child(new St.Label({text: 'R3', y_align: Clutter.ActorAlign.CENTER}));
        this.add_child(box);

        this._status = new PopupMenu.PopupMenuItem('', {reactive: false, can_focus: false});
        this.menu.addMenuItem(this._status);
        this._play = new PopupMenu.PopupImageMenuItem('播放直播', 'media-playback-start-symbolic');
        this._play.connect('activate', () => this._player.toggle());
        this.menu.addMenuItem(this._play);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._now = new PopupMenu.PopupMenuItem('');
        this._now.label.clutter_text.set_single_line_mode(false);
        this._now.connect('activate', () => {
            if (this._tracks.current)
                copy(this._tracks.current.text);
            else
                this._tracks.refresh();
        });
        this.menu.addMenuItem(this._now);
        this._apple = new PopupMenu.PopupMenuItem('打开 Apple Music 古典乐作品页  ↗');
        this._apple.connect('activate', () =>
            openClassical(this._tracks.current, global.create_app_launch_context(0, -1), Me.path));
        this.menu.addMenuItem(this._apple);
        this._save = this.menu.addAction('', () => this._library.save(this._tracks.current));
        this._recent = new PopupMenu.PopupSubMenuMenuItem('最近播放');

        this.menu.addMenuItem(this._recent);
        this._saveRecent = new PopupMenu.PopupSubMenuMenuItem('☆ 收藏最近播放');
        this.menu.addMenuItem(this._saveRecent);
        this.menu.addAction('★ 我的收藏', () => this._library.open());
        this._saveRows = [];
        this._history = [];
        for (let i = 0; i < 4; i++) {
            const row = new PopupMenu.PopupMenuItem('');
            row.label.clutter_text.set_single_line_mode(false);
            row.connect('activate', () => {
                const track = this._tracks.recent[i];
                if (track)
                    openClassical(track, global.create_app_launch_context(0, -1), Me.path);
            });
            this._recent.menu.addMenuItem(row);
            this._history.push(row);
            const save = new PopupMenu.PopupMenuItem('');
            save.label.clutter_text.set_single_line_mode(false);
            save.connect('activate', () => this._library.save(this._tracks.recent[i]));
            this._saveRecent.menu.addMenuItem(save);
            this._saveRows.push(save);
        }
        this.menu.connect('open-state-changed', (_, open) => {
            if (open)
                this._tracks.refresh();
        });
        this._syncTracks();
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('音质'));
        this._rates = new Map();
        for (const [rate, label] of [[320, '高清　320 kbps'], [96, '省流　96 kbps']]) {
            const item = new PopupMenu.PopupMenuItem(label);
            item.connect('activate', () => this._player.select(rate));
            this.menu.addMenuItem(item);
            this._rates.set(rate, item);
        }
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this.menu.addAction('复制直播地址', () =>
            St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, this._player.url));
        this.menu.addAction('声音设置', () =>
            Gio.Subprocess.new(['/usr/bin/gnome-control-center', 'sound'], Gio.SubprocessFlags.NONE));
        this._sync();
    }

    _syncTracks() {
        const tracks = this._tracks;
        this._library.sync();
        this._save.label.text = this._library.caption(tracks.current);
        this._save.visible = Boolean(tracks.current) || this._player.state === 'playing';
        this._saveRecent.visible = tracks.recent.length > 0;
        this._now.label.text = tracks.label;
        this._apple.visible = Boolean(tracks.current);
        this._recent.visible = tracks.recent.length > 0;
        this._history.forEach((row, i) => {
            const track = tracks.recent[i];
            const save = this._saveRows[i];
            save.visible = Boolean(track);
            save.label.text = track ? this._library.recentCaption(track) : '';
            row.visible = Boolean(track);
            row.label.text = track ? track.line.replace('\n', '  ↗\n') : '';
        });
    }

    _sync() {
        const p = this._player;
        this._tracks.setActive(p.active);
        this._syncTracks();
        this._status.label.text = 'BBC Radio 3  ·  ' + p.status;
        this.accessible_name = this._status.label.text;
        this._icon.icon_name = p.state === 'playing' ? 'audio-volume-high-symbolic'
            : p.active ? 'view-refresh-symbolic' : 'audio-headphones-symbolic';
        this._play.label.text = p.active ? '停止播放' : '播放直播';
        this._play.setIcon(p.active ? 'media-playback-stop-symbolic' : 'media-playback-start-symbolic');
        for (const [rate, item] of this._rates)
            item.setOrnament(rate === p.rate ? PopupMenu.Ornament.DOT : PopupMenu.Ornament.NONE);
    }

    destroy() {
        this._tracks.destroy();
        this._player.destroy();
        this._library.destroy();
        super.destroy();
    }
});

class Extension {
    enable() {
        this._button = new RadioButton();
        Main.panel.addToStatusArea(Me.uuid, this._button, 0, 'right');
    }

    disable() {
        this._button.destroy();
        this._button = null;
    }
}

function init() {
    return new Extension();
}
