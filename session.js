// For the installation session only. The next GNOME Shell loads extension.js.
imports.gi.versions.Gtk = '3.0';
const {AppIndicator3: App, Gdk, Gio, GLib, Gtk} = imports.gi;
const path = GLib.path_get_dirname(imports.system.programPath);
imports.searchPath.unshift(path);
const {Collection} = imports.collection;
const {Player} = imports.player;
const {Tracks, openClassical} = imports.tracks;
GLib.set_prgname('bbc-radio3');
GLib.set_application_name('BBC Radio 3');
Gtk.init(null);

const indicator = App.Indicator.new('bbc-radio3', 'audio-headphones-symbolic',
    App.IndicatorCategory.APPLICATION_STATUS);
indicator.set_title('BBC Radio 3');
indicator.set_label('R3', 'R3');
const menu = new Gtk.Menu();
const player = new Player(path, sync);
const tracks = new Tracks(syncTracks);
const library = new Collection(path, player, tracks, syncTracks, msg =>
    Gio.Subprocess.new(['/usr/bin/notify-send', '-a', 'BBC Radio 3', '-i',
        'audio-headphones-symbolic', 'BBC Radio 3', msg], Gio.SubprocessFlags.NONE));
function item(label, handler) {
    const row = new Gtk.MenuItem({label});
    if (handler)
        row.connect('activate', handler);
    else
        row.set_sensitive(false);
    menu.append(row);
    return row;
}
const status = item('BBC Radio 3');
const play = item('播放直播', () => player.toggle());
menu.append(new Gtk.SeparatorMenuItem());
function copy(text) {
    Gtk.Clipboard.get(Gdk.Atom.intern('CLIPBOARD', false)).set_text(text, -1);
}
const now = item('获取当前曲目', () => {
    if (tracks.current)
        copy(tracks.current.text);
    else
        tracks.refresh();
});
function search(track) {
    openClassical(track, Gdk.Display.get_default().get_app_launch_context(), path);
}
const apple = item('打开 Apple Music 古典乐作品页  ↗', () => search(tracks.current));
const saveCurrent = item('', () => library.save(tracks.current));
const recent = new Gtk.MenuItem({label: '最近播放'});
const submenu = new Gtk.Menu();
recent.set_submenu(submenu);
menu.append(recent);
const saveRecent = new Gtk.MenuItem({label: '☆ 收藏最近播放'});
const saveMenu = new Gtk.Menu();
saveRecent.set_submenu(saveMenu);
menu.append(saveRecent);
item('★ 我的收藏', () => library.open());
const saveRows = [];
const historyRows = [];
for (let i = 0; i < 4; i++) {
    const row = new Gtk.MenuItem({label: ''});
    row.connect('activate', () => {
        if (tracks.recent[i])
            search(tracks.recent[i]);
    });
    submenu.append(row);
    historyRows.push(row);
    const save = new Gtk.MenuItem({label: ''});
    save.connect('activate', () => library.save(tracks.recent[i]));
    saveMenu.append(save);
    saveRows.push(save);
}
function syncTracks() {
    library.sync();
    saveCurrent.set_label(library.caption(tracks.current));
    saveCurrent.visible = Boolean(tracks.current) || player.state === 'playing';
    saveRecent.visible = tracks.recent.length > 0;
    now.set_label(tracks.label);
    apple.visible = Boolean(tracks.current);
    recent.visible = tracks.recent.length > 0;
    historyRows.forEach((row, i) => {
        const track = tracks.recent[i];
        row.set_label(track ? track.line.replace('\n', '  ↗\n') : '');
        saveRows[i].set_label(track ? library.recentCaption(track) : '');
        saveRows[i].visible = Boolean(track);
        row.visible = Boolean(track);
    });
}
menu.append(new Gtk.SeparatorMenuItem());
let group = null;
for (const [rate, label] of [[320, '高清　320 kbps'], [96, '省流　96 kbps']]) {
    const row = Gtk.RadioMenuItem.new_with_label_from_widget(group, label);
    if (group === null)
        group = row;
    row.set_active(player.rate === rate);
    row.connect('toggled', () => {
        if (row.get_active())
            player.select(rate);
    });
    menu.append(row);
}
menu.append(new Gtk.SeparatorMenuItem());
item('复制直播地址', () => copy(player.url));
item('声音设置', () =>
    Gio.Subprocess.new(['/usr/bin/gnome-control-center', 'sound'], Gio.SubprocessFlags.NONE));

function sync() {
    tracks.setActive(player.active);
    syncTracks();
    status.set_label('BBC Radio 3  ·  ' + player.status);
    play.set_label(player.active ? '停止播放' : '播放直播');
    const icon = player.state === 'playing' ? 'audio-volume-high-symbolic'
        : player.active ? 'view-refresh-symbolic' : 'audio-headphones-symbolic';
    indicator.set_icon_full(icon, status.get_label());
}
sync();
menu.show_all();
syncTracks();
menu.connect('show', () => tracks.refresh());
indicator.set_menu(menu);
indicator.set_secondary_activate_target(play);
indicator.set_status(App.IndicatorStatus.ACTIVE);
const watch = Gio.bus_watch_name(Gio.BusType.SESSION, 'org.gnome.Shell',
    Gio.BusNameWatcherFlags.NONE, () => {}, () => Gtk.main_quit());
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, 15, () => {
    Gtk.main_quit();
    return GLib.SOURCE_REMOVE;
});
if (ARGV.includes('--resume'))
    player.start();
Gtk.main();
Gio.bus_unwatch_name(watch);
tracks.destroy();
player.destroy();
library.destroy();
indicator.set_status(App.IndicatorStatus.PASSIVE);
