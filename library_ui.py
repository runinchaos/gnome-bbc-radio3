"""GTK library window, separate from GNOME Shell."""
import json
import subprocess
from pathlib import Path
import nutstore

import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk, Gio, GLib, Pango
from library import CLIPS, HOME, connect, entries, export, remove, stamp


def pulse(*args, output=False):
    p = subprocess.run(['/usr/bin/pactl', *args], stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=1.5, check=True)
    return p.stdout


class Preview:
    def __init__(self, ring):
        self.ring = ring
        self.job = None
        self.muted = None
        self.playing = None
        self.button = None

    def live_sink(self):
        if not self.ring:
            return None
        try:
            pid = (self.ring/'pid').read_text().strip()
            for s in json.loads(pulse('-f','json','list','sink-inputs',output=True)):
                p = s.get('properties',{})
                if p.get('application.process.id') == pid and p.get('application.name') == 'BBC Radio 3':
                    return str(s['index']),s['mute']
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        return None

    def stop(self):
        if self.job:
            if self.job.poll() is None:
                self.job.terminate()
            self.job = None
        if self.muted is not None:
            try:
                if self.live_sink() == (self.muted, True):
                    pulse('set-sink-input-mute',self.muted,'0')
            except (OSError, subprocess.SubprocessError):
                pass
            self.muted = None
        if self.button:
            self.button.set_label(self.label)
        self.button = self.playing = None

    def toggle(self, row, button):
        same = self.playing == row['id']
        self.stop()
        if same:
            return
        sink = self.live_sink()
        if sink and not sink[1]:
            try:
                pulse('set-sink-input-mute',sink[0],'1')
                self.muted = sink[0]
            except (OSError,subprocess.SubprocessError):
                pass
        try:
            job = subprocess.Popen(['/usr/bin/ffplay','-nostats','-loglevel','error','-nodisp',
                '-autoexit',str(CLIPS/row['clip'])], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        except OSError:
            self.stop()
            raise
        self.job = job
        self.playing = row['id']
        self.button = button
        self.label = button.get_label()
        button.set_label('■  停止')
        def tick():
            if self.job is not job:
                return False
            if job.poll() is not None:
                self.stop()
                return False
            return True
        GLib.timeout_add(150,tick)


def label(text, style=None):
    l=Gtk.Label(label=text, xalign=0, selectable=False)
    l.set_ellipsize(Pango.EllipsizeMode.END)
    l.set_max_width_chars(55)
    l.set_tooltip_text(text)
    if style:
        l.get_style_context().add_class(style)
    return l


def action(text, callback, tooltip=None):
    b=Gtk.Button.new_with_label(text)
    b.set_valign(Gtk.Align.CENTER)
    b.connect('clicked',callback)
    if tooltip:
        b.set_tooltip_text(tooltip)
    return b


class Library(Gtk.ApplicationWindow):
    def __init__(self, app, ring):
        super().__init__(application=app,title='R3 · 我的收藏')
        self.set_default_size(890,535)
        self.set_size_request(610,340)
        self.set_icon_name('audio-headphones')
        self.db=connect()
        self.player=Preview(ring)
        self.source=0
        self.version=None
        self.connect('destroy',self.close_library)
        header=Gtk.HeaderBar(title='R3 · 我的收藏',show_close_button=True)
        self.set_titlebar(header)
        header.pack_start(action('打开文件夹',lambda _:self.open_uri(HOME.as_uri()),'打开本地收藏及音频目录'))
        if nutstore.enabled():
            header.pack_start(action('坚果云',lambda _:self.sync_cloud(True),'更新并打开 BBC-R3 同步目录'))
        self.exports=[]
        for fmt in ('html','csv'):
            btn=action('导出 '+fmt.upper(),lambda _,f=fmt:self.save_file(f))
            header.pack_end(btn)
            self.exports.append(btn)
        layout=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12,margin=16)
        self.add(layout)
        top=Gtk.Box(spacing=15)
        layout.pack_start(top,False,False,0)
        self.search=Gtk.SearchEntry(placeholder_text='搜索作品、作曲家或编号…')
        self.search.connect('search-changed',lambda _:self.filter_rows())
        top.pack_start(self.search,True,True,0)
        self.count=label('','dim-label')
        top.pack_end(self.count,False,False,0)
        self.scroll=Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        self.scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        layout.pack_start(self.scroll,True,True,0)
        self.list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.scroll.add(self.list)
        self.placeholder=Gtk.Label(margin=30,wrap=True,justify=Gtk.Justification.CENTER)
        self.placeholder.get_style_context().add_class('dim-label')
        self.list.set_placeholder(self.placeholder)
        self.placeholder.show()
        self.foot=label('片段保存在本机。试听时会暂时静音 R3 直播，结束后回到实时进度。','dim-label')
        layout.pack_start(self.foot,False,False,0)
        self.rows=[]
        self.refresh()
        self.show_all()
        self.filter_rows()
        self.source=GLib.timeout_add_seconds(1,self.refresh)
        if nutstore.enabled():
            self.sync_cloud()

    def sync_cloud(self,open_folder=False):
        cmd=['/usr/bin/python3','-I',str(Path(__file__).with_name('nutstore.py')),'sync']
        def done(child,res):
            try:
                _,out,_=child.communicate_utf8_finish(res)
                error=out.strip() if child.get_successful() else '更新失败，请检查坚果云目录'
            except GLib.Error as exc:
                error=str(exc)
            if not self.source:
                return
            self.foot.set_text(error or '已写入坚果云「BBC-R3」  ·  试听时自动静音直播')
            if open_folder and nutstore.DEST and nutstore.DEST.is_dir():
                self.open_uri(nutstore.DEST.as_uri())
        try:
            task=Gio.Subprocess.new(cmd,Gio.SubprocessFlags.STDOUT_PIPE)
            task.communicate_utf8_async(None,None,done)
        except GLib.Error as exc:
            self.foot.set_text(str(exc))

    def close_library(self,*_):
        if self.source:
            GLib.source_remove(self.source)
        self.player.stop()
        self.db.close()

    def open_uri(self, url):
        try:
            Gio.AppInfo.launch_default_for_uri(url,None)
        except GLib.Error as e:
            self.foot.set_text(str(e))

    def preview(self,row,btn):
        try:
            if not (CLIPS/row['clip']).is_file():
                raise FileNotFoundError('音频文件已移走')
            self.player.toggle(row,btn)
        except OSError as e:
            self.foot.set_text('无法试听 · '+str(e))

    def refresh(self,force=False):
        version=self.db.execute('PRAGMA data_version').fetchone()[0]
        if not force and self.version==version:
            return True
        self.version=version
        self.player.stop()
        self.rows=entries(self.db)
        for elem in self.list.get_children():
            self.list.remove(elem)
        for row in self.rows:
            box=Gtk.Box(spacing=10,margin=12)
            item=Gtk.ListBoxRow(activatable=False,selectable=False)
            item.add(box)
            info=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=3)
            box.pack_start(info,True,True,0)
            title=label(row['title'])
            attr=Pango.AttrList()
            attr.insert(Pango.attr_weight_new(Pango.Weight.BOLD))
            title.set_attributes(attr)
            info.pack_start(title,False,False,0)
            composer=row['artist']
            if row['catalog'] and row['catalog'].lower() not in row['title'].lower():
                composer+='  ·  '+row['catalog']
            info.pack_start(label(composer),False,False,0)
            detail='收藏 '+stamp(row['saved'])[:16]
            if row['first']:
                detail+='    首次收听 '+stamp(row['first'])[:10]
            info.pack_start(label(detail,'dim-label'),False,False,0)
            clip=row['clip']
            btn=action('▶  '+str(round(row['seconds'],1)).removesuffix('.0')+' 秒' if clip else '无片段',
                       lambda b,r=row:self.preview(r,b))
            btn.set_sensitive(bool(clip))
            box.pack_start(btn,False,False,0)
            work=action('作品页 ↗' if row['work_id'] else '搜索 ↗',lambda _,r=row:self.open_uri(r['url']),row['url'])
            work.set_sensitive(bool(row['url']))
            box.pack_start(work,False,False,0)
            erase=Gtk.Button.new_from_icon_name('user-trash-symbolic',Gtk.IconSize.BUTTON)
            erase.set_valign(Gtk.Align.CENTER)
            erase.set_tooltip_text('移除收藏')
            erase.connect('clicked',lambda _,r=row:self.delete(r))
            box.pack_start(erase,False,False,0)
            item.key=' '.join([row['title'],row['artist'],row['catalog'],row['work_id'] or '']).casefold()
            self.list.add(item)
        self.list.show_all()
        for b in self.exports:
            b.set_sensitive(bool(self.rows))
        self.filter_rows()
        return True

    def filter_rows(self):
        words=self.search.get_text().casefold().split()
        found=0
        for item in self.list.get_children():
            match=all(w in item.key for w in words)
            item.set_visible(match)
            found+=int(match)
        total=len(self.rows)
        self.count.set_text((f'{found} / ' if words else '')+f'{total} 项')
        self.placeholder.set_text('没有匹配的作品' if total else '还没有收藏\n从顶栏 R3 选择「收藏当前作品」或「收藏最近播放」')

    def delete(self,r):
        d=Gtk.MessageDialog(transient_for=self,modal=True,message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.CANCEL,text='从本机和坚果云移除这项收藏及片段？' if nutstore.enabled() else '移除这项收藏和关联的本地片段？')
        d.format_secondary_text(r['artist']+' · '+r['title'])
        d.add_button('移除',Gtk.ResponseType.ACCEPT)
        yes=d.run()==Gtk.ResponseType.ACCEPT
        d.destroy()
        if yes:
            self.player.stop()
            remove(self.db,r['id'])
            self.refresh(force=True)
            if nutstore.enabled():
                self.sync_cloud()

    def save_file(self,fmt):
        d=Gtk.FileChooserDialog(title='导出所有收藏',transient_for=self,modal=True,action=Gtk.FileChooserAction.SAVE)
        d.add_buttons('取消',Gtk.ResponseType.CANCEL,'保存',Gtk.ResponseType.ACCEPT)
        d.set_current_name('Radio3-Favorites.'+fmt)
        d.set_do_overwrite_confirmation(True)
        if d.run()==Gtk.ResponseType.ACCEPT:
            path=Path(d.get_filename())
            try:
                export(self.rows,path,fmt)
                self.foot.set_text('已导出到 '+str(path))
            except OSError as e:
                self.foot.set_text('导出失败 · '+str(e))
        d.destroy()


def show(ring):
    GLib.set_application_name('R3 · 我的收藏')
    GLib.set_prgname('bbc-radio3-favorites')
    app=Gtk.Application(application_id='org.gnome.Shell.Extensions.RadioThreeFavorites')
    def activate(application):
        win=application.get_active_window() or Library(application,ring)
        win.present()
    app.connect('activate',activate)
    app.run(['bbc-radio3-favorites'])
