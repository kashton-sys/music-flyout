MUSIC FLYOUT FOR WINDOWS  (Windows 10 / 11)
===========================================

A media card in the style of ModernFlyouts. It pops up when a song changes or
you pause/play, and shows the cover, title, artist and album, previous /
play-pause / next, a timeline you can drag to jump around in the song, the
system volume, and shuffle / repeat. The card is tinted with the colours of the
current cover.

Works with anything that shows up in Windows' own media controls (the box
that appears when you press a volume key): Spotify, YouTube in Edge, Chrome or
Firefox, the Media Player app, and so on.

INSTALL
  1. If you don't have Python yet: install Python 3.13 from
     https://www.python.org/downloads/windows/
     and tick "Add python.exe to PATH" in the installer.
  2. Unzip this folder anywhere.
  3. Double-click setup.bat. It downloads what it needs (a few minutes the
     first time) and starts the flyout. No admin rights needed.

USING IT
  - Drag any empty part of the card to move it.
  - Drag the edges or corners to resize it; everything scales with it.
  - Drag the cover picture to make it bigger. When maximised, the controls
    move beside the cover and dragging the cover sizes it on the screen.
  - Buttons in the top-right corner: minimise, maximise, close.
    Double-click an empty part to maximise.
  - Click the timeline to jump to that part of the song.
  - The headphones icon in the notification area (bottom-right, maybe under
    the ^ arrow) shows/hides it; right-click it for Quit.
  - It starts automatically when you sign in.
  - While it runs, Windows' own volume / media popup is switched off and this
    card shows instead when you press the volume, mute, next or previous keys.
    Windows gets its popup back when you quit. To keep Windows' popup, untick
    "Use this card instead of Windows' own volume / media popup" in the
    headphones icon's right-click menu. (Windows 10; Windows 11's newer popup
    may still show.)

SHARP COVERS
  Spotify only gives Windows a small cover, so the card looks the album up on
  Apple, Deezer and MusicBrainz / Cover Art Archive and shows a high-resolution (up to 3000 px) version instead. Only the
  artist, album and song title are sent, and the card keeps Spotify's own
  cover if nothing clearly matches. Turn it off from the headphones icon's
  right-click menu.

SOUND EXTRAS
  - Level: the bar under the volume shows how loud the sound is right now.
  - Keep awake: plays a 15 Hz tone that's too low to hear, so a headset that
    turns itself off after a while of silence stays on. (While it's on,
    Windows treats audio as playing, so the PC won't go to sleep by itself.)
  - Headset play/pause button (also the keyboard's play/pause key):
      1 press  play / pause        4 presses  volume up 10%
      2 presses next song          5 presses  volume down 10%
      3 presses previous song
    Presses up to about 2 seconds apart count as one group, so the action
    happens about 2 seconds after your last press.
    To change what the presses do, how long it waits or how far the volume
    goes, or to turn it off: "Headset button..." in the right-click menu of
    the card or the headphones icon, or "Headset button" in the launcher.
  - No crackle: if the free LoudMax limiter (LoudMax64.dll, from
    https://loudmax.blogspot.com) is in Equalizer APO's VSTPlugins folder, the
    card adds it automatically, so big boosts stay loud without distorting.
    Without it, the card turns the overall level down a little instead.
    The white handle on the level bar sets how loud the sound may get at most
    (-12 to 0 dB, default -1 dB; double-click the bar to reset). The red-tinted
    part above it is what the limiter holds back.
  - Click protection: listens to the song before your boosts are added. Where
    they would push it too far over the top it turns the sound down, and back up
    when the song gets quieter. It slides the volume Windows keeps for each
    playing program, so there are no ticks or jumps, and puts it back afterwards.
    The amber handle on the level bar shows how far it is turned down; the white
    one is your own limit and stays put.
    Switch it on or off with the Auto button under the level bar, or by
    right-clicking the card. It can not remove clicks that are part of
    the recording. Needs Equalizer APO and a Windows 10 from 2020 or newer.
  - Surround (pick a mode from the "Surround" chip): headphone surround that
    puts the sound on virtual speakers in front of you, the recording's
    ambience behind you, and the whole thing in a virtual room. Anything in
    the centre (vocals, bass, kick) is left untouched so it stays clear.
      Music  - natural speakers-in-a-room sound
      Movie  - bigger room and clearer dialogue
      Game   - sharper left/right placement, small room
      Voice  - voices up front and clear (podcasts, calls)
    Stereo music has no "behind" information of its own, so for games with
    real 5.1/7.1 sound, Windows Sonic places things more exactly (turn the
    card's surround Off then).
  - Tone (while surround is on): Natural, Warm (fuller lows, softer top) or
    Bright (more detail and sparkle).
  - Leveler: evens out the volume. Quiet parts come up by up to 6 dB, loud
    parts stay under the ceiling you set on the level bar.
  - Loudness: like the loudness knob on a stereo, lifts the deep bass and top
    treble so music sounds full even at low volume. Drag it below zero to
    soften them instead, for a lighter, less boomy sound.
  - Bass, Treble, Loudness and Surround need Equalizer APO, because Windows has no
    equaliser of its own. It's free: https://sourceforge.net/projects/equalizerapo/
    Install it, tick your headset in its Device Selector, restart the PC,
    and the sliders appear on the card. Windows also has its own headphone
    surround: Settings > System > Sound > your headset > Spatial sound >
    Windows Sonic for Headphones.

REMOVE
  Double-click uninstall.bat.

IF SOMETHING GOES WRONG
  Problems are written to  %LOCALAPPDATA%\NowPlayingFlyout\log.txt
  (paste that into File Explorer's address bar).
