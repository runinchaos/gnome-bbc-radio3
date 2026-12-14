# BBC Radio 3 for GNOME

在 GNOME 顶栏收听 BBC Radio 3 直播，查看最近播放的曲目，跳转到 Apple Music 古典乐作品页，收藏作品和 30 秒音频片段。

## 技术栈

| 功能 | 技术 |
| --- | --- |
| 顶栏与菜单 | GNOME Shell 42、GJS、GSettings、AppIndicator |
| 直播与片段 | HLS、FFmpeg、FFplay、PulseAudio、AAC（96 kbps） |
| 曲目信息与作品匹配 | BBC Recent Tracks、Apple Music Classical、curl、Python 3 |
| 收藏夹 | PyGObject、GTK 3、SQLite |
| 导出与备份 | HTML、CSV、坚果云同步目录（可选） |
