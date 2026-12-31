"""Music Flyout for Windows (Windows 10/11).

A media card in the style of ModernFlyouts: it pops up when the song changes or
you pause/play, and shows the cover, title, artist and album, previous /
play-pause / next, a timeline you can drag to jump around in the song, the
system volume, and shuffle / repeat. The card is tinted with the colours of the
current cover. It works with anything that shows up in Windows' own media
controls: Spotify, YouTube in Edge/Chrome/Firefox, the Media Player app, etc.

The card behaves like a small window: drag any empty part of it to move it,
drag its edges or corners to resize it (everything scales with it), drag the
cover to make it bigger, and use the buttons in its corner to minimise,
maximise or close it. Double-clicking an empty part also maximises. When
maximised, the controls move beside the cover so it can use the full height.
The headphones icon in the taskbar's notification area shows or hides it.

Sound extras:
  - Level: a meter showing how loud the audio is right now.
  - Surround modes (Music / Movie / Game / Voice), Tone styles and the
    Leveler: a headphone virtualizer and volume leveler (see surround_lines).
  - Bass / Treble / Loudness / Surround: need the free Equalizer APO (Windows has no
    built-in equaliser); the card writes its settings into Equalizer APO.
  - Click protection: listens to the song before the boosts are added, works out how
    far they would push it over the top, and turns just that song down enough.
  - Keep awake: plays a 15 Hz tone too low to hear, so a headset that switches
    itself off after a while of silence stays on.
  - Headset play/pause button: 1 press play/pause, 2 next, 3 previous,
    4 volume up, 5 volume down. "Headset button..." in the menus changes all that.

  pythonw now_playing_flyout.pyw          start (or show the card if running)
  pythonw now_playing_flyout.pyw --background   start hidden (used at sign-in)
  python  now_playing_flyout.pyw --demo   preview with made-up song data
"""
import asyncio
import colorsys
import array
import datetime
import itertools
import json
import math
import operator
import os
import struct
import sys
import threading
import time
import traceback

STARTED = time.monotonic()  # to log how long startup takes

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QActionGroup, QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QImage,
                           QLinearGradient, QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout, QLabel, QMenu,
                               QPushButton, QSizePolicy, QSlider, QStyle, QStyleOptionSlider, QSystemTrayIcon, QVBoxLayout,
                               QWidget)

APP_NAME = "Music Flyout for Windows"
# Behind-the-scenes names (install folder, saved settings, single-copy check) keep the
# app's original id, so updates replace the existing install and keep its settings.
DEMO = "--demo" in sys.argv
LOG_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "NowPlayingFlyout")
COLUMN_WIDTH = 330  # everything beside the cover
ART_SIZE = 180
# How the small card can be arranged (chosen in the menus). Full screen always looks the same.
LAYOUTS = [("beside", "Beside (default)"), ("overlay", "Overlay: picture fills the card"),
           ("equalizer", "Equalizer: upright tone sliders"), ("dials", "Dials: round tone knobs"),
           ("mini", "Mini: just the basics"), ("split", "Split: picture in the middle"),
           ("strip", "Strip: one long bar")]
FOLDING = ("overlay", "mini", "strip")  # these keep the less used controls behind "More"
SMALLEST = {"overlay": (420, 440), "mini": (350, 0), "strip": (920, 0), "split": (940, 0)}
SMALL_COVER = 88  # in mini and strip
LEAST_COVER = 100  # the smallest you can drag it to beside the controls
COVER_SIZES = [(0.4, "Small picture"), (0.65, "Medium picture"), (1.0, "Big picture")]  # share of the card's height
MAX_TEXT_SCALE = 2.2
EDGE = 8
MARGIN = 24
DEFAULT_ACCENT = (0.55, 0.70, 1.0)
ICON_FONT = "Segoe MDL2 Assets"  # built into Windows 10 and 11
GLYPH = {"prev": "", "play": "", "pause": "", "next": "", "volume": "",
         "mute": "", "min": "", "max": "", "restore": "", "close": "",
         "headphones": ""}

TONE_HZ = 15          # keep-awake tone: far below what people can hear
TONE_LEVEL = 0.004    # about -48 dB: quiet, but not digital silence
METER_RANGE_DB = 45   # the level meter shows the top 45 dB
VOLUME_STEP = 10      # percent, for the headset button (can be changed in its window)
CLICK_GAP_MS = 2000   # presses closer together than this count as one group (the Stealth 600X
                      # needs about a second between presses; 2 s leaves room to spare)
# What presses of the headset button can do, and what 1 to 5 of them do until you pick something else.
HEADSET_ACTIONS = [("play", "Play / pause"), ("next", "Next song"), ("last", "Song before"),
                   ("restart", "Start this song again"), ("forward", "Skip 10 seconds ahead"),
                   ("back", "Go 10 seconds back"), ("volume_up", "Volume up"), ("volume_down", "Volume down"),
                   ("mute", "Mute / unmute"), ("shuffle", "Shuffle on / off"), ("repeat", "Repeat on / off"),
                   ("card", "Show / hide this app's card"), ("awake", "Keep awake on / off"),
                   ("guard", "Click protection (Auto) on / off"), ("nothing", "Nothing")]
HEADSET_NORMAL = ("play", "next", "last", "volume_up", "volume_down")
HEADSET_WAITS = [(1000, "1 second"), (1500, "1.5 seconds"), (2000, "2 seconds (normal)"), (2500, "2.5 seconds"),
                 (3000, "3 seconds")]
HEADSET_STEPS = [(2, "2%"), (5, "5%"), (10, "10% (normal)"), (15, "15%"), (20, "20%")]
LIMITER_DLL = "LoudMax64.dll"  # free limiter, in Equalizer APO's VSTPlugins folder
LIMITER_CEILING_DB = -1.0      # default for the loudest the limiter lets the sound get
CEILING_LOWEST_DB = -12.0      # how far down the ceiling handle on the level bar can go
LEVELER_DB = -6.0              # Leveler: quiet parts come up by up to this much (limiter threshold)
HEADROOM_SHARE = 0.5  # without the limiter: how much of a boost is taken back off the overall level (1 = all)
GUARD_ALLOWED_DB = 3   # click protection: the limiter may hold back this much (it does that cleanly) before a song is turned down
GUARD_MOST_DB = 12     # and the most a song is ever turned down without the limiter
GUARD_GENTLE = 0.7     # with the limiter, which catches the rest cleanly: only this share of it,
GUARD_GENTLE_DB = 3.5  # and no more than this (more was heard as too harsh), except that songs
GUARD_FAR_DB = 7       # further over than this get half of the rest on top
GUARD_CEILING_DB = -2.0  # (reckoned from here, also when your own ceiling is higher)
GUARD_WINDOW = 8       # seconds of the song it goes by
COVER_RETRY_SECONDS = (0.5, 1, 1, 2, 3, 5, 10)  # waits between tries for a song's picture; the last one repeats
COVER_SEARCH_TRIES = (5, 10, 20, 40)  # failed tries after which the picture is searched for online instead
HD_RETRY_SECONDS = (5, 15, 30, 60)  # after pressing the reload button: waits between searches for a sharp cover
EQ_FILE = "nowplayingflyout.txt"
EQ_URL = "https://sourceforge.net/projects/equalizerapo/"
UPDATE_URL = "https://github.com/kashton-sys/music-flyout/releases/latest/download/version.json"
UPDATE_FIRST_CHECK_MS = 3 * 60 * 1000   # not right at sign-in, when the PC is busy
UPDATE_CHECK_MS = 6 * 60 * 60 * 1000
LAUNCHER = os.path.join(os.environ.get("LOCALAPPDATA", ""), "MusicFlyoutLauncher", "Music Flyout Launcher.exe")


def flag(settings, key, default=False):
    value = settings.value(key, default)
    return value if isinstance(value, bool) else str(value).lower() == "true"


def press_action(settings, count):
    """What this many presses of the headset button do."""
    normal = HEADSET_NORMAL[count - 1]
    action = settings.value("headset_press_%d" % count, normal)
    return action if action in dict(HEADSET_ACTIONS) else normal


def number(settings, key, choices, default):
    """A saved number, if it is one of the choices."""
    try:
        value = int(settings.value(key, default))
    except (TypeError, ValueError):
        return default
    return value if value in dict(choices) else default


def log(*parts):
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "log.txt"), "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + " ".join(map(str, parts)) + "\n")
    except OSError:
        pass


def seconds(value):
    """WinRT time spans arrive as timedelta (or 100 ns ticks in some versions)."""
    if value is None:
        return 0.0
    return value.total_seconds() if hasattr(value, "total_seconds") else value / 10_000_000


def clock(secs):
    secs = max(0, int(secs))
    return "%d:%02d" % divmod(secs, 60)


# ---- media sessions (Windows' "Global System Media Transport Controls") -----
class Media(QObject):
    """Reads the current media session in a background thread and sends commands to it."""
    state = Signal(dict)
    cover = Signal(bytes)
    cover_note = Signal(str)  # what the badge on the cover says
    cover_busy = Signal(bool)  # still working on the picture (lights up the reload button)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.manager = None
        self.art_key = None
        self.cover_task = None
        self.cover_app = ""
        self.has_song = False
        self.keep_checking = False  # the reload button was pressed for this song
        self.hd_searching = None  # the song a sharp cover is being searched for right now
        self.stopping = False  # set when the app closes, so this thread stops talking to the card
        self.hd_covers = True
        self.hd_cache = {}
        threading.Thread(target=self.run, daemon=True).start()

    async def upgrade_cover(self, key, original):
        """Swap the small cover Windows gives us for a large one (up to 3000 px) from iTunes search.
        False if there was none to be found (this time)."""
        title, artist, album = key
        if not artist:
            return True
        limit = match_limit
        data = self.hd_cache.get(key)
        if not data:
            self.hd_searching = key
            try:
                data = await self.loop.run_in_executor(None, find_hd_cover, title, artist, album, original)
            finally:
                if self.hd_searching == key:
                    self.hd_searching = None
            if limit != match_limit:
                return True  # the setting changed while searching: a newer search takes over
            if data:  # failures aren't remembered, so a song is retried once the network is up
                if len(self.hd_cache) >= 20:  # big pictures: keep only a few in memory
                    self.hd_cache.clear()
                self.hd_cache[key] = data
        if self.art_key == key and not self.stopping:  # still the same song
            if data:
                self.cover.emit(data)
                self.cover_note.emit("HD from " + COVER_SOURCES.get(hash(data), "online"))
            else:
                self.cover_note.emit("No HD found")
        return bool(data)

    def reload_cover(self):
        """The reload button: get the picture again and keep checking until it is there."""
        self.loop.call_soon_threadsafe(self.start_reload)

    def start_reload(self):
        key = self.art_key
        if not key or not self.has_song:
            self.cover_busy.emit(False)
            return
        self.keep_checking = True
        if self.hd_searching == key and not self.cover_task.done():
            self.cover_busy.emit(True)
            return  # already searching: it carries on by itself if this search finds nothing
        self.hd_cache.pop(key, None)
        self.start_cover(key)

    def start_cover(self, key):
        if self.cover_task:
            self.cover_task.cancel()  # stop trying for the previous song
        self.cover_task = self.loop.create_task(self.load_cover(key, self.cover_app))

    def run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self.poll())
        except Exception:
            log("media thread stopped:", traceback.format_exc())
            self.failed.emit("Could not read Windows media controls. Details are in " + LOG_DIR)

    async def poll(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        self.manager = await Manager.request_async()
        while not self.stopping:
            try:
                info = await self.read()
                if self.stopping:
                    break
                self.state.emit(info)
                key = (info.get("title"), info.get("artist"), info.get("album"))
                self.has_song = bool(info.get("title"))
                if self.has_song and key != self.art_key:
                    self.art_key, self.cover_app, self.keep_checking = key, info.get("app"), False
                    self.start_cover(key)
            except Exception:
                log("poll error:", traceback.format_exc())
            await asyncio.sleep(0.5)

    async def load_cover(self, key, app):
        self.cover_busy.emit(True)
        try:
            await self.try_cover(key, app)
        finally:
            # A newer attempt may have taken over: then it decides when the work is done.
            if asyncio.current_task() is self.cover_task and not self.stopping:
                self.cover_busy.emit(False)

    async def try_cover(self, key, app):
        """Show the song's picture. Players often announce a song before its picture is
        ready, so keep trying until it loads or another song starts."""
        tries = 0
        while self.art_key == key and not self.stopping:
            tries += 1
            problem = "no picture yet"
            small, image = b"", QImage()
            try:
                small = await asyncio.wait_for(self.read_cover(key), 10)
                image = QImage.fromData(small) if small else image
            except Exception as error:
                problem = "%s %s" % (type(error).__name__, error)
            if self.art_key != key or self.stopping:
                return
            if not image.isNull():
                if tries > 1:
                    log("picture for", key[0], "loaded on try", tries)
                self.cover.emit(small)
                self.cover_note.emit("Searching for HD..." if self.hd_covers and key[1] else "Original")
                if self.hd_covers:
                    await self.search_hd(key, trim_spotify(image, app))
                return
            if key in self.hd_cache and self.has_song:  # found online earlier
                self.show_found(self.hd_cache[key])
                return
            if tries == 1:
                log("picture for", key[0], "did not load, retrying:", problem)
                if not self.keep_checking:
                    self.cover.emit(b"")  # don't leave the previous song's picture up
            if self.has_song:
                self.cover_note.emit("No picture yet, still checking (try %d)" % tries)
                if tries in COVER_SEARCH_TRIES and self.hd_covers and key[1] and await self.search_missing(key):
                    return
            # Quick at first, then every 10 seconds for as long as the song is on.
            await asyncio.sleep(COVER_RETRY_SECONDS[min(tries, len(COVER_RETRY_SECONDS)) - 1])

    def show_found(self, data):
        self.cover.emit(data)
        self.cover_note.emit("Found on " + COVER_SOURCES.get(hash(data), "the internet"))

    async def search_missing(self, key):
        """Some songs never get a picture from the player (Spotify does this now and then):
        look it up by name instead. True once a picture is showing."""
        self.cover_note.emit("The player has no picture, still checking online")
        self.hd_searching = key
        try:
            data = await self.loop.run_in_executor(None, find_missing_cover, *key)
        finally:
            if self.hd_searching == key:
                self.hd_searching = None
        if not data or self.art_key != key or self.stopping:
            return False
        if len(self.hd_cache) >= 20:
            self.hd_cache.clear()
        self.hd_cache[key] = data
        self.show_found(data)
        return True

    async def search_hd(self, key, original):
        """Search once, or a few more times if the reload button was pressed."""
        found = await self.upgrade_cover(key, original)
        for number, wait in enumerate(HD_RETRY_SECONDS, 2):
            if found or not (self.keep_checking and self.hd_covers) or self.art_key != key or self.stopping:
                return
            self.cover_note.emit("No HD yet, checking again (try %d of %d)" % (number, len(HD_RETRY_SECONDS) + 1))
            await asyncio.sleep(wait)
            if self.art_key == key and not self.stopping:
                found = await self.upgrade_cover(key, original)

    async def read(self):
        session = self.manager.get_current_session()
        if session is None:
            return {"title": None}
        props = await session.try_get_media_properties_async()
        playback = session.get_playback_info()
        timeline = session.get_timeline_properties()
        controls = playback.controls
        status = int(playback.playback_status) if playback.playback_status is not None else 0
        start, end = seconds(timeline.start_time), seconds(timeline.end_time)
        position = seconds(timeline.position) - start
        if status == 4:  # playing: the reported position is from when it was last updated
            try:
                updated = timeline.last_updated_time
                if updated is not None:
                    now = datetime.datetime.now(updated.tzinfo or datetime.timezone.utc)
                    position += max(0.0, (now - updated).total_seconds())
            except Exception:
                pass
        repeat = playback.auto_repeat_mode
        return {
            "title": props.title or None, "artist": props.artist or "", "album": props.album_title or "",
            "playing": status == 4, "length": max(0.0, end - start), "position": max(0.0, position),
            "can_seek": bool(controls.is_playback_position_enabled),
            "can_prev": bool(controls.is_previous_enabled), "can_next": bool(controls.is_next_enabled),
            "shuffle": None if not controls.is_shuffle_enabled else bool(playback.is_shuffle_active),
            "repeat": None if not controls.is_repeat_enabled else (repeat is not None and int(repeat) != 0),
            "app": session.source_app_user_model_id or "",
        }

    async def read_cover(self, key):
        """The player's own picture for song `key`, or b"" if it isn't there (yet)."""
        session = self.manager.get_current_session()
        if session is None:
            return b""
        props = await session.try_get_media_properties_async()
        if (props.title or None, props.artist or "", props.album_title or "") != key:
            return b""  # already another song: this would be the wrong picture
        if props.thumbnail is None:
            return b""
        from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions
        stream = await props.thumbnail.open_read_async()
        size = int(stream.size)
        picture = bytearray()
        while len(picture) < size:  # it can arrive in several pieces
            buffer = Buffer(size - len(picture))
            await stream.read_async(buffer, size - len(picture), InputStreamOptions.READ_AHEAD)
            try:
                data = bytes(buffer)
            except TypeError:
                reader = DataReader.from_buffer(buffer)
                data = bytearray(buffer.length)
                reader.read_bytes(data)
            if not data:
                break
            picture += data
        return bytes(picture)

    def command(self, name, value=None):
        if self.manager:
            asyncio.run_coroutine_threadsafe(self.run_command(name, value), self.loop)

    async def last_song(self, session):
        """Really to the song before. Most players only go back to the start of the song when
        it has played for a few seconds; when that happens, "previous" is sent once more."""
        def same(a, b):
            return (a.get("title"), a.get("artist")) == (b.get("title"), b.get("artist")) \
                and abs(a.get("length", 0) - b.get("length", 0)) < 0.5
        before = await self.read()
        await session.try_skip_previous_async()
        rewound = 0
        for _ in range(20):  # players take a moment to say what they did
            await asyncio.sleep(0.1)
            now = await self.read()
            if not same(now, before):
                return  # it went to another song
            rewound = rewound + 1 if now["position"] < before["position"] - 0.5 else 0
            if rewound >= 4:  # still this song, a little later too: only its start
                await session.try_skip_previous_async()
                return

    async def run_command(self, name, value):
        try:
            session = self.manager.get_current_session()
            if session is None:
                return
            if name == "toggle":
                await session.try_toggle_play_pause_async()
            elif name == "next":
                await session.try_skip_next_async()
            elif name == "prev":
                await session.try_skip_previous_async()
            elif name == "last":
                await self.last_song(session)
            elif name == "seek":
                start = seconds(session.get_timeline_properties().start_time)
                await session.try_change_playback_position_async(int((start + value) * 10_000_000))
            elif name == "shuffle":
                await session.try_change_shuffle_active_async(bool(value))
            elif name == "repeat":
                from winrt.windows.media import MediaPlaybackAutoRepeatMode
                await session.try_change_auto_repeat_mode_async(
                    MediaPlaybackAutoRepeatMode.LIST if value else MediaPlaybackAutoRepeatMode.NONE)
        except Exception:
            log("command", name, "failed:", traceback.format_exc())


def simplify(text):
    """Lower-case, without "(Remastered 2011)", "- Radio Edit", punctuation, etc."""
    import re
    text = re.sub(r"[\(\[].*?[\)\]]", " ", (text or "").lower())
    text = re.split(r" - |feat\.|ft\.", text)[0]
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def first_artist(text):
    import re
    return simplify(re.split(r",|&| x | and |feat", (text or "").lower())[0])


def roughly_same(a, b):
    return bool(a and b) and (a in b or b in a)


def same_artist(found, wanted):
    """True if any one artist is credited on both."""
    import re

    def names(text):
        parts = re.split(r",|&|;|/|、| x | and | feat\.? | ft\.? ", (text or "").lower())
        return [n for n in map(simplify, parts) if n]

    return any(a == b or (min(len(a), len(b)) >= 4 and (a in b or b in a))
               for a in names(found) for b in names(wanted))


def trim_spotify(image, app):
    """Spotify hands Windows a 300 px picture with its logo in a band underneath and
    bars at the sides. Keep just the album art."""
    if "spotify" in (app or "").lower() and image.width() == image.height() == 300:
        return image.copy(33, 0, 234, 234)
    return image


# How different a found cover may be from the player's own (lower = stricter).
MATCH_LEVELS = [("Very strict", 14), ("Strict (default)", 22), ("Loose", 32), ("Very loose", 45)]
match_limit = 22


def same_picture(data, original):
    """True if the downloaded cover is the same artwork as the player's own small one."""
    found = QImage.fromData(data)
    if found.isNull() or original.isNull():
        return False
    a, b = [i.scaled(16, 16, Qt.IgnoreAspectRatio, Qt.SmoothTransformation) for i in (found, original)]
    total = 0
    for x in range(16):
        for y in range(16):
            p, q = a.pixelColor(x, y), b.pixelColor(x, y)
            total += abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue())
    return total / (16 * 16 * 3) < match_limit  # average difference per colour, out of 255


def find_apple_cover(title, artist, album, original):
    """Big album art from Apple's iTunes search (free, no account). Only the artist,
    album and song title are sent. Returns b"" unless the match is convincing."""
    import json
    import urllib.parse
    import urllib.request

    def fetch(url, timeout):
        request = urllib.request.Request(url, headers={"User-Agent": "NowPlayingFlyout"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()

    want_artist = first_artist(artist)
    searches = []
    if album:
        searches.append(("album", artist + " " + album, "collectionName", album))
    searches.append(("song", artist + " " + title, "trackName", title))
    # Second try without "Remastered", "feat." and extra artists, which can hide a match.
    searches.append(("song", want_artist + " " + simplify(title), "trackName", title))
    try:
        # Japanese releases are often only in Apple's Japanese store.
        stores = ["US", "JP"]
        if any("\u3040" <= c <= "\u9fff" for c in title + album):
            stores.reverse()
        for store, (entity, term, field, wanted) in [(c, x) for c in stores for x in searches]:
            query = urllib.parse.urlencode({"term": term, "entity": entity, "media": "music", "limit": 25, "country": store})
            results = json.loads(fetch("https://itunes.apple.com/search?" + query, 6)).get("results", [])
            for item in results:
                if (same_artist(item.get("artistName"), artist)
                        and roughly_same(simplify(item.get(field)), simplify(wanted)) and item.get("artworkUrl100")):
                    # Apple returns up to the size asked for; fall back if the big one fails.
                    for px in (3000, 1500, 1000):
                        try:
                            data = fetch(item["artworkUrl100"].replace("100x100bb", "%dx%dbb" % (px, px)), 15)
                        except OSError as error:
                            log("cover download failed:", px, error)
                            continue
                        if same_picture(data, original):
                            return data
    except Exception as error:
        log("HD cover lookup failed:", type(error).__name__, error)
    return b""


def find_other_cover(site, title, artist, album, original):
    """Album art from Deezer or the Cover Art Archive (via MusicBrainz), both free."""
    import json
    import urllib.parse
    import urllib.request

    def fetch(url):
        agent = {"User-Agent": "NowPlayingFlyout/1.0 (personal media card)"}
        with urllib.request.urlopen(urllib.request.Request(url, headers=agent), timeout=15) as response:
            return response.read()

    name = album or title
    want_album, want_artist = simplify(name), first_artist(artist)

    def matches(found_name, found_artist):
        return roughly_same(simplify(found_name), want_album) and same_artist(found_artist, artist)

    try:
        if site == "deezer":
            kind = "album" if album else "track"
            query = urllib.parse.urlencode({"q": want_artist + " " + want_album, "limit": 15})
            for item in json.loads(fetch("https://api.deezer.com/search/%s?%s" % (kind, query))).get("data", []):
                url = (item if album else item.get("album", {})).get("cover_xl")
                if url and matches(item.get("title"), item.get("artist", {}).get("name")):
                    data = fetch(url)
                    if same_picture(data, original):
                        return data
        else:
            search = '%s:"%s"' % ("release" if album else "recording", name.replace('"', " "))
            query = urllib.parse.urlencode({"query": search, "fmt": "json", "limit": 10})
            kind = "release" if album else "recording"
            found = json.loads(fetch("https://musicbrainz.org/ws/2/%s/?%s" % (kind, query))).get(kind + "s", [])
            tries = 0
            for item in found:
                credit = ", ".join(c.get("name", "") for c in item.get("artist-credit") or [])
                if not matches(item.get("title") if album else name, credit):
                    continue
                releases = [item] if album else item.get("releases", [])[:2]
                for release in releases:
                    tries += 1
                    try:
                        data = fetch("https://coverartarchive.org/release/%s/front" % release["id"])
                        if same_picture(data, original):
                            return data
                    except OSError:
                        pass  # this release has no picture
                    if tries >= 4:
                        return b""
    except Exception as error:
        log(site, "cover lookup failed:", type(error).__name__, error)
    return b""


def square_art(data):
    """The middle square of a large YouTube thumbnail, where song uploads put the
    cover. Whether it really is the cover is checked against the player's picture."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    image = QImage.fromData(data)
    w, h = image.width(), image.height()
    if w <= h or h < 600:
        return b""
    out = QByteArray()
    buffer = QBuffer(out)
    buffer.open(QIODevice.WriteOnly)
    image.copy((w - h) // 2, 0, h, h).save(buffer, "PNG")
    return bytes(out)


def find_youtube_cover(title, artist, original):
    """Look through YouTube's search results for an upload of this song with its cover."""
    import json
    import re
    import urllib.parse
    import urllib.request

    def fetch(url):
        headers = {"User-Agent": "Mozilla/5.0", "Accept-Language": "en", "Cookie": "SOCS=CAI"}
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as response:
            return response.read()

    try:
        query = urllib.parse.urlencode({"search_query": artist + " " + title})
        page = fetch("https://www.youtube.com/results?" + query).decode("utf-8", "replace")
        found = re.findall(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', page)
        channels = {}
        for block in page.split('"videoRenderer":{')[1:]:
            ids = re.match(r'"videoId":"([\w-]{11})"', block)
            owner = re.search(r'"ownerText":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', block)
            if ids and owner:
                channels[ids[1]] = json.loads('"%s"' % owner[1])
        for video, name in found[:15]:
            name = json.loads('"%s"' % name)
            channel = channels.get(video, "")
            if original.isNull() and not (channel.endswith(" - Topic") and same_name(name, title)):
                continue  # nothing to compare with: trust only YouTube's own album uploads
            channel = channel.replace(" - Topic", "")
            credited = same_artist(channel, artist) or (first_artist(artist) or "\0") in simplify(name)
            if simplify(title) not in simplify(name) or not credited:
                continue
            try:
                art = square_art(fetch("https://i.ytimg.com/vi/%s/maxresdefault.jpg" % video))
            except OSError:
                continue  # this video has no large thumbnail
            if art and (original.isNull() or same_picture(art, original)):
                return art
    except Exception as error:
        log("YouTube cover lookup failed:", type(error).__name__, error)
    return b""


COVER_SOURCES = {}  # which site each found picture came from
SOURCE_NAMES = {"youtube": "YouTube", "apple": "Apple", "deezer": "Deezer", "musicbrainz": "MusicBrainz"}


def find_hd_cover(title, artist, album, original):
    """YouTube first. If it has no match, ask the others and keep the biggest picture."""
    best, best_width = b"", 0
    for source in ("youtube", "apple", "deezer", "musicbrainz"):
        if source == "apple":
            data = find_apple_cover(title, artist, album, original)
        elif source == "youtube":
            data = find_youtube_cover(title, artist, original)
        else:
            data = find_other_cover(source, title, artist, album, original)
        width = QImage.fromData(data).width() if data else 0
        if width > best_width:
            best, best_width = data, width
            COVER_SOURCES[hash(data)] = SOURCE_NAMES[source]
        # YouTube goes first and is used whenever it has a matching cover.
        if best_width >= 1500 or (source == "youtube" and best):
            break
    log("cover for", title, "is", best_width, "px wide" if best else "(none found)")
    return best


def same_name(a, b):
    """Stricter than roughly_same: the whole name has to match."""
    return (simplify(a) or (a or "").strip().lower()) == (simplify(b) or (b or "").strip().lower())


def same_album(a, b):
    """same_name, or one half of a two-language name like "\u84ec\u83b1\u4eba\u5f62 ~ Dolls in Pseudo Paradise"."""
    import re

    def names(text):
        halves = [simplify(part) for part in re.split("[~\uff5e\u301c]", text or "")]
        return {simplify(text)} | {half for half in halves if len(half) >= 8}  # short halves say too little

    return same_name(a, b) or bool((names(a) & names(b)) - {""})


def find_missing_cover(title, artist, album):
    """A cover for a song whose player gives no picture. There is nothing to compare the result
    with, so names must match exactly: the album first, then the song by itself."""
    import json
    import urllib.parse
    import urllib.request

    def fetch(url, **query):
        if query:
            url += "?" + urllib.parse.urlencode(query)
        agent = {"User-Agent": "NowPlayingFlyout/1.0 (personal media card)"}
        with urllib.request.urlopen(urllib.request.Request(url, headers=agent), timeout=15) as response:
            return response.read()

    def apple(entity, field, wanted, same):
        for store in ("US", "JP"):
            found = json.loads(fetch("https://itunes.apple.com/search", term=artist + " " + wanted, entity=entity,
                                     media="music", limit=25, country=store)).get("results", [])
            for item in found:
                if (same(item.get(field), wanted) and same_artist(item.get("artistName"), artist)
                        and item.get("artworkUrl100")):
                    yield item["artworkUrl100"].replace("100x100bb", "1500x1500bb")

    def deezer(kind, wanted, same):
        found = json.loads(fetch("https://api.deezer.com/search/" + kind, q=artist + " " + wanted, limit=15))
        for item in found.get("data", []):
            url = (item if kind == "album" else item.get("album", {})).get("cover_xl")
            if url and same(item.get("title"), wanted) and same_artist(item.get("artist", {}).get("name"), artist):
                yield url

    def musicbrainz():
        query = 'release:"%s"' % album.replace('"', " ")
        found = json.loads(fetch("https://musicbrainz.org/ws/2/release/", query=query, fmt="json", limit=25))
        matching = [r["id"] for r in found.get("releases", []) if same_album(r.get("title"), album) and same_artist(
            ", ".join(c.get("name", "") for c in r.get("artist-credit") or []), artist)]
        for release in matching[:4]:
            yield "https://coverartarchive.org/release/%s/front" % release

    def youtube():
        return find_youtube_cover(title, artist, QImage())

    searches = []
    if album:
        searches += [("apple", lambda: apple("album", "collectionName", album, same_album)),
                     ("deezer", lambda: deezer("album", album, same_album)), ("musicbrainz", musicbrainz)]
    searches += [("youtube", None), ("apple", lambda: apple("song", "trackName", title, same_name)),
                 ("deezer", lambda: deezer("track", title, same_name))]
    for source, search in searches:
        try:
            for url in [None] if search is None else search():
                try:
                    data = youtube() if url is None else fetch(url)
                except OSError:
                    continue  # this one has no picture
                if data and not QImage.fromData(data).isNull():
                    COVER_SOURCES[hash(data)] = SOURCE_NAMES[source]
                    log("the player has no picture for", title, "- found one on", SOURCE_NAMES[source])
                    return data
        except Exception as error:
            log(source, "search for a missing picture failed:", type(error).__name__, error)
    log("the player has no picture for", title, "- and none was found online")
    return b""


class DemoMedia(QObject):
    """Made-up song data, for previewing the look without Windows."""
    state = Signal(dict)
    cover = Signal(bytes)
    cover_busy = Signal(bool)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.info = {"title": "A Fairly Long Song Title That Needs Two Lines", "artist": "Some Artist",
                     "album": "An Album Name", "playing": True, "length": 214.0, "position": 61.0,
                     "can_seek": True, "can_prev": True, "can_next": True, "shuffle": True, "repeat": False}
        QTimer.singleShot(300, self.emit_all)
        self.timer = QTimer(self, interval=500, timeout=self.tick)
        self.timer.start()

    def emit_all(self):
        self.state.emit(dict(self.info))
        image = QImage(300, 300, QImage.Format_RGB32)
        painter = QPainter(image)
        gradient = QLinearGradient(0, 0, 300, 300)
        gradient.setColorAt(0, QColor(250, 120, 60))
        gradient.setColorAt(1, QColor(90, 40, 180))
        painter.fillRect(image.rect(), gradient)
        painter.setPen(QColor(255, 255, 255))
        painter.setFont(QFont("Sans", 40, QFont.Bold))
        painter.drawText(image.rect(), Qt.AlignCenter, "DEMO")
        painter.end()
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        image.save(buffer, "PNG")
        self.cover.emit(bytes(data))

    def reload_cover(self):
        self.emit_all()
        self.cover_busy.emit(False)

    def tick(self):
        if self.info["playing"]:
            self.info["position"] = (self.info["position"] + 0.5) % self.info["length"]
        self.state.emit(dict(self.info))

    def command(self, name, value=None):
        if name == "toggle":
            self.info["playing"] = not self.info["playing"]
        elif name == "seek":
            self.info["position"] = value
        elif name in ("shuffle", "repeat"):
            self.info[name] = bool(value)
        self.state.emit(dict(self.info))


# ---- system volume ---------------------------------------------------------
class Volume:
    """Master volume of the default playback device (via pycaw); None when unavailable."""

    def __init__(self):
        self.endpoint = None
        self.meter = None
        self.device_id = None
        self.demo = [50, False] if DEMO else None
        self.connect()

    def connect(self):
        if self.demo:
            return
        try:
            from ctypes import POINTER, cast
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume, IAudioMeterInformation
            speakers = AudioUtilities.GetSpeakers()
            device = getattr(speakers, "_dev", speakers)
            self.device_id = device.GetId()
            if hasattr(speakers, "EndpointVolume"):
                self.endpoint = speakers.EndpointVolume
            else:
                self.endpoint = cast(device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None),
                                     POINTER(IAudioEndpointVolume))
            try:
                self.meter = cast(device.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None),
                                  POINTER(IAudioMeterInformation))
            except Exception:
                self.meter = None
                log("level meter unavailable:", traceback.format_exc())
        except Exception:
            self.endpoint = self.meter = None
            log("volume unavailable:", traceback.format_exc())

    def follow_default(self):
        """Switch over when Windows' default playback device changes (e.g. headset plugged in)."""
        if self.demo:
            return
        try:
            from pycaw.pycaw import AudioUtilities
            speakers = AudioUtilities.GetSpeakers()
            if getattr(speakers, "_dev", speakers).GetId() != self.device_id:
                self.connect()
        except Exception:
            pass

    def peak(self):
        """How loud the output is right now, 0..1 (None when unavailable)."""
        if self.demo:
            t = _now()
            return abs(math.sin(t * 2.1)) * (0.55 + 0.4 * abs(math.sin(t * 7.3)))
        if self.meter is None:
            return None
        try:
            return float(self.meter.GetPeakValue())
        except Exception:
            return None

    def get(self):
        if self.demo:
            return tuple(self.demo)
        try:
            return round(self.endpoint.GetMasterVolumeLevelScalar() * 100), bool(self.endpoint.GetMute())
        except Exception:
            self.connect()  # default device may have changed
            return None

    def set(self, percent):
        if self.demo:
            self.demo[0] = percent
            return
        try:
            self.endpoint.SetMasterVolumeLevelScalar(max(0, min(100, percent)) / 100, None)
        except Exception:
            self.connect()

    def mute(self, on):
        if self.demo:
            self.demo[1] = on
            return
        try:
            self.endpoint.SetMute(on, None)
        except Exception:
            self.connect()


class AudioWatcher:
    """Reads the volume, the live level and the default device on its own thread.
    Windows' audio calls can stall for seconds while a wireless headset drops out
    or reconnects; doing them here means the card itself never freezes. Has the
    same get / set / peak methods as Volume, answered from the latest readings."""

    def __init__(self):
        self.state = None   # (percent, muted), or None when there's no volume control
        self.level = None
        self.wanted = None  # a volume change for the thread to apply
        self.wanted_mute = None  # the same for mute
        self.ready = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()
        self.ready.wait(3)

    def run(self):
        import time
        if not DEMO:
            try:
                import comtypes
                comtypes.CoInitializeEx(0)  # this thread talks to Windows audio (COM) itself
            except OSError:
                pass  # already set up for this thread (importing comtypes does that)
        volume = Volume()
        tick = 0
        while True:
            try:
                wanted, self.wanted = self.wanted, None
                if wanted is not None:
                    volume.set(wanted)
                mute, self.wanted_mute = self.wanted_mute, None
                if mute is not None:
                    volume.mute(mute)
                if tick % 17 == 0 or wanted is not None or mute is not None:  # volume about every 0.7 s
                    self.state = volume.get()
                self.level = volume.peak()
                if tick % 75 == 74:  # every 3 s: follow a new default device
                    volume.follow_default()
            except Exception:
                log("audio thread:", traceback.format_exc())
                time.sleep(1)
            if tick == 0:
                self.ready.set()
            tick += 1
            time.sleep(0.04)

    def get(self):
        return self.state

    def peak(self):
        return self.level

    def set(self, percent):
        percent = max(0, min(100, int(percent)))
        self.wanted = percent
        if self.state:
            self.state = (percent, self.state[1])

    def mute(self, on):
        self.wanted_mute = on
        if self.state:
            self.state = (self.state[0], on)

    def follow_default(self):
        pass  # the thread does this


# ---- click protection --------------------------------------------------------
def shelf(kind, freq, gain, q, rate):
    """The numbers for one of Equalizer APO's filters: LSC (low shelf) or HP (cuts the lows)."""
    w = 2 * math.pi * freq / rate
    c, al = math.cos(w), math.sin(w) / (2 * q)
    if kind == "HP":
        b, a = [(1 + c) / 2, -(1 + c), (1 + c) / 2], [1 + al, -2 * c, 1 - al]
    else:
        g = 10 ** (gain / 40)
        s = 2 * math.sqrt(g) * al
        b = [g * ((g + 1) - (g - 1) * c + s), 2 * g * ((g - 1) - (g + 1) * c), g * ((g + 1) - (g - 1) * c - s)]
        a = [(g + 1) + (g - 1) * c + s, -2 * ((g - 1) + (g + 1) * c), (g + 1) + (g - 1) * c - s]
    return [v / a[0] for v in b] + [a[1] / a[0], a[2] / a[0]]


class BoostGuess:
    """Works out how high a bit of music will peak once the card's boosts are added.
    Bass is followed properly, treble and surround roughly: compared with Equalizer
    APO's own result it lands within about 1.5 dB, and rather too high than too low."""
    STEP = 24  # samples at a time (at 48000 a second)

    def __init__(self, bass, treble, loudness, surround):
        low = [("LSC", f, g, 0.71) for f, g in ((105, bass), (60, loudness), (80, 1.5 if surround else 0)) if g]
        if bass > 0 or loudness > 0:
            low.append(("HP", 25, 0, 0.5))
        self.filters = [shelf(*f, 48000 / self.STEP) for f in low]
        high = max(0, treble) + max(0, loudness / 2) + (1.5 if surround else 0)
        self.high = 0.13 * (10 ** (high / 20) - 1)
        self.side = 0.15 if surround else 0.0

    def peak(self, sound, skip=0):
        """sound: floats, left and right in turn. Leaves out the first `skip` steps
        (the filters need a moment to settle). 1.0 is full loudness."""
        step, best = self.STEP, 0.0
        left, right = sound[0::2], sound[1::2]
        mid = array.array("f", map(operator.add, left, right))
        side = array.array("f", map(operator.sub, left, right))
        edges = array.array("f", map(operator.sub, mid[1:], mid))
        edges.append(0.0)
        total = list(itertools.accumulate(mid, initial=0.0))[::step]
        filters = [(f, [0.0, 0.0]) for f in self.filters]
        for i in range(len(mid) // step):
            low = boosted = (total[i + 1] - total[i]) / (2 * step)
            for (b0, b1, b2, a1, a2), z in filters:
                out = b0 * boosted + z[0]
                z[0] = b1 * boosted - a1 * out + z[1]
                z[1] = b2 * boosted - a2 * out
                boosted = out
            if i < skip:
                continue
            at = i * step
            part = sound[2 * at:2 * (at + step)]
            value = max(max(part) + boosted - low, low - boosted - min(part))
            if value > best * 0.6:  # (only worth a closer look near the top)
                e, s = edges[at:at + step], side[at:at + step]
                value += self.high * (max(e) - min(e)) + self.side * (max(s) - min(s))
                best = max(best, value)
        return best


def open_listener():
    """What all other programs play, before Equalizer APO: Windows' "process loopback"
    (Windows 10 from 2020 on). Only its loudness is looked at; nothing is kept or sent."""
    import ctypes
    from ctypes import POINTER, c_uint32, c_uint64, c_void_p, cast
    from comtypes import COMMETHOD, COMObject, GUID, HRESULT, IUnknown
    from pycaw.api.audioclient import IAudioClient, WAVEFORMATEX

    class Capture(IUnknown):
        _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
        _methods_ = [COMMETHOD([], HRESULT, "GetBuffer", (["out"], POINTER(c_void_p)), (["out"], POINTER(c_uint32)),
                               (["out"], POINTER(c_uint32)), (["out"], POINTER(c_uint64)),
                               (["out"], POINTER(c_uint64))),
                     COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_uint32)),
                     COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(c_uint32)))]

    class Operation(IUnknown):
        _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
        _methods_ = [COMMETHOD([], HRESULT, "GetActivateResult", (["out"], POINTER(ctypes.c_long)),
                               (["out"], POINTER(POINTER(IUnknown))))]

    class Handler(IUnknown):
        _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
        _methods_ = [COMMETHOD([], HRESULT, "ActivateCompleted", (["in"], POINTER(Operation)))]

    class Agile(IUnknown):
        _iid_ = GUID("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
        _methods_ = []

    class Done(COMObject):
        _com_interfaces_ = [Handler, Agile]

        def __init__(self):
            super().__init__()
            self.event = threading.Event()

        def ActivateCompleted(self, _operation):
            self.event.set()
            return 0

    class Params(ctypes.Structure):
        _fields_ = [("type", c_uint32), ("process", c_uint32), ("mode", c_uint32)]

    class Blob(ctypes.Structure):
        _fields_ = [("kind", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                    ("r3", ctypes.c_ushort), ("size", ctypes.c_ulong), ("data", c_void_p)]

    class Format(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", ctypes.c_ulong),
                    ("per_second", ctypes.c_ulong), ("frame", ctypes.c_ushort), ("bits", ctypes.c_ushort),
                    ("extra", ctypes.c_ushort)]

    params = Params(1, os.getpid(), 1)  # everything except this program (its keep-awake tone)
    blob = Blob(65, 0, 0, 0, ctypes.sizeof(params), cast(ctypes.pointer(params), c_void_p))
    done = Done()
    handler, operation = done.QueryInterface(Handler), POINTER(Operation)()
    activate = ctypes.WinDLL("Mmdevapi").ActivateAudioInterfaceAsync
    activate.restype = ctypes.c_long
    activate.argtypes = [ctypes.c_wchar_p, c_void_p, c_void_p, c_void_p, c_void_p]
    result = activate("VAD\\Process_Loopback", ctypes.byref(IAudioClient._iid_), ctypes.byref(blob),
                      cast(handler, c_void_p), ctypes.byref(operation))
    if result < 0 or not done.event.wait(5):
        raise OSError("Windows can't let this program listen (0x%08x)" % (result & 0xffffffff))
    result, unknown = operation.GetActivateResult()
    if result < 0:
        raise OSError("Windows can't let this program listen (0x%08x)" % (result & 0xffffffff))
    client = unknown.QueryInterface(IAudioClient)
    form = Format(3, 2, 48000, 384000, 8, 32, 0)
    client.Initialize(0, 0x00020000, 10000000, 0, cast(ctypes.pointer(form), POINTER(WAVEFORMATEX)), None)
    capture = cast(client.GetService(Capture._iid_), POINTER(Capture))
    client.Start()

    def read():
        """What was heard since the last call, and whether it follows on without a gap.
        Windows keeps only 30 ms here, so a piece has to be read in small, quick bites."""
        heard, whole = bytearray(), True
        while capture.GetNextPacketSize():
            data, frames, flags, _position, _clock = capture.GetBuffer()
            whole = whole and not flags & 1
            heard += bytes(frames * 8) if flags & 2 else ctypes.string_at(data, frames * 8)
            capture.ReleaseBuffer(frames)
        return bytes(heard), whole
    read.close = client.Stop
    return read


class Fader:
    """Turns the playing programs down and up again for the click protection, in steps far
    too small to hear, with the left/right volumes Windows keeps for each program (their
    own volume sliders stay put). Nothing is loaded again, so nothing ticks. Windows
    remembers these volumes, so what was turned down is written in the settings and
    always put back: when it isn't needed, at closing, or at the next start."""
    DOWN, UP, STEP = 3.0, 1.0, 0.02  # dB a second at most, seconds

    def __init__(self, settings):
        self.settings = settings
        self.want = self.now = 0.0  # dB down
        self.problem = ""
        self.stopping = False
        self.thread = None
        try:  # program -> its left/right volumes before
            self.touched = dict(json.loads(settings.value("turned_down", "") or "{}"))
        except ValueError:
            self.touched = {}
        self.saved = json.dumps(self.touched)

    def save(self):
        """(Called by the card: settings belong to its thread.)"""
        text = json.dumps(self.touched.copy())
        if text != self.saved:
            self.settings.setValue("turned_down", text)
            self.settings.sync()
            self.saved = text

    def set(self, down):
        self.want = float(down)
        if self.thread is None and not self.problem and (self.want or self.now or self.touched) \
                and not DEMO and sys.platform == "win32":
            self.stopping = False
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

    def close(self):
        """Puts every volume back before the app closes."""
        self.stopping, self.want = True, 0.0
        if self.thread:
            self.thread.join(4)
        self.save()

    @staticmethod
    def programs():
        """What can be turned down: (name for Windows, is it playing, its left/right volume control)."""
        import ctypes
        from ctypes import POINTER, c_float, c_uint32, c_void_p
        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown
        from pycaw.pycaw import AudioUtilities

        class ChannelVolume(IUnknown):
            _iid_ = GUID("{1C158861-B533-4B30-B1CF-E853E51C59B8}")
            _methods_ = [COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint32))),
                         COMMETHOD([], HRESULT, "SetChannelVolume", (["in"], c_uint32), (["in"], ctypes.c_float),
                                   (["in"], c_void_p)),
                         COMMETHOD([], HRESULT, "GetChannelVolume", (["in"], c_uint32), (["out"], POINTER(c_float)))]
        return [(s.Identifier, s.State == 1, s._ctl.QueryInterface(ChannelVolume))
                for s in AudioUtilities.GetAllSessions() if s.ProcessId not in (0, os.getpid())]

    def find(self):
        """The controls to move, each with its volumes from before."""
        found = []
        for name, playing, control in self.programs():
            try:
                if name not in self.touched:
                    if not playing or not (self.want or self.now):
                        continue
                    self.touched[name] = [control.GetChannelVolume(i) for i in range(control.GetChannelCount())]
                found.append((name, control, self.touched[name]))
            except Exception:
                pass  # this program just closed
        return found

    def put(self, found):
        gain = 10 ** (-self.now / 20)
        for _name, control, before in found:
            try:
                for channel, volume in enumerate(before):
                    control.SetChannelVolume(channel, volume * gain, None)
            except Exception:
                pass  # closed meanwhile; found again (or put back) when it returns

    def run(self):
        try:
            try:
                import comtypes
                comtypes.CoInitializeEx(0)
            except OSError:
                pass  # already set up for this thread
            found, looked = [], -99.0
            while True:
                quiet = not self.want and not self.now
                if _now() - looked > (5 if quiet else 1):  # programs come and go
                    found, looked = self.find(), _now()
                    self.put(found)
                if self.now != self.want:
                    speed = 60 if self.stopping else self.DOWN if self.want > self.now else self.UP
                    if not self.stopping:
                        speed = min(speed, 0.3 + abs(self.want - self.now))  # ends softly
                    step = speed * self.STEP
                    self.now += max(-step, min(step, self.want - self.now))
                    self.put(found)
                    time.sleep(self.STEP)
                    continue
                if quiet:  # all back to normal; a program that is closed now is put right when it returns
                    for name, _control, _before in found:
                        self.touched.pop(name, None)
                    found = []
                    if self.stopping or not self.touched:
                        return
                time.sleep(0.1)
        except Exception as error:
            self.problem = "Windows doesn't allow it on this PC"
            log("turning down stopped:", type(error).__name__, error, traceback.format_exc())
        finally:
            self.thread = None


class ClickGuard:
    """Follows the playing song and decides how far it has to be turned down so the
    boosts don't push it over the top: at once when it gets louder, up again bit by
    bit when it gets quieter. The Fader does the turning."""

    def __init__(self, effects, on=True):
        self.effects, self.on = effects, on
        self.fader = Fader(effects.settings)
        self.problem = ""
        self.song = None
        self.used = None     # the sound settings the readings are for
        self.readings = []   # the last seconds of the song: (when, how high it peaks in dB)
        self.fresh = []      # from the listening thread: (settings, song, peak)
        self.failed = 0      # times in a row that listening went wrong
        self.thread = None

    # ---- listening (its own thread) ------------------------------------------
    def setup(self):
        e = self.effects
        return (e.bass, e.treble, e.loudness, e.surround)

    def useful(self):
        bass, treble, loudness, surround = self.setup()
        return self.on and (bass > 0 or treble > 0 or loudness > 0 or surround) and self.effects.available()

    def start(self):
        if self.thread is None and not DEMO and sys.platform == "win32" and self.useful():
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()

    def run(self):
        read = None
        try:
            try:
                import comtypes
                comtypes.CoInitializeEx(0)
            except OSError:
                pass  # already set up for this thread
            read = open_listener()
            log("click protection is listening")
            self.failed = 0
            setup, guess, piece = None, None, 96000  # a piece: a quarter second
            while self.useful():
                if self.setup() != setup:
                    setup = self.setup()
                    guess = BoostGuess(*setup)
                song, sound, whole = self.song, b"", True
                read()  # (old sound)
                down = self.fader.now
                began = time.monotonic()
                while whole and len(sound) < piece and time.monotonic() - began < 0.4:
                    time.sleep(0.008)
                    more, whole = read()
                    sound += more
                if whole and len(sound) >= piece:
                    bit = array.array("f", sound[:piece])
                    if max(bit) > 0.01:
                        down = (down + self.fader.now) / 2  # what is heard here is already turned down
                        self.fresh.append((setup, song, guess.peak(bit, 100) * 10 ** (down / 20)))
                time.sleep(0.5)  # a piece now and then is enough, and saves work
        except Exception as error:
            self.failed += 1
            time.sleep(1)
            if self.failed >= 4:  # (before that, the card just starts it again)
                self.problem = "Windows doesn't let it listen on this PC"
                self.on = False
            log("click protection stopped:", type(error).__name__, error, traceback.format_exc())
        finally:
            if read:
                try:
                    read.close()
                except Exception:
                    pass
            self.thread = None

    # ---- deciding (called twice a second by the card) --------------------------
    def now_playing(self, song):
        if song != self.song:
            self.song = song
            self.begin()

    def begin(self):
        self.readings = []

    def highest(self):
        """How high the last seconds peak with the boosts, in dB. The very highest reading
        is left out: one odd peak isn't the song."""
        highs = sorted((high for _when, high in self.readings), reverse=True)
        return highs[1] if len(highs) > 1 else None

    def decide(self, now):
        """The turning-down that should be used from now on, in half dB."""
        current = self.effects.ease
        fresh, self.fresh = self.fresh, []
        if not self.useful():
            return 0
        if self.setup() != self.used:
            self.used = self.setup()
            self.begin()
        new = [(now, 20 * math.log10(peak)) for setup, song, peak in fresh
               if setup == self.used and song == self.song and peak > 0]
        self.readings = [r for r in self.readings if now - r[0] <= GUARD_WINDOW] + new
        highest = self.highest()
        if highest is None or now - self.readings[-1][0] > 2:
            return current  # nothing new to go by (paused, or a new song that has just begun)
        over = max(0, min(GUARD_MOST_DB, highest - self.effects.room()))
        if self.effects.limiter_ready():
            over = min(GUARD_GENTLE_DB, over * GUARD_GENTLE) + max(0, over - GUARD_FAR_DB) / 2
        if over > current:
            return math.ceil(over * 2) / 2
        if current and over <= max(0, current - 1) and now - self.readings[0][0] > GUARD_WINDOW / 2:
            return current - 0.5
        return current


# ---- keep-awake tone -------------------------------------------------------
class KeepAwake(QObject):
    """Loops a very quiet 15 Hz tone (too low to hear) on the default output, so
    headsets that power off after a stretch of silence stay on. Uses Windows'
    own sound player, so no extra download is needed."""

    def __init__(self):
        super().__init__()
        self.running = False
        # Started again every 10 s, to follow a newly plugged-in or reconnected device.
        self.timer = QTimer(self, interval=10000, timeout=self.play)

    def set_on(self, on):
        if on and not self.running:
            self.running = True
            self.play()
            self.timer.start()
        elif not on and self.running:
            self.running = False
            self.timer.stop()
            if not DEMO:
                import winsound
                winsound.PlaySound(None, 0)

    def play(self):
        if DEMO:
            return
        try:
            import winsound
            path = os.path.join(LOG_DIR, "keepawake.wav")
            if not os.path.exists(path):
                import wave
                os.makedirs(LOG_DIR, exist_ok=True)
                rate = 48000
                samples = [int(TONE_LEVEL * 32767 * math.sin(2 * math.pi * TONE_HZ * i / rate)) for i in range(rate)]
                with wave.open(path, "wb") as out:
                    out.setnchannels(2)
                    out.setsampwidth(2)
                    out.setframerate(rate)
                    out.writeframes(b"".join(struct.pack("<hh", v, v) for v in samples))
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC
                               | winsound.SND_LOOP | winsound.SND_NODEFAULT)
        except Exception:
            log("keep-awake tone failed:", traceback.format_exc())


# ---- bass, treble and surround (through Equalizer APO) --------------------
# Sound modes. Each is a recipe for the headphone virtualizer:
#   front  - how much of the sides reaches the far ear (virtual speakers in front)
#   shadow - how much treble the head takes away on its way to the far ear (dB)
#   rear   - how loud the recording's ambience plays from the virtual rear speakers
#   room   - how strong the room's reflections are, size - how big the room is
#   dialog - lift for voices in the middle (the 700 Hz - 5 kHz speech range)
SOUND_MODES = {
    "music": dict(front=0.7, shadow=-9, rear=0.45, room=1.0, size=1.0, dialog=0.0),
    "movie": dict(front=0.7, shadow=-9, rear=0.6, room=1.2, size=1.6, dialog=0.25),
    "game": dict(front=0.9, shadow=-12, rear=0.3, room=0.6, size=0.8, dialog=0.0),
    "voice": dict(front=0.5, shadow=-9, rear=0.15, room=0.35, size=0.8, dialog=0.35),
}
MODE_LABELS = [("off", "Off"), ("music", "Music"), ("movie", "Movie"), ("game", "Game"), ("voice", "Voice")]
MODE_TIPS = {"off": "No headphone surround: the sound plays as recorded",
             "music": "Music from virtual speakers in front of you, the recording's space around you",
             "movie": "A bigger room and clearer dialogue, for films and shows",
             "game": "Sharper left/right placement and a small room, for hearing where things are",
             "voice": "Voices up front and clear, little room: podcasts, calls, videos"}
# Tone styles, used while a sound mode is on (our own takes on "balanced",
# "warm" and "detailed" headphone tunings).
TONE_STYLES = {
    "natural": ["Filter: ON LSC Fc 80 Hz Gain 1.5 dB Q 0.71", "Filter: ON PK Fc 350 Hz Gain -1 dB Q 1",
                "Filter: ON HSC Fc 9000 Hz Gain 1.5 dB Q 0.71"],
    "warm": ["Filter: ON LSC Fc 120 Hz Gain 3 dB Q 0.71", "Filter: ON PK Fc 350 Hz Gain -0.5 dB Q 1",
             "Filter: ON HSC Fc 6000 Hz Gain -1.5 dB Q 0.71"],
    "bright": ["Filter: ON LSC Fc 80 Hz Gain 0.5 dB Q 0.71", "Filter: ON PK Fc 3000 Hz Gain 1.5 dB Q 1",
               "Filter: ON HSC Fc 8000 Hz Gain 3 dB Q 0.71"],
}
STYLE_LABELS = [("natural", "Natural"), ("warm", "Warm"), ("bright", "Bright")]
STYLE_TIPS = {"natural": "Even and true, with a touch of low bass and air",
              "warm": "Fuller low end and a softer top: relaxed, smooth",
              "bright": "More detail and sparkle up top"}

# Where each wall reflection of the virtual room arrives: (name, ms, strength, from which side)
ROOM = [("W0", 7.1, 0.18, "L"), ("W1", 9.3, 0.14, "R"), ("W2", 13.7, 0.12, "L"),
        ("W3", 17.9, 0.10, "R"), ("W4", 23.5, 0.08, "L"), ("W5", 31.0, 0.06, "R"),   # left ear
        ("Y0", 7.9, 0.18, "R"), ("Y1", 10.1, 0.14, "L"), ("Y2", 14.9, 0.12, "R"),
        ("Y3", 19.3, 0.10, "L"), ("Y4", 25.1, 0.08, "R"), ("Y5", 33.7, 0.06, "L")]   # right ear


def surround_lines(mode, style):
    """Equalizer APO lines for a headphone virtualizer in the style of the big-name
    ones, built so it stays clean:
      - the CENTRE (what's the same in both ears: vocals, bass, kick) passes
        through untouched, so it can't get muddy or drowned out;
      - only the SIDES part, S = (L-R)/2, is placed in space: virtual front
        speakers (the far ear hears it a quarter millisecond later, treble
        shadowed by the head) and virtual rear speakers playing the recording's
        ambience (later, softer on top, with a "behind you" cue);
      - a room: early reflections off virtual walls, a different pattern in each
        ear, so it feels big and wide rather than echoey;
      - an optional dialogue lift and a tone style.
    Measured with steady noise: centred sound stays within about 1 dB in every
    octave (apart from the intended dialogue lift and tone style).
    Equalizer APO wants "+-" for a negative factor; "-" alone misreads."""
    p = SOUND_MODES[mode]
    room = [(n, d * p["size"], g * p["room"], src) for n, d, g, src in ROOM]
    copies = ["VS=0.5*L+-0.5*R", "VE=0.5*L+-0.5*R", "VF=0.5*L+-0.5*R", "VG=0.5*R+-0.5*L", "VH=0.5*R+-0.5*L"]
    copies += ["%s=%s" % (n, src) for n, _, _, src in room]
    if p["dialog"]:
        copies.append("VD=0.5*L+0.5*R")
    lines = ["Copy: " + " ".join(copies),
             "Channel: VS", "Delay: 0.26 ms", "Filter: ON HSC Fc 1500 Hz Gain %g dB Q 0.71" % p["shadow"],
             "Channel: VE VF VG VH",
             "Filter: ON HP Fc 150 Hz", "Filter: ON LP Fc 9000 Hz",
             "Filter: ON PK Fc 1000 Hz Gain 1 dB Q 1", "Filter: ON PK Fc 9000 Hz Gain -6 dB Q 1.5",
             "Channel: VE", "Delay: 12 ms",
             "Channel: VF", "Delay: 12.6 ms", "Filter: ON HSC Fc 1200 Hz Gain -12 dB Q 0.71",
             "Channel: VG", "Delay: 15 ms",
             "Channel: VH", "Delay: 15.6 ms", "Filter: ON HSC Fc 1200 Hz Gain -12 dB Q 0.71",
             "Channel: " + " ".join(n for n, _, _, _ in room),
             "Filter: ON HP Fc 200 Hz", "Filter: ON LP Fc 6000 Hz"]
    for n, delay, _, _ in room:
        lines += ["Channel: " + n, "Delay: %.2f ms" % delay]
    if p["dialog"]:
        lines += ["Channel: VD", "Filter: ON HP Fc 700 Hz", "Filter: ON LP Fc 5000 Hz"]
    lines.append("Channel: all")
    rear = p["rear"]
    left = "L+%g*VS+%g*VE+%g*VH" % (-p["front"], rear, round(rear * 0.6, 3))
    right = "R+%g*VS+%g*VG+%g*VF" % (p["front"], rear, round(rear * 0.6, 3))
    left += "".join("+%g*%s" % (round(g, 3), n) for n, _, g, _ in room if n[0] == "W")
    right += "".join("+%g*%s" % (round(g, 3), n) for n, _, g, _ in room if n[0] == "Y")
    if p["dialog"]:
        left += "+%g*VD" % p["dialog"]
        right += "+%g*VD" % p["dialog"]
    lines.append("Copy: L=%s R=%s" % (left, right))
    return lines + TONE_STYLES.get(style, [])


class Effects:
    """Windows has no built-in equaliser, so these are applied by the free
    Equalizer APO: the card writes its own small file into Equalizer APO's
    config folder and includes it from config.txt (Equalizer APO picks up
    changes straight away)."""

    def __init__(self, settings):
        self.settings = settings
        self.bass = int(settings.value("bass", 0))
        self.treble = int(settings.value("treble", 0))
        self.loudness = int(settings.value("loudness", 0))
        self.ceiling = float(settings.value("ceiling", LIMITER_CEILING_DB))
        # Sound mode; older versions only had an on/off Surround switch (= Music).
        mode = settings.value("sound_mode", None)
        if mode not in dict(MODE_LABELS):
            mode = "music" if flag(settings, "surround") else "off"
        self.mode = mode
        style = settings.value("tone_style", "natural")
        self.style = style if style in TONE_STYLES else "natural"
        self.leveler = flag(settings, "leveler")
        self.ease = 0  # dB the click protection takes off right now (not by Equalizer APO: see Fader)
        self.limiter_checked = (0.0, False)
        self.error = ""

    @property
    def surround(self):
        return self.mode != "off"

    @staticmethod
    def config_dir():
        if DEMO:
            return None
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\EqualizerAPO", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                for name in ("ConfigPath", "InstallPath"):
                    try:
                        path = winreg.QueryValueEx(key, name)[0]
                    except OSError:
                        continue
                    if name == "InstallPath":
                        path = os.path.join(path, "config")
                    if os.path.isdir(path):
                        return path
        except OSError:
            pass
        return None

    def available(self):
        return DEMO or self.config_dir() is not None

    def headroom(self):
        """Without the limiter: turn everything down by part of the biggest boost, so loud
        songs have some room before they distort."""
        if self.limiter_ready():
            return 0
        boost = max(0, max(0, self.bass) + self.loudness, max(0, self.treble) + self.loudness / 2)
        return round(boost * HEADROOM_SHARE) + (1 if self.surround else 0)

    def room(self):
        """How high the boosted sound may peak before the click protection steps in (dB)."""
        if self.limiter_ready():
            return min(self.ceiling, GUARD_CEILING_DB) + GUARD_ALLOWED_DB
        return self.headroom() - 0.5

    def text(self):
        lines = ["# Written by Music Flyout for Windows. Change these from its card; edits here get overwritten."]
        loud_high = self.loudness / 2
        # The limiter is always on when it's installed: it does nothing until a peak
        # would go above the ceiling you set on the level bar, then holds just that
        # peak down (and any filter can nudge peaks over the top, even cuts).
        limiter = self.limiter_ready()
        if self.headroom():
            lines.append("Preamp: -%d dB" % self.headroom())
        if self.bass:
            lines.append("Filter: ON LSC Fc 105 Hz Gain %d dB Q 0.71" % self.bass)
        if self.treble:
            lines.append("Filter: ON HSC Fc 7000 Hz Gain %d dB Q 0.71" % self.treble)
        if self.loudness:
            # Like the loudness knob on a stereo: lifts the deepest bass and the top
            # treble, which our ears lose first when music is quiet. Below zero it
            # does the opposite and softens them.
            lines.append("Filter: ON LSC Fc 60 Hz Gain %d dB Q 0.71" % self.loudness)
            lines.append("Filter: ON HSC Fc 10000 Hz Gain %g dB Q 0.71" % loud_high)
        if self.bass > 0 or self.loudness > 0:
            # Bass boosts also push the deep rumble below ~25 Hz, which headphones
            # can barely play but which still makes their speakers move a lot (and
            # crackle on heavy kicks at high volume). Trim just that; kicks and 808s
            # (45 Hz and up) keep their punch.
            lines.append("Filter: ON HP Fc 25 Hz")
        if self.mode in SOUND_MODES:
            lines += surround_lines(self.mode, self.style)
        if limiter:
            # Last in line: keeps the full loudness but holds back just the peaks that
            # would go over the top and crackle. LoudMax's dials run -30..0 dB as 0..1.
            ceiling = max(CEILING_LOWEST_DB, min(0.0, self.ceiling))
            # Volume leveler (like Dolby's): the limiter's threshold goes down, which
            # lifts everything by that much while the loud parts stay held at the
            # ceiling, so quiet passages come up closer to the loud ones.
            threshold = LEVELER_DB if self.leveler else 0.0
            lines.append('VSTPlugin: Library %s Thresh %.6f Output %.6f "Fader Link" 0 "ISP Detection" 1 '
                         '"Large GUI" 0' % (LIMITER_DLL, 1 + threshold / 30, 1 + ceiling / 30))
        return "\n".join(lines) + "\n"

    def limiter_ready(self):
        """Is LoudMax in Equalizer APO's plugin folder? (Re-checked at most every 5 s.)"""
        checked_at, ready = self.limiter_checked
        now = _now()
        if now - checked_at > 5:
            folder = self.config_dir()
            ready = bool(folder) and os.path.exists(os.path.join(os.path.dirname(folder), "VSTPlugins", LIMITER_DLL))
            self.limiter_checked = (now, ready)
        return ready

    @staticmethod
    def write(path, data):
        """Saves only real changes, because Equalizer APO loads the file again each time (which
        can tick). Never leaves the file empty for a moment: that would drop all effects."""
        try:
            with open(path, "r+b") as f:
                old = f.read()
                if old == data:
                    return
                f.seek(0)
                f.write(data + b"\n" * (len(old) - len(data)))
                f.truncate(len(data))
        except FileNotFoundError:
            with open(path, "wb") as f:
                f.write(data)

    def apply(self):
        self.settings.setValue("bass", self.bass)
        self.settings.setValue("treble", self.treble)
        self.settings.setValue("loudness", self.loudness)
        self.settings.setValue("ceiling", self.ceiling)
        self.settings.setValue("sound_mode", self.mode)
        self.settings.setValue("tone_style", self.style)
        self.settings.setValue("surround", self.surround)  # kept for older versions
        self.settings.setValue("leveler", self.leveler)
        folder = self.config_dir()
        if not folder:
            return False
        try:
            self.write(os.path.join(folder, EQ_FILE), self.text().replace("\n", os.linesep).encode("utf-8"))
            main = os.path.join(folder, "config.txt")
            existing = ""
            if os.path.exists(main):
                with open(main, encoding="utf-8", errors="replace") as f:
                    existing = f.read()
            if EQ_FILE.lower() not in existing.lower():
                with open(main, "a", encoding="utf-8") as f:
                    f.write(("\n" if existing and not existing.endswith("\n") else "") + "Include: " + EQ_FILE + "\n")
            self.error = ""
            return True
        except OSError as error:
            log("could not write Equalizer APO settings:", traceback.format_exc())
            self.error = "Could not save to Equalizer APO's folder (%s)." % error.strerror
            return False


# ---- headset play/pause button ---------------------------------------------
class HeadsetButton(QObject):
    """Counts presses of the play/pause button (headset or keyboard media key) and
    reports how many came in a row: Windows gets no say, so the presses don't also
    reach the music app."""
    pressed = Signal()
    clicks = Signal(int)
    other_key = Signal()  # volume up/down/mute, next, previous: passed on, just noticed

    def __init__(self, enabled=True):
        super().__init__()
        self.enabled = enabled
        self.only_one = False  # nothing is set for 2 or more presses, so there is nothing to wait for
        self.count = 0
        self.down = False
        self.timer = QTimer(self, singleShot=True, interval=CLICK_GAP_MS, timeout=self.finish)
        self.pressed.connect(self.on_press)
        if sys.platform == "win32" and not DEMO:
            threading.Thread(target=self.run, daemon=True).start()

    def set_up(self, settings):
        """Goes by what is picked in the headset button window."""
        self.enabled = flag(settings, "headset_clicks", True)
        self.timer.setInterval(number(settings, "headset_wait_ms", HEADSET_WAITS, CLICK_GAP_MS))
        self.only_one = all(press_action(settings, count) == "nothing" for count in range(2, 6))

    def on_press(self):
        self.count += 1
        if self.only_one:
            self.finish()
        else:
            self.timer.start()

    def finish(self):
        count, self.count = self.count, 0
        if count:
            log("headset button: %d press%s" % (count, "" if count == 1 else "es"))
            self.clicks.emit(min(count, 5))

    def run(self):
        """A low-level keyboard hook, in its own thread with its own message loop."""
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        lresult = ctypes.c_ssize_t
        hookproc = ctypes.WINFUNCTYPE(lresult, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

        class KeyInfo(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        user32.SetWindowsHookExW.argtypes = (ctypes.c_int, hookproc, wintypes.HINSTANCE, wintypes.DWORD)
        user32.SetWindowsHookExW.restype = ctypes.c_void_p
        user32.CallNextHookEx.argtypes = (ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.restype = lresult
        user32.GetMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        vk_play_pause, keydown, syskeydown = 0xB3, 0x0100, 0x0104
        other_keys = (0xAD, 0xAE, 0xAF, 0xB0, 0xB1)  # mute, volume down/up, next, previous

        def on_key(code, wparam, lparam):
            try:
                if code == 0 and self.enabled:
                    key = ctypes.cast(lparam, ctypes.POINTER(KeyInfo)).contents
                    if key.vkCode == vk_play_pause:
                        if wparam in (keydown, syskeydown):
                            if not self.down:  # ignore auto-repeat while held
                                self.down = True
                                self.pressed.emit()
                        else:
                            self.down = False
                        return 1  # handled here
                if code == 0 and wparam in (keydown, syskeydown):
                    key = ctypes.cast(lparam, ctypes.POINTER(KeyInfo)).contents
                    if key.vkCode in other_keys:
                        self.other_key.emit()
            except Exception:
                pass
            return user32.CallNextHookEx(None, code, wparam, lparam)

        self.hook_proc = hookproc(on_key)  # keep a reference, or Python frees it
        module = kernel32.GetModuleHandleW(None)
        user32.UnhookWindowsHookEx.argtypes = (ctypes.c_void_p,)
        user32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
        user32.SetTimer.restype = ctypes.c_size_t
        hook = user32.SetWindowsHookExW(13, self.hook_proc, module, 0)  # WH_KEYBOARD_LL
        if not hook:
            log("headset button hook failed, error", ctypes.get_last_error())
            return
        # Windows silently throws a keyboard hook away if the app is ever too busy to
        # answer it in time (e.g. while redrawing the card for a new song), and the
        # button then just stops working. So the hook is re-attached every 3 s: the
        # new one goes in first, then the old one comes out, so there's no gap.
        user32.SetTimer(None, 0, 3000, None)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0113:  # WM_TIMER
                fresh = user32.SetWindowsHookExW(13, self.hook_proc, module, 0)
                if fresh:
                    user32.UnhookWindowsHookEx(hook)
                    hook = fresh
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


class PickBox(QComboBox):
    """A drop-down list with its arrow drawn on (styled lists lose theirs). Scrolling past doesn't change it."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(QColor(165, 165, 175) if self.isEnabled() else QColor(90, 90, 98))
        painter.drawText(self.rect().adjusted(0, 0, -12, 0), Qt.AlignRight | Qt.AlignVCenter, "\u25be")

    def wheelEvent(self, event):
        event.ignore()


class HeadsetWindow(QWidget):
    """Where you pick what the headset button does. Every change is saved straight away."""

    def __init__(self, settings, headset):
        super().__init__(None, Qt.Window | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint)
        self.settings, self.headset = settings, headset
        self.setWindowTitle("Headset button")
        self.setObjectName("headset")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("""
            QWidget#headset { background: rgb(24,24,28); }
            QLabel, QCheckBox { color: white; font-family: 'Segoe UI'; font-size: 10pt; }
            QLabel#head { font-size: 15pt; font-weight: 600; }
            QLabel#dim { color: rgb(165,165,175); font-size: 9pt; }
            QLabel#heard { color: white; background: rgb(42,42,49); border-radius: 6px; padding: 9px; }
            QLabel:disabled { color: rgb(100,100,108); }
            QComboBox, QPushButton { color: white; background: rgb(42,42,49); border: 1px solid rgb(62,62,72);
                border-radius: 6px; padding: 5px 10px; font-family: 'Segoe UI'; font-size: 10pt; }
            QComboBox:hover, QPushButton:hover { background: rgb(54,54,63); }
            QComboBox:focus, QPushButton:focus { border-color: rgb(30,185,100); }
            QComboBox:disabled { color: rgb(100,100,108); }
            QComboBox::drop-down { border: 0; width: 22px; }
            QCheckBox::indicator { width: 14px; height: 14px; border: 2px solid rgb(120,120,130); border-radius: 5px; }
            QCheckBox::indicator:checked { background: rgb(30,185,100); border-color: rgb(30,185,100); }
            QComboBox QAbstractItemView { color: white; background: rgb(32,32,38); outline: 0;
                selection-background-color: rgb(30,130,75); selection-color: white; }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 20)
        box.setSpacing(10)

        def text(words, name=""):
            widget = QLabel(words)
            widget.setObjectName(name)
            widget.setWordWrap(name in ("dim", "heard"))
            return widget
        box.addWidget(text("Headset button", "head"))
        self.on = QCheckBox("Use my headset button this way")
        self.on.setToolTip("Unticked, the button goes straight to your music player, as if this app wasn't there")
        self.on.toggled.connect(lambda on: self.save("headset_clicks", on))
        box.addWidget(self.on)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        box.addLayout(grid)
        self.boxes = {}

        def row(words, key, choices):
            combo = PickBox()
            combo.setMaxVisibleItems(len(choices))
            for value, name in choices:
                combo.addItem(name, value)
            combo.setMinimumWidth(250)
            combo.setFocusPolicy(Qt.StrongFocus)
            combo.currentIndexChanged.connect(lambda _index: self.save(key, combo.currentData()))
            words = text(words)
            grid.addWidget(words, len(self.boxes), 0)
            grid.addWidget(combo, len(self.boxes), 1)
            self.boxes[key] = (words, combo)
        for count in range(1, 6):
            row("1 press" if count == 1 else "%d presses" % count, "headset_press_%d" % count, HEADSET_ACTIONS)
        row("Wait for more presses", "headset_wait_ms", HEADSET_WAITS)
        row("Volume goes by", "headset_volume_step", HEADSET_STEPS)
        box.addWidget(text("A shorter wait makes the button react sooner. If two presses get counted as one and one, "
                           "make it longer. The play / pause key on a keyboard works the same way.", "dim"))
        self.heard = text("", "heard")
        box.addWidget(self.heard)
        buttons = QHBoxLayout()
        reset, close = QPushButton("Back to normal"), QPushButton("Close")
        reset.setToolTip("Puts all of this back to how it was at first")
        reset.clicked.connect(self.reset)
        close.clicked.connect(self.close)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        buttons.addWidget(close)
        box.addLayout(buttons)
        self.loading = False
        self.load()
        self.setFixedWidth(470)
        headset.clicks.connect(self.show_presses)

    def load(self):
        self.loading = True
        wanted = {"headset_press_%d" % count: press_action(self.settings, count) for count in range(1, 6)}
        wanted["headset_wait_ms"] = number(self.settings, "headset_wait_ms", HEADSET_WAITS, CLICK_GAP_MS)
        wanted["headset_volume_step"] = number(self.settings, "headset_volume_step", HEADSET_STEPS, VOLUME_STEP)
        for key, value in wanted.items():
            self.boxes[key][1].setCurrentIndex(self.boxes[key][1].findData(value))
        self.on.setChecked(flag(self.settings, "headset_clicks", True))
        self.loading = False
        self.use()

    def save(self, key, value):
        if not self.loading:
            self.settings.setValue(key, value)
            self.use()

    def use(self):
        self.headset.set_up(self.settings)
        on = self.on.isChecked()
        for words, combo in self.boxes.values():
            words.setEnabled(on)
            combo.setEnabled(on)
        self.heard.setText("Try it: press your headset button now." if on else "Off: the button goes straight to your player.")

    def reset(self):
        for key in self.boxes:
            self.settings.remove(key)
        self.settings.setValue("headset_clicks", True)
        self.load()

    def show_presses(self, count):
        self.heard.setText("Heard %s: %s" % ("1 press" if count == 1 else "%d presses" % count,
                                             dict(HEADSET_ACTIONS)[press_action(self.settings, count)]))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()

    def open(self):
        self.load()
        self.showNormal()
        self.raise_()
        self.activateWindow()


# ---- Windows' own volume / media popup -------------------------------------
class WindowsFlyout(QObject):
    """Keeps Windows' own volume and media popup out of the way while this app
    runs, so only this card shows. Windows 10 draws that popup in a hidden
    "NativeHWNDHost" window; minimizing that window stops it from appearing (the
    same trick tools like HideVolumeOSD use). Restored when the app quits."""

    def __init__(self, enabled=True):
        super().__init__()
        self.hwnd = None
        self.user32 = None
        if sys.platform == "win32" and not DEMO:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.WinDLL("user32")
            user32.FindWindowExW.argtypes = (wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR)
            user32.FindWindowExW.restype = wintypes.HWND
            for name in ("IsWindow", "IsIconic"):
                getattr(user32, name).argtypes = (wintypes.HWND,)
            user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
            self.user32 = user32
        # Checked often: the popup's window only appears the first time a volume or
        # media key is used, and comes back new whenever Explorer restarts.
        self.timer = QTimer(self, interval=250, timeout=self.check)
        self.set_enabled(enabled)

    def find(self):
        user32, host = self.user32, None
        while True:
            host = user32.FindWindowExW(None, host, "NativeHWNDHost", None)
            if not host:
                return None
            if user32.FindWindowExW(host, None, "DirectUIHWND", None):
                return host

    def check(self):
        try:
            if not self.hwnd or not self.user32.IsWindow(self.hwnd):
                self.hwnd = self.find()
                if self.hwnd:
                    log("hiding Windows' own volume popup")
            if self.hwnd and not self.user32.IsIconic(self.hwnd):
                self.user32.ShowWindow(self.hwnd, 6)  # SW_MINIMIZE
        except Exception:
            log("could not hide Windows' volume popup:", traceback.format_exc())
            self.timer.stop()

    def set_enabled(self, on):
        self.enabled = on
        if not self.user32:
            return
        if on:
            self.check()
            self.timer.start()
        else:
            self.restore()

    def restore(self):
        """Give Windows its popup back."""
        self.timer.stop()
        if self.user32 and self.hwnd and self.user32.IsWindow(self.hwnd):
            self.user32.ShowWindow(self.hwnd, 9)  # SW_RESTORE
            self.user32.ShowWindow(self.hwnd, 0)  # SW_HIDE: it shows itself again when needed
        self.hwnd = None


# ---- widgets ---------------------------------------------------------------
class JumpSlider(QSlider):
    """Clicking the bar jumps straight to that spot (and you can keep dragging)."""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            option = QStyleOptionSlider()
            self.initStyleOption(option)
            handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
            if not handle.contains(event.position().toPoint()):
                groove = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
                span = max(1, groove.width() - handle.width())
                x = int(event.position().x() - groove.x() - handle.width() / 2)
                value = QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), max(0, min(span, x)), span)
                self.setValue(value)
                self.sliderMoved.emit(value)
        super().mousePressEvent(event)


class ToneSlider(JumpSlider):
    """A -12..+12 slider that fills from the middle (0) out to the knob, so you can
    see at a glance whether something is boosted or cut."""

    def __init__(self, owner):
        super().__init__(Qt.Horizontal)
        self.owner = owner
        self.setObjectName("tone")

    def paintEvent(self, event):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        groove = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        span = max(1, groove.width() - handle.width())

        def x_of(value):
            return groove.x() + handle.width() / 2 + QStyle.sliderPositionFromValue(
                self.minimum(), self.maximum(), value, span)

        zero, here = x_of(max(self.minimum(), 0)), x_of(self.value())
        height = self.owner.px(4)
        top = groove.center().y() - height / 2 + 0.5
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 120))  # small tick marking 0
        painter.drawRect(QRectF(zero - 0.75, top - self.owner.px(3), 1.5, height + 2 * self.owner.px(3)))
        if abs(here - zero) > 0.5:
            painter.setBrush(QColor(*(round(255 * min(1, v)) for v in self.owner.accent)))
            painter.drawRoundedRect(QRectF(min(zero, here), top, abs(here - zero), height), height / 2, height / 2)
        painter.end()
        super().paintEvent(event)


class ToneDial(QWidget):
    """Another look for one of the tone sliders: an upright slider or a round knob. It only
    shows and changes that slider's value. Drag or scroll; double-click resets to 0."""

    def __init__(self, owner, slider, name):
        super().__init__()
        self.owner, self.slider, self.name = owner, slider, name
        self.start = None
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(slider.toolTip().split(" (double")[0] + " (drag or scroll, double-click to reset)")
        slider.valueChanged.connect(lambda _value: self.update())

    def round(self):
        return self.owner.layout_name == "dials"

    def apply_scale(self):
        self.setMinimumSize(self.owner.px(70), self.owner.px(74 if self.round() else 104))
        self.setFixedHeight(self.owner.px(74 if self.round() else 104))

    def track(self):
        """Top and bottom of the upright slider's travel."""
        return self.owner.px(22), self.height() - self.owner.px(22)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.start = (event.position().y(), self.slider.value())
            if not self.round():
                self.move_to(event.position().y())
            event.accept()

    def move_to(self, y):
        top, bottom = self.track()
        low, high = self.slider.minimum(), self.slider.maximum()
        self.slider.setValue(round(high - (y - top) / max(1, bottom - top) * (high - low)))

    def mouseMoveEvent(self, event):
        if self.start and event.buttons() & Qt.LeftButton:
            if self.round():
                self.slider.setValue(round(self.start[1] + (self.start[0] - event.position().y()) / self.owner.px(5)))
            else:
                self.move_to(event.position().y())
        event.accept()

    def mouseReleaseEvent(self, event):
        self.start = None
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.start = None
        self.slider.setValue(0)
        event.accept()

    def wheelEvent(self, event):
        turn = event.angleDelta().y()
        if turn:
            self.slider.setValue(self.slider.value() + (1 if turn > 0 else -1))
        event.accept()

    def paintEvent(self, _event):
        px, value = self.owner.px, self.slider.value()
        low, high = self.slider.minimum(), self.slider.maximum()
        accent = QColor(*(round(255 * min(1, v)) for v in self.owner.accent))
        dim, middle = QColor(255, 255, 255, 51), self.width() / 2
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont("Segoe UI")
        font.setPixelSize(px(11))
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255, 190))
        line = px(16)
        painter.drawText(QRect(0, self.height() - line, self.width(), line), Qt.AlignCenter, self.name)
        if self.round():
            size = self.height() - line - px(6)
            ring = QRectF(middle - size / 2, px(3), size, size)
            painter.drawText(ring, Qt.AlignCenter, "%+d" % value)
            pen = QPen(dim, px(4))
            pen.setCapStyle(Qt.RoundCap)
            painter.setPen(pen)
            painter.drawArc(ring, -45 * 16, 270 * 16)
            if value:  # filled from the top (0) towards the value
                pen.setColor(accent)
                painter.setPen(pen)
                painter.drawArc(ring, 90 * 16, round(-270 * 16 * value / (high - low)))
            angle = math.radians(90 - 270 * value / (high - low))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255))
            painter.drawEllipse(QRectF(middle + math.cos(angle) * size / 2 - px(4),
                                       ring.center().y() - math.sin(angle) * size / 2 - px(4), px(8), px(8)))
            return
        painter.drawText(QRect(0, 0, self.width(), line), Qt.AlignCenter, "%+d" % value)
        top, bottom = self.track()
        zero, here = [top + (high - v) / (high - low) * (bottom - top) for v in (0, value)]
        wide = px(5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(dim)
        painter.drawRoundedRect(QRectF(middle - wide / 2, top, wide, bottom - top), wide / 2, wide / 2)
        painter.drawRect(QRectF(middle - px(8), zero - 0.75, px(16), 1.5))
        painter.setBrush(accent)
        painter.drawRect(QRectF(middle - wide / 2, min(zero, here), wide, abs(here - zero)))
        painter.setBrush(QColor(255, 255, 255))
        painter.drawEllipse(QRectF(middle - px(7), here - px(7), px(14), px(14)))


class Cover(QWidget):
    """The cover picture with rounded corners and a soft shadow."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.size_px = ART_SIZE
        self.pixmap = None
        self.scaled_cache = (None, None)
        self.setMouseTracking(True)
        self.set_cover_size(ART_SIZE)

    def scaled_pixmap(self, size):
        """The cover at exactly `size` screen pixels. Shrinking a big picture in
        halving steps keeps it crisp (one big jump makes it grainy)."""
        ratio = self.devicePixelRatioF()
        key = (id(self.pixmap), size, ratio)
        if self.scaled_cache[0] == key:
            return self.scaled_cache[1]
        target = max(1, round(size * ratio))
        image = self.pixmap.toImage()
        side = min(image.width(), image.height())
        image = image.copy((image.width() - side) // 2, (image.height() - side) // 2, side, side)  # square crop
        while image.width() >= 2 * target:
            image = image.scaled(image.width() // 2, image.height() // 2, Qt.IgnoreAspectRatio,
                                 Qt.SmoothTransformation)
        result = QPixmap.fromImage(image.scaled(target, target, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        result.setDevicePixelRatio(ratio)
        self.scaled_cache = (key, result)
        return result

    def margin(self):
        return 2 + round(self.size_px * (0.015 if self.owner.side else 0.035))  # maximised: more picture, less shadow

    def set_cover_size(self, size):
        self.size_px = int(size)
        total = self.size_px + 2 * self.margin()
        self.setFixedSize(total, total)
        self.update()

    def radius(self):
        return max(4, round(max(10 * self.owner.scale, self.size_px * 0.03)))

    def cover_rect(self):
        m = self.margin()
        return QRect(m, m, self.size_px, self.size_px)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        m, size, r = self.margin(), self.size_px, self.radius()
        painter.setPen(Qt.NoPen)
        for i in range(8, 0, -1):  # soft, slightly dropped shadow
            grow = (m - 1) * i / 8
            painter.setBrush(QColor(0, 0, 0, 13))
            painter.drawRoundedRect(QRectF(m - grow, m - grow + grow * 0.45, size + 2 * grow, size + 2 * grow),
                                    r + grow, r + grow)
        path = QPainterPath()
        path.addRoundedRect(QRectF(m, m, size, size), r, r)
        painter.setClipPath(path)
        if self.pixmap and not self.pixmap.isNull():
            painter.drawPixmap(m, m, self.scaled_pixmap(size))
        else:
            painter.fillRect(QRect(m, m, size, size), QColor(255, 255, 255, 26))


class LevelMeter(QWidget):
    """A thin bar showing how loud the audio is right now, with a peak marker, and
    a handle you can drag to set the ceiling: the loudest the limiter lets the
    sound get (the red-tinted part above it is what gets held back)."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.level = self.hold = 0.0
        self.hold_until = 0.0
        self.app_limit = None  # where the amber handle is drawn, on its way to the app's limit
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.refresh_tip()

    def adjustable(self):
        return self.owner.effects.limiter_ready()

    def x_for(self, db):
        return self.width() * max(0.0, min(1.0, (db + METER_RANGE_DB) / METER_RANGE_DB))

    def db_at(self, x):
        db = x / max(1, self.width()) * METER_RANGE_DB - METER_RANGE_DB
        return round(max(CEILING_LOWEST_DB, min(0.0, db)) * 2) / 2  # half-dB steps

    def refresh_tip(self):
        ease = self.owner.effects.ease
        eased = "Click protection: turned down %g dB right now (the amber handle). " % ease if ease else ""
        if self.owner.effects.limiter_ready():
            self.setToolTip(eased + "How loud the sound is right now. Drag the white handle to set the loudest it may "
                            "get (now %.1f dB); double-click to reset to %.1f dB."
                            % (self.owner.effects.ceiling, LIMITER_CEILING_DB))
            self.setCursor(Qt.SizeHorCursor)
        else:
            self.setToolTip(eased + "How loud the sound is right now")
            self.unsetCursor()

    def drag_to(self, event):
        if not self.adjustable():
            return
        db = self.db_at(event.position().x())
        self.owner.set_ceiling(db)
        from PySide6.QtWidgets import QToolTip
        QToolTip.showText(event.globalPosition().toPoint(), "Loudest: %.1f dB" % db, self)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_to(event)
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self.drag_to(event)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if self.adjustable():
            self.owner.set_ceiling(LIMITER_CEILING_DB)
        event.accept()

    def app_target(self):
        effects = self.owner.effects
        return (effects.ceiling if self.adjustable() else 0.0) - effects.ease

    def set_peak(self, peak):
        limit = self.app_target()
        if self.app_limit is None or abs(limit - self.app_limit) < 0.05:
            self.app_limit = limit
        else:
            self.app_limit += (limit - self.app_limit) * 0.12
        target = 0.0
        if peak and peak > 0:
            target = max(0.0, min(1.0, (20 * math.log10(peak) + METER_RANGE_DB) / METER_RANGE_DB))
        self.level = max(target, self.level - 0.03)  # rises at once, falls gently
        now = _now()
        if self.level >= self.hold:
            self.hold, self.hold_until = self.level, now + 1.0
        elif now > self.hold_until:
            self.hold = max(self.level, self.hold - 0.015)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        full = QRectF(self.rect())
        bar_h = max(2.0, self.owner.px(3))
        rect = QRectF(0, (full.height() - bar_h) / 2, full.width(), bar_h)  # the bar sits in the middle
        radius = bar_h / 2
        painter.setBrush(QColor(255, 255, 255, 51))
        painter.drawRoundedRect(rect, radius, radius)
        adjustable = self.adjustable()
        cx = self.x_for(self.owner.effects.ceiling)
        if adjustable:  # above the ceiling: what the limiter holds back
            painter.setBrush(QColor(255, 110, 100, 70))
            painter.drawRoundedRect(QRectF(cx, rect.y(), rect.width() - cx, bar_h), radius, radius)
        r, g, b = (round(255 * min(1, v)) for v in self.owner.accent)
        ease = self.owner.effects.ease
        yours = self.owner.effects.ceiling if adjustable else 0.0
        limit = self.app_target() if self.app_limit is None else self.app_limit
        app_x = self.x_for(limit)
        ease = ease or limit < yours - 0.05  # (still gliding back)
        if ease:  # click protection at work: amber from the app's own limit up to yours
            end = cx if adjustable else rect.width()
            painter.setBrush(QColor(255, 190, 70, 210))
            painter.drawRoundedRect(QRectF(app_x, rect.y(), end - app_x, bar_h), radius, radius)
        if self.level > 0.005:
            fill = QLinearGradient(0, 0, rect.width(), 0)
            fill.setColorAt(0, QColor(r, g, b))
            fill.setColorAt(0.85, QColor(r, g, b))
            fill.setColorAt(1, QColor(255, 110, 100))  # the very top turns red
            painter.setBrush(fill)
            painter.drawRoundedRect(QRectF(0, rect.y(), max(bar_h, rect.width() * self.level), bar_h),
                                    radius, radius)
        if self.hold > 0.02:
            x = min(rect.width() - 2, rect.width() * self.hold)
            painter.setBrush(QColor(255, 255, 255, 150))
            painter.drawRect(QRectF(x - 1, rect.y(), 2, bar_h))
        if adjustable:  # the ceiling handle: a small white pill across the bar (amber: the app's own limit)
            w = max(3.0, self.owner.px(4))
            for at, color in ([(app_x, QColor(255, 190, 70))] if ease else []) + [(cx, QColor(255, 255, 255, 235))]:
                x = max(0.0, min(full.width() - w, at - w / 2))
                painter.setBrush(QColor(0, 0, 0, 60))
                painter.drawRoundedRect(QRectF(x - 1, 0, w + 2, full.height()), w / 2 + 1, w / 2 + 1)
                painter.setBrush(color)
                painter.drawRoundedRect(QRectF(x, 1, w, full.height() - 2), w / 2, w / 2)


def shadowed(widget):
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(6)
    shadow.setOffset(0, 1)
    shadow.setColor(QColor(0, 0, 0, 160))
    widget.setGraphicsEffect(shadow)
    return widget


def label(name):
    widget = QLabel()
    widget.setObjectName(name)
    widget.setMouseTracking(True)
    return shadowed(widget)


def wrap_lines(text, metrics, width, max_lines):
    """Break text into at most max_lines lines that fit width (also for text without
    spaces, like Japanese), cutting the last line off with an ellipsis if needed."""
    lines, current = [], ""
    pieces = []
    for word in text.split(" "):
        if metrics.horizontalAdvance(word) <= width:
            pieces.append(word)
        else:  # too long on its own: allow breaks between characters
            pieces.extend(list(word) if not pieces or True else [word])
            pieces.append(None)  # marks the end of a character run
    joiner = " "
    for piece in pieces:
        if piece is None:
            joiner = " "
            continue
        candidate = current + (joiner if current else "") + piece
        if metrics.horizontalAdvance(candidate) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = piece
        joiner = "" if len(piece) == 1 and metrics.horizontalAdvance(piece) > 0 and \
            not piece.isascii() else " "
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        rest = " ".join(lines[max_lines - 1:])
        lines = lines[:max_lines - 1] + [metrics.elidedText(rest, Qt.ElideRight, width)]
    return lines or [""]


class TextLabel(QLabel):
    """Wraps onto up to `lines` lines, then cuts off with an ellipsis."""

    def __init__(self, name, lines):
        super().__init__()
        self.setObjectName(name)
        self.full = ""
        self.lines = lines
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        shadowed(self)

    def set_full_text(self, text):
        self.full = text or ""
        self.setToolTip(self.full)
        self.relayout()

    def relayout(self):
        metrics = self.fontMetrics()
        width = self.width()
        lines = wrap_lines(self.full, metrics, width, self.lines) if width > 20 else [self.full]
        text = "\n".join(lines)
        if text != self.text():
            self.setText(text)
        height = metrics.lineSpacing() * len(lines) + 2
        if self.height() != height or self.minimumHeight() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.relayout()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (event.Type.FontChange, event.Type.StyleChange):
            QTimer.singleShot(0, self.relayout)


def button(role, text, tip, action, checkable=False):
    widget = QPushButton(text)
    widget.setProperty("role", role)
    widget.setToolTip(tip)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setFocusPolicy(Qt.NoFocus)
    widget.setCheckable(checkable)
    widget.clicked.connect(action)
    return widget


class Flyout(QWidget):
    def __init__(self, media, volume, settings, effects, keep_awake):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Window)
        self.media, self.volume_ctl = media, volume
        self.settings, self.effects, self.keep_awake_tone = settings, effects, keep_awake
        self.setWindowTitle(APP_NAME)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.scale = 1.0
        self.side = False
        self.layout_name = str(self.settings.value("layout", "beside"))
        if self.layout_name not in dict(LAYOUTS):
            self.layout_name = "beside"
        self.placed = "beside"  # how the parts are arranged right now
        self.stage, self.stage_boxes = None, []
        self.more_open = flag(self.settings, "more_open")
        self.new_size = False  # another layout was chosen while maximised
        self.effects_available = effects.available()  # (before measuring the card)
        self.info = {}
        self.open_headset = None  # opens the headset button window (set by main)
        self.last_key = None
        self.first_state = True
        self.backdrop = None
        self.accent = DEFAULT_ACCENT
        self.seek_guard_until = 0.0
        self.syncing = False
        self.cover_drag = None
        self.cover_share = float(self.settings.value("cover_share", 1.0))  # full screen
        self.card_cover = max(0.1, min(1.0, float(self.settings.value("card_cover", 1.0))))  # small card
        self.build()
        self.apply_scale(1.0, force=True)
        self.place(self.placement())
        for widget in self.volume_widgets + (self.meter,):
            widget.hide()
        self.sync_volume()
        self.restore_geometry()
        media.state.connect(self.on_state)
        media.cover.connect(self.on_cover_image)
        if hasattr(media, "cover_note"):
            media.cover_note.connect(self.on_cover_note)
        media.cover_busy.connect(self.reload_button.setChecked)
        media.failed.connect(lambda text: self.title.set_full_text(text))
        self.volume_timer = QTimer(self, interval=700, timeout=self.sync_volume)
        self.volume_timer.start()
        self.device_timer = QTimer(self, interval=3000, timeout=self.volume_ctl.follow_default)
        self.device_timer.start()
        self.meter_timer = QTimer(self, interval=40, timeout=self.update_meter)
        self.meter_timer.start()
        self.effects_timer = QTimer(self, singleShot=True, interval=150, timeout=self.save_effects)
        self.guard = ClickGuard(self.effects, flag(self.settings, "click_guard", True))
        self.guard_timer = QTimer(self, interval=500, timeout=self.check_guard)
        self.guard_timer.start()
        self.show_guard()
        self.refresh_effects()
        self.eq_check_timer = QTimer(self, interval=4000, timeout=self.refresh_effects)
        self.eq_check_timer.start()
        if self.effects.available():
            self.effects.apply()

    # ---- building ----------------------------------------------------------
    def build(self):
        self.card = QVBoxLayout(self)
        self.top = QHBoxLayout()
        self.card.addLayout(self.top, 1)
        self.cover = Cover(self)
        self.top.addWidget(self.cover, 0, Qt.AlignVCenter)

        self.info_box = QVBoxLayout()
        self.info_box.setSpacing(2)
        self.info_box.setContentsMargins(9, 0, 9, 0)
        self.header = QHBoxLayout()  # where the cover came from, and the window buttons
        self.info_box.addLayout(self.header)
        self.info_box.addStretch(1)
        self.cover_status = TextLabel("small", 1)
        self.header.addWidget(self.cover_status, 1)
        self.title = TextLabel("title", 2)
        self.title.set_full_text("Nothing playing")
        self.artist = TextLabel("artist", 1)
        self.album = TextLabel("album", 2)
        self.album.hide()
        for widget in (self.title, self.artist, self.album):
            self.info_box.addWidget(widget)
        self.controls = QHBoxLayout()
        self.prev_button = button("media", GLYPH["prev"], "Previous", lambda: self.media.command("prev"))
        self.play_button = button("primary", GLYPH["play"], "Play / pause", lambda: self.media.command("toggle"))
        self.next_button = button("media", GLYPH["next"], "Next", lambda: self.media.command("next"))
        for widget in (self.prev_button, self.play_button, self.next_button):
            self.controls.addWidget(widget)
        self.controls.addStretch(1)
        self.more_button = button("chip", "More", "Show or hide the other controls", self.toggle_more, checkable=True)
        self.controls.addWidget(self.more_button)
        self.controls_holder = QWidget()
        self.controls_holder.setMouseTracking(True)
        self.controls.setContentsMargins(0, 0, 0, 0)
        self.controls_holder.setLayout(self.controls)
        self.info_box.addWidget(self.controls_holder)
        self.rows_box = QVBoxLayout()  # timeline, sliders and chips, filled in below
        self.info_box.addLayout(self.rows_box)
        self.info_box.addStretch(1)
        self.info_holder = QWidget()
        self.info_holder.setMouseTracking(True)
        self.info_holder.setLayout(self.info_box)
        self.top.addWidget(self.info_holder, 1)

        self.window_buttons = QWidget()
        self.window_buttons.setMouseTracking(True)
        row = QHBoxLayout(self.window_buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.min_button = button("window", GLYPH["min"], "Minimise", self.showMinimized)
        self.max_button = button("window", GLYPH["max"], "Maximise", self.toggle_maximize)
        self.close_button = button("window", GLYPH["close"], "Close", self.hide)
        for widget in (self.min_button, self.max_button, self.close_button):
            row.addWidget(widget)
        self.header.addWidget(self.window_buttons, 0, Qt.AlignTop)

        self.progress_row = QWidget()
        progress = QHBoxLayout(self.progress_row)
        progress.setContentsMargins(0, 0, 0, 0)
        self.elapsed = label("small")
        self.elapsed.setText("0:00")
        self.seek = JumpSlider(Qt.Horizontal)
        self.seek.setObjectName("seek")
        self.total = label("small")
        self.total.setText("0:00")
        progress.addWidget(self.elapsed)
        progress.addWidget(self.seek, 1)
        progress.addWidget(self.total)
        self.progress_row.hide()

        # Volume, bass, treble and loudness share one grid, so the names, sliders
        # and numbers line up in three neat columns.
        self.mixer = QWidget()
        self.mixer_grid = grid = QGridLayout(self.mixer)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setColumnStretch(1, 1)
        self.volume_icon = label("icon")
        self.volume_icon.setText(GLYPH["volume"])
        self.volume = JumpSlider(Qt.Horizontal)
        self.volume.setObjectName("volume")
        self.volume.setRange(0, 100)
        self.volume_label = label("small")
        self.volume_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.meter = LevelMeter(self)  # thin live-level strip right under the volume slider
        volume_stack = QWidget()
        volume_stack.setMouseTracking(True)
        stack = QVBoxLayout(volume_stack)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(0)
        stack.addWidget(self.volume)
        stack.addWidget(self.meter)
        self.volume_widgets = (self.volume_icon, volume_stack, self.volume_label)

        self.guard_chip = button("chip", "Auto", "Click protection: listens to the song and moves its own, lower limit along with "
                                 "it whenever your bass and treble push too far. Click to switch it on or off",
                                 lambda: self.set_guard(self.guard_chip.isChecked()), checkable=True)
        self.guard_status = label("small")
        self.guard_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.guard_widgets = (self.guard_chip, self.guard_status)

        self.bass_label, self.bass, self.bass_value = self.tone_slider("Bass", self.effects.bass)
        self.treble_label, self.treble, self.treble_value = self.tone_slider("Treble", self.effects.treble)
        self.loud_label, self.loudness, self.loud_value = self.tone_slider(
            "Loudness", self.effects.loudness, -12,
            "Up: fuller sound, lifts the deep bass and top treble. Down: lighter, softens them")
        self.tone_widgets = (self.bass_label, self.bass, self.bass_value, self.treble_label, self.treble,
                             self.treble_value, self.loud_label, self.loudness, self.loud_value)
        for row, widgets in enumerate([self.volume_widgets, self.guard_widgets, self.tone_widgets[0:3], self.tone_widgets[3:6],
                                       self.tone_widgets[6:9]]):
            for column, widget in enumerate(widgets):
                grid.addWidget(widget, row, column, Qt.AlignVCenter)
        self.eq_notice = button("chip", "Get Equalizer APO for bass, treble && surround",
                                "Windows has no equaliser of its own. Equalizer APO is free: install it, tick "
                                "your headset in its Device Selector, restart the PC, and these controls appear.",
                                lambda: QDesktopServices.openUrl(QUrl(EQ_URL)))
        grid.addWidget(self.eq_notice, 5, 0, 1, 3, Qt.AlignLeft)

        self.chips_row = QWidget()
        chips = QHBoxLayout(self.chips_row)
        chips.setContentsMargins(0, 0, 0, 0)
        self.shuffle = button("chip", "Shuffle", "Play songs in random order",
                              lambda: self.media.command("shuffle", self.shuffle.isChecked()), checkable=True)
        self.repeat = button("chip", "Repeat", "Repeat the playlist or album",
                             lambda: self.media.command("repeat", self.repeat.isChecked()), checkable=True)
        self.awake = button("chip", "Keep awake", "Plays a %d Hz tone, too low to hear, so your headset "
                            "doesn't switch itself off during silence" % TONE_HZ, self.on_keep_awake, checkable=True)
        self.awake.setChecked(flag(self.settings, "keep_awake"))
        for chip in (self.shuffle, self.repeat, self.awake):
            chips.addWidget(chip)
        chips.addStretch(1)
        self.reload_button = button("reload", "\ue72c", "Reload the picture. Lit up while it is still checking",
                                    self.reload_cover, checkable=True)
        chips.addWidget(self.reload_button)  # at the far right of the bottom row
        self.on_keep_awake()

        # Sound panel: headphone surround mode, tone style, volume leveler.
        self.sound_row = QWidget()
        sound = QHBoxLayout(self.sound_row)
        sound.setContentsMargins(0, 0, 0, 0)
        self.mode_chip = button("chip", "", "", lambda: self.pick_from(self.mode_chip, MODE_LABELS, MODE_TIPS,
                                                                       self.effects.mode, self.set_mode),
                                checkable=True)
        self.style_chip = button("chip", "", "", lambda: self.pick_from(self.style_chip, STYLE_LABELS, STYLE_TIPS,
                                                                        self.effects.style, self.set_style))
        self.leveler_chip = button("chip", "Leveler", "Evens out the volume: quiet parts come up closer to loud "
                                   "ones (up to %d dB), loud parts stay under your ceiling" % -LEVELER_DB,
                                   self.on_leveler, checkable=True)
        self.leveler_chip.setChecked(self.effects.leveler)
        for chip in (self.mode_chip, self.style_chip, self.leveler_chip):
            sound.addWidget(chip)
        sound.addStretch(1)
        self.update_sound_chips()

        self.dials = QWidget()  # the tone sliders' other look (equalizer and dials layouts)
        dials = QHBoxLayout(self.dials)
        dials.setContentsMargins(0, 0, 0, 0)
        self.tone_dials = [ToneDial(self, slider, name) for slider, name in (
            (self.bass, "Bass"), (self.treble, "Treble"), (self.loudness, "Loudness"))]
        for dial in self.tone_dials:
            dials.addWidget(dial)

        self.rows = (self.progress_row, self.mixer, self.dials, self.sound_row, self.chips_row)
        for row_widget in self.rows:
            row_widget.setMouseTracking(True)
            self.rows_box.addWidget(row_widget)

        for slider in (self.seek, self.volume):
            slider.setFocusPolicy(Qt.NoFocus)
            slider.setCursor(Qt.PointingHandCursor)
        self.seek.sliderReleased.connect(self.on_seek)
        self.seek.sliderMoved.connect(lambda v: self.elapsed.setText(clock(v)))
        self.volume.valueChanged.connect(self.on_volume_changed)

    def tone_slider(self, name, value, lowest=-12, tip=""):
        name_label = label("small")
        name_label.setText(name)
        slider = ToneSlider(self)
        slider.setRange(lowest, 12)
        slider.setValue(value)
        slider.setFocusPolicy(Qt.NoFocus)
        slider.setCursor(Qt.PointingHandCursor)
        slider.setToolTip((tip + ". " if tip else "") + name + " in dB (double-click the label to reset)")
        value_label = label("small")
        value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value_label.setText("%+d" % value)
        name_label.mouseDoubleClickEvent = lambda _event: slider.setValue(0)
        slider.valueChanged.connect(lambda v: (value_label.setText("%+d" % v), self.effects_timer.start()))
        return name_label, slider, value_label

    def measure_base_height(self):
        """Card height at normal size: the column beside the cover, with a 2-line title."""
        for widget in (self.title, self.artist, self.cover_status) + self.rows:
            widget.ensurePolished()
        header = max(self.px(22), self.cover_status.fontMetrics().lineSpacing() + 2)
        song = 2 * self.title.fontMetrics().lineSpacing() + self.artist.fontMetrics().lineSpacing() + 4
        shown = [w for w in self.rows if w is self.progress_row or not w.isHidden()]
        rows = sum(w.sizeHint().height() for w in shown) + (len(shown) - 1) * self.rows_box.spacing()
        gaps = 7 * self.info_box.spacing() + self.px(8)
        return header + song + self.px(42) + rows + gaps + 2 * self.px(16) + 4

    # ---- layouts -----------------------------------------------------------
    def placement(self):
        """Equalizer and dials are the default arrangement with another look for the tone sliders."""
        return self.layout_name if self.layout_name in ("overlay", "mini", "split", "strip") else "beside"

    def folded(self):
        return self.placed in FOLDING and not self.more_open

    def show_parts(self):
        """Shows what belongs in this layout, as far as this PC has it."""
        available, folded = self.effects_available is not False, self.folded()
        dials = self.layout_name in ("equalizer", "dials")
        tones = available and (not folded or self.placed == "strip")
        for widget in self.tone_widgets:
            widget.setVisible(tones and not dials)
        self.dials.setVisible(tones and dials)
        for widget in self.guard_widgets:
            widget.setVisible(tones)
        self.eq_notice.setVisible(not available and not folded)
        self.sound_row.setVisible(available and not folded)
        self.chips_row.setVisible(not folded)
        self.more_button.setVisible(self.placed in FOLDING)
        self.more_button.setChecked(self.more_open)
        self.more_button.setText("Less" if self.more_open else "More")

    def place(self, kind):
        """Moves the card's parts into the arrangement `kind` and measures how small it can be."""
        self.setUpdatesEnabled(False)
        songs = (self.cover_status, self.window_buttons, self.title, self.artist, self.album, self.controls_holder)
        parts = (self.cover,) + songs + self.rows
        hidden = {widget: widget.isHidden() for widget in parts}
        for widget in parts:
            widget.setParent(None)
        if self.stage:
            self.card.removeWidget(self.stage)
            self.stage.hide()
            self.stage.deleteLater()
        self.stage, self.stage_boxes, self.placed = None, [], kind
        self.info_holder.setVisible(kind == "beside")
        self.card.setStretch(0, 1 if kind == "beside" else 0)
        self.title.lines, self.artist.lines, self.cover_status.lines = (1 if kind in ("mini", "strip") else 2), 1, 1
        if kind == "beside":
            self.top.insertWidget(0, self.cover, 0, Qt.AlignVCenter)
            self.header.addWidget(self.cover_status, 1)
            self.header.addWidget(self.window_buttons, 0, Qt.AlignTop)
            for number, widget in enumerate((self.title, self.artist, self.album, self.controls_holder), 2):
                self.info_box.insertWidget(number, widget)
            for widget in self.rows:
                self.rows_box.addWidget(widget)
        else:
            self.build_stage(kind)
        for widget in parts:
            widget.setVisible(not hidden[widget])
        self.cover.setVisible(kind != "overlay")  # there the card itself paints the picture
        self.update_album()
        self.show_parts()
        self.update_base()
        self.setUpdatesEnabled(True)

    def build_stage(self, kind):
        self.stage = QWidget()
        self.stage.setMouseTracking(True)

        def box(layout, spacing, *items):
            """Fills a row or column; a number is a stretch, a pair is a widget with its stretch."""
            layout.setContentsMargins(0, 0, 0, 0)
            self.stage_boxes.append((layout, spacing))
            for item in items:
                if isinstance(item, int):
                    layout.addStretch(item)
                    continue
                item, stretch = item if isinstance(item, tuple) else (item, 0)
                if isinstance(item, QWidget):
                    layout.addWidget(item, stretch)
                else:
                    layout.addLayout(item, stretch)
            return layout

        def row(*items, spacing=8):
            return box(QHBoxLayout(), spacing, *items)

        def column(*items, spacing=5):
            return box(QVBoxLayout(), spacing, *items)

        top = row((self.cover_status, 1), self.window_buttons)
        song = (self.title, self.artist, self.album)
        if kind == "overlay":
            whole = column(top, 1, *song, self.controls_holder, *self.rows, spacing=6)
        elif kind == "mini":
            beside = column(top, 1, *song, self.controls_holder, 1, spacing=2)
            whole = column(row(self.cover, (beside, 1), spacing=12), *self.rows, 1, spacing=8)
        elif kind == "split":
            left = column(1, *song, self.controls_holder, self.progress_row, self.chips_row, 1, spacing=7)
            right = column(top, 1, self.mixer, self.dials, self.sound_row, 1, spacing=9)
            whole = row((left, 1), self.cover, (right, 1), spacing=16)
        else:  # strip
            text = column(1, *song, self.progress_row, 1, spacing=2)
            sound = column(1, self.mixer, self.dials, 1)
            corner = column(self.window_buttons, 1)
            bar = row(self.cover, (text, 3), self.controls_holder, (sound, 3), corner, spacing=16)
            extra = row(self.sound_row, self.chips_row, (self.cover_status, 1), spacing=16)
            whole = column(1, bar, extra, 1, spacing=8)
        self.stage.setLayout(whole)
        self.card.addWidget(self.stage, 1)

    def update_base(self):
        """Works out the smallest size of the current arrangement, at normal scale."""
        self.apply_scale(1.0, force=True)
        # With the volume bars and the timeline, so they always have room.
        absent = [w for w in self.volume_widgets + (self.meter, self.progress_row) if w.isHidden()]
        if self.placed == "beside" and self.eq_notice.isHidden():
            absent.append(self.eq_notice)  # a little air, and room for it on a PC without Equalizer APO
        for widget in absent:
            widget.show()
        for grid in [self.mixer_grid] + [row.layout() for row in self.rows]:
            grid.invalidate()
        for text in (self.title, self.artist, self.cover_status):
            text.ensurePolished()
            text.setFixedHeight(text.lines * text.fontMetrics().lineSpacing() + 2)
        if self.placed == "beside":
            for layout in (self.header, self.rows_box, self.info_box):
                layout.invalidate()
            column = self.info_box.totalMinimumSize().height() + 2 * self.px(16)
            self.base_height = max(column, self.measure_base_height())
            self.base_width = self.beside_width()
        else:
            self.cover.set_cover_size(230 if self.placed == "split" else SMALL_COVER)
            for layout, _spacing in self.stage_boxes:
                layout.invalidate()
            need = self.stage.layout().totalMinimumSize()
            wide, high = SMALLEST[self.placed]
            self.base_width = max(wide, need.width() + 2 * self.px(16))
            self.base_height = max(high, need.height() + 2 * self.px(16))
        for text in (self.title, self.artist, self.cover_status):
            text.relayout()
        for widget in absent:
            widget.hide()
        if not self.isMaximized():
            self.setMinimumSize(self.base_width, self.base_height)
        self.apply_scale(self.fitting_scale(), force=True)
        QTimer.singleShot(0, self.fit_cover)

    def beside_width(self):
        """Smallest width (at normal scale): the cover, as big as was chosen, with the column beside it."""
        cover = max(math.ceil(LEAST_COVER * 1.07) + 4, math.ceil((self.base_height - 32) * self.card_cover))
        return cover + 3 * 16 + COLUMN_WIDTH

    def set_card_cover(self, share):
        """Another picture size on the small card. The card gets narrower or wider with it."""
        width, before = self.width(), self.cover.width()
        self.card_cover = max(0.1, min(1.0, share))
        self.base_width = self.beside_width()
        self.setMinimumSize(self.base_width, self.base_height)
        self.cover.set_cover_size(self.beside_cover())
        # Wide enough for the text size that goes with this height, so the picture gets its full size.
        scale = math.floor(max(1.0, min(self.height() / self.base_height, MAX_TEXT_SCALE)) * 20) / 20
        self.resize(max(width + self.cover.width() - before, math.ceil(scale * self.base_width)), self.height())

    def beside_cover(self):
        return max(self.px(LEAST_COVER), int(((self.height() - 2 * self.px(16)) * self.card_cover - 4) / 1.07))

    def pick_cover_size(self, share):
        if self.side:
            self.cover_share = share
            self.settings.setValue("cover_share", share)
            self.fit_cover()
        else:
            self.set_card_cover(share)
            self.settings.setValue("card_cover", self.card_cover)
            self.keep_on_screen()
            QTimer.singleShot(0, self.fit_cover)

    def set_layout(self, name):
        if name == self.layout_name:
            return
        self.layout_name = name
        self.settings.setValue("layout", name)
        if self.isMaximized():
            self.new_size = True
            self.show_parts()
            self.update_base()
        else:
            self.place(self.placement())
            self.use_smallest()

    def use_smallest(self):
        self.settings.setValue("card_layout", self.layout_name)
        self.resize(self.base_width, self.base_height)
        self.keep_on_screen()
        self.update()

    def toggle_more(self):
        scale, before = self.height() / self.base_height, self.base_height
        self.more_open = not self.more_open
        self.settings.setValue("more_open", self.more_open)
        self.show_parts()
        self.update_base()
        if self.base_height != before:  # mini and strip grow and shrink; overlay has the room already
            self.resize(self.width(), round(self.base_height * scale))
            self.keep_on_screen()  # (and remember the new size)
        self.update()

    def keep_on_screen(self):
        g = self.geometry()
        area = (QGuiApplication.screenAt(g.center()) or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(max(area.x(), min(g.x(), area.right() + 1 - g.width())),
                  max(area.y(), min(g.y(), area.bottom() + 1 - g.height())))
        self.save_geometry()

    def contextMenuEvent(self, event):
        sizes = COVER_SIZES if self.placed == "beside" else []
        self.pick_from(None, LAYOUTS, {}, self.layout_name, self.set_layout, event.globalPos(),
                       [(text, lambda s=share: self.pick_cover_size(s)) for share, text in sizes]
                       + ([("Headset button...", self.open_headset)] if self.open_headset else [])
                       + ([(self.guard_text(), lambda: self.set_guard(not self.guard.on), self.guard.on)]
                          if self.effects.available() else []))

    # ---- size and style ----------------------------------------------------
    def px(self, value):
        return max(1, round(value * self.scale))

    def apply_scale(self, scale, force=False):
        if scale == self.scale and not force:
            return
        self.scale = scale
        px = self.px
        pad = px(16)
        self.card.setContentsMargins(pad, px(6) if self.side else pad, pad, px(6) if self.side else pad)
        self.card.setSpacing(px(10))
        self.rows_box.setContentsMargins(0, px(8), 0, 0)
        self.rows_box.setSpacing(px(7))
        for layout, spacing in self.stage_boxes:
            layout.setSpacing(px(spacing))
        for dial in self.tone_dials:
            dial.apply_scale()
        self.top.setSpacing(px(16))
        self.controls.setSpacing(px(8))
        self.progress_row.layout().setSpacing(px(10))
        self.chips_row.layout().setSpacing(px(8))
        self.sound_row.layout().setSpacing(px(8))
        self.mixer_grid.setHorizontalSpacing(px(12))
        self.mixer_grid.setVerticalSpacing(px(2))
        self.mixer_grid.setColumnMinimumWidth(0, px(56))
        self.mixer_grid.setColumnMinimumWidth(2, px(34))
        self.meter.setFixedHeight(px(12))  # thin bar, but tall enough to grab the ceiling handle
        primary = px(42)
        self.play_button.setFixedSize(primary, primary)
        for widget in (self.prev_button, self.next_button):
            widget.setFixedSize(px(34), px(34))
        for widget in (self.min_button, self.max_button, self.close_button):
            widget.setFixedSize(px(24), px(22))
        self.volume_label.setMinimumWidth(px(36))
        self.reload_button.setFixedSize(px(26), px(26))
        self.restyle()

    def restyle(self):
        px, s = self.px, self.scale
        r, g, b = self.accent
        accent = "rgb(%d,%d,%d)" % tuple(round(255 * min(1, v)) for v in self.accent)
        accent_hover = "rgb(%d,%d,%d)" % tuple(round(255 * min(1, v * 1.12)) for v in self.accent)
        on_accent = "#15151a" if 0.299 * r + 0.587 * g + 0.114 * b > 0.55 else "#ffffff"
        title, artist = (19 * s, 13 * s) if self.side else (12 * s, 10.5 * s)
        small = 9 * min(s, 2.5)
        trough, bar = px(4), px(3)
        knob, seek_knob = px(13), px(11)
        knob += (knob - trough) % 2  # even difference keeps the knob perfectly round
        seek_knob += (seek_knob - bar) % 2
        self.setStyleSheet(f"""
            QLabel {{ color: white; background: transparent; font-family: "Segoe UI"; }}
            QLabel#title {{ font-size: {title:.1f}pt; font-weight: 600; }}
            QLabel#artist {{ font-size: {artist:.1f}pt; color: rgba(255,255,255,184); }}
            QLabel#album {{ font-size: {9.5 * s:.1f}pt; color: rgba(255,255,255,140); }}
            QLabel#small {{ font-size: {small:.1f}pt; color: rgba(255,255,255,158); }}
            QLabel#icon {{ font-family: "{ICON_FONT}"; font-size: {px(15)}px; color: rgba(255,255,255,205); }}
            QPushButton {{ font-family: "{ICON_FONT}"; border: none; color: white; background: transparent; }}
            QPushButton[role="media"] {{ font-size: {px(15)}px; border-radius: {px(17)}px; }}
            QPushButton[role="media"]:hover {{ background: rgba(255,255,255,36); }}
            QPushButton[role="media"]:pressed {{ background: rgba(255,255,255,61); }}
            QPushButton[role="media"]:disabled {{ color: rgba(255,255,255,90); }}
            QPushButton[role="primary"] {{ font-size: {px(17)}px; background: white; color: #15151a;
                                          border-radius: {px(42) // 2}px; }}
            QPushButton[role="primary"]:hover {{ background: rgba(255,255,255,220); }}
            QPushButton[role="primary"]:pressed {{ background: rgba(255,255,255,180); }}
            QPushButton[role="window"] {{ font-size: {px(10)}px; color: rgba(255,255,255,115); border-radius: 4px; }}
            QPushButton[role="window"]:hover {{ color: white; background: rgba(255,255,255,41); }}
            QPushButton[role="reload"] {{ font-size: {px(12)}px; background: rgba(255,255,255,28);
                                         border-radius: {px(26) // 2}px; }}
            QPushButton[role="reload"]:hover {{ background: rgba(255,255,255,48); }}
            QPushButton[role="reload"]:checked {{ background: {accent}; color: {on_accent}; }}
            QPushButton[role="chip"] {{ font-family: "Segoe UI"; font-size: {small:.1f}pt;
                background: rgba(255,255,255,28); color: rgba(255,255,255,210);
                border-radius: {px(13)}px; padding: {px(5)}px {px(12)}px; }}
            QPushButton[role="chip"]:hover {{ background: rgba(255,255,255,48); }}
            QPushButton[role="chip"]:checked {{ background: {accent}; color: {on_accent}; }}
            QPushButton[role="chip"]:checked:hover {{ background: {accent_hover}; }}
            QPushButton[role="chip"]:disabled {{ background: rgba(255,255,255,14); color: rgba(255,255,255,90); }}
            QSlider {{ background: transparent; min-height: {knob + 4}px; }}
            QSlider::groove:horizontal {{ height: {trough}px; background: rgba(255,255,255,51);
                                          border-radius: {max(1, trough // 2)}px; }}
            QSlider::sub-page:horizontal {{ background: {accent}; border-radius: {max(1, trough // 2)}px; }}
            QSlider::add-page:horizontal {{ background: transparent; }}
            QSlider::handle:horizontal {{ background: white; width: {knob}px; height: {knob}px;
                margin: -{(knob - trough) // 2}px 0; border-radius: {knob // 2}px; }}
            QSlider#tone::sub-page:horizontal {{ background: transparent; }}
            QSlider#tone::groove:horizontal {{ background: rgba(255,255,255,38); }}
            QSlider#seek::groove:horizontal {{ height: {bar}px; border-radius: {max(1, bar // 2)}px; }}
            QSlider#seek::sub-page:horizontal {{ background: rgba(255,255,255,235);
                                                border-radius: {max(1, bar // 2)}px; }}
            QSlider#seek::handle:horizontal {{ width: {seek_knob}px; height: {seek_knob}px;
                margin: -{(seek_knob - bar) // 2}px 0; border-radius: {seek_knob // 2}px; }}
        """)

    def cover_room(self):
        pad = self.px(16)
        if self.side:
            room = min(self.height() - 2 * self.px(6), int(self.width() * 0.62))
        elif self.placed in ("mini", "strip"):
            return self.px(SMALL_COVER)
        elif self.placed == "split":
            room = min(self.height() - 2 * pad, self.width() - 2 * pad - 2 * self.px(16) - 2 * self.px(COLUMN_WIDTH))
            return max(self.px(120), int((room - 4) / 1.07))
        else:
            # As big as was chosen, as long as the column beside it keeps its room.
            room = self.width() - 2 * pad - self.top.spacing() - self.px(COLUMN_WIDTH)
            return max(self.px(LEAST_COVER), min(self.beside_cover(), int((room - 4) / 1.07)))
        return max(self.px(ART_SIZE), int((room - 4) / (1.03 if self.side else 1.07)))  # leave the shadow margin free

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply_scale(self.fitting_scale())
        QTimer.singleShot(0, self.fit_cover)

    def fitting_scale(self):
        # Maximised, the column is kept well below the height it could fill: the cover is what should be big.
        height = self.base_height * (1.7 if self.side else 1)
        scale = max(1.0, min(self.width() / self.base_width, self.height() / height, MAX_TEXT_SCALE))
        return math.floor(scale * 20) / 20

    def fit_cover(self):
        if self.cover_drag:
            return
        room = self.cover_room()
        size = max(self.px(ART_SIZE), int(room * self.cover_share)) if self.side else room
        if abs(size - self.cover.size_px) > 2:
            self.cover.set_cover_size(size)
        if self.side:
            self.window_buttons.adjustSize()
            self.window_buttons.move(self.width() - self.window_buttons.width() - self.px(16), self.px(12))
            self.window_buttons.raise_()
            free = self.width() - self.cover.width() - self.top.spacing() - 2 * self.px(16) - 4
            self.info_holder.setFixedWidth(max(self.px(220), min(self.px(340), free)))
        for layout in (self.rows_box, self.info_box, self.top, self.card):  # after moving parts around, Qt can
            layout.invalidate()                                             # keep using sizes from before
        self.card.activate()

    def set_side_layout(self, side):
        """Maximised: larger text with room for the album, and the window buttons in the screen's corner."""
        if side == self.side:
            return
        if side and self.placed != "beside":
            self.place("beside")
        self.side = side
        self.window_buttons.setParent(None)
        self.title.lines, self.artist.lines, self.cover_status.lines = (3, 2, 2) if side else (2, 1, 1)
        if side:
            self.info_box.insertWidget(2, self.cover_status)  # right above the title
            self.window_buttons.setParent(self)  # floats in the corner, so the cover can use the full height
            self.top.insertStretch(0, 1)
            self.top.addStretch(1)
            self.top.setStretchFactor(self.info_holder, 0)
        else:
            self.top.removeItem(self.top.itemAt(self.top.count() - 1))
            self.top.removeItem(self.top.itemAt(0))
            self.header.addWidget(self.cover_status, 1)
            self.header.addWidget(self.window_buttons, 0, Qt.AlignTop)
            self.top.setStretchFactor(self.info_holder, 1)
            self.info_holder.setMinimumWidth(0)
            self.info_holder.setMaximumWidth(16777215)
        self.show_parts()
        self.progress_row.setVisible(self.info.get("length", 0) > 0)
        self.refresh_effects(force=True)
        self.window_buttons.show()
        self.update_album()
        self.cover.set_cover_size(self.cover.size_px)  # its margin differs between the two layouts
        self.apply_scale(self.fitting_scale(), force=True)
        QTimer.singleShot(0, self.fit_cover)

    # ---- painting ------------------------------------------------------------
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 0 if self.isMaximized() else self.px(16)
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        painter.setClipPath(path)
        # Solid when maximised, so the desktop doesn't show through; see-through as a small card.
        painter.fillRect(self.rect(), QColor(18, 18, 23, 255 if self.isMaximized() else 107))
        picture = self.cover.pixmap if self.placed == "overlay" else None
        if picture is not None and not picture.isNull():
            side = max(self.width(), self.height())
            painter.drawPixmap((self.width() - side) // 2, (self.height() - side) // 2, self.cover.scaled_pixmap(side))
            # Darker behind the controls, so they can be read on any picture.
            start = max(0.05, self.title.mapTo(self, QPoint(0, 0)).y() / max(1, self.height()))
            dark = QLinearGradient(0, 0, 0, self.height())
            for where, strength in ((0, 120), (min(0.12, start / 2), 0 if start > 0.35 else 90),
                                    (max(0.0, start - 0.12), 20 if start > 0.35 else 110), (start, 165), (1, 215)):
                dark.setColorAt(where, QColor(10, 10, 14, strength))
            painter.fillRect(self.rect(), dark)
        elif self.backdrop is not None:
            painter.setOpacity(0.5)
            fit = max(self.width() / self.backdrop.width(), self.height() / self.backdrop.height())
            w, h = self.backdrop.width() * fit, self.backdrop.height() * fit
            painter.drawImage(QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), self.backdrop)
            painter.setOpacity(1.0)
        shade = QLinearGradient(0, 0, 0, self.height())
        shade.setColorAt(0, QColor(13, 13, 18, 26))
        shade.setColorAt(1, QColor(13, 13, 18, 97))
        painter.fillRect(self.rect(), shade)
        painter.setClipping(False)
        painter.setPen(QColor(255, 255, 255, 36))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

    # ---- window behaviour ----------------------------------------------------
    def edges_at(self, pos):
        if self.isMaximized():
            return Qt.Edges()
        edges = Qt.Edges()
        if pos.x() < EDGE:
            edges |= Qt.LeftEdge
        elif pos.x() >= self.width() - EDGE:
            edges |= Qt.RightEdge
        if pos.y() < EDGE:
            edges |= Qt.TopEdge
        elif pos.y() >= self.height() - EDGE:
            edges |= Qt.BottomEdge
        return edges

    def on_cover(self, pos):
        if self.cover.isHidden():
            return False  # overlay: the picture is the background, so dragging it moves the card
        rect = self.cover.cover_rect().translated(self.cover.mapTo(self, QPoint(0, 0)))
        return rect.contains(pos)

    def cursor_for(self, edges):
        if edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            return Qt.SizeFDiagCursor
        if edges in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            return Qt.SizeBDiagCursor
        if edges in (Qt.LeftEdge, Qt.RightEdge):
            return Qt.SizeHorCursor
        if edges in (Qt.TopEdge, Qt.BottomEdge):
            return Qt.SizeVerCursor
        return None

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.cover_drag:
            start, start_size, room = self.cover_drag
            delta = event.globalPosition().toPoint() - start
            wanted = start_size + (max if delta.x() + delta.y() > 0 else min)(delta.x(), delta.y())
            if not self.side:
                size = max(self.px(LEAST_COVER), min(room, wanted))
                self.set_card_cover((size * 1.07 + 5) / (self.height() - 2 * self.px(16)))
                return
            size = int(max(self.px(ART_SIZE), min(room, wanted)))
            self.cover_share = size / room
            self.cover.set_cover_size(size)
            return
        cursor = self.cursor_for(self.edges_at(pos))
        if cursor is None and self.on_cover(pos):
            cursor = Qt.SizeFDiagCursor
        if cursor is None:
            self.unsetCursor()
        else:
            self.setCursor(cursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position().toPoint()
        handle = self.windowHandle()
        if self.isMaximized() and self.on_cover(pos):
            self.cover_drag = (event.globalPosition().toPoint(), self.cover.size_px, self.cover_room())
            return
        edges = self.edges_at(pos)
        if not edges and self.placed == "beside" and self.on_cover(pos):  # changes just the picture
            self.cover_drag = (event.globalPosition().toPoint(), self.cover.size_px,
                               int((self.height() - 2 * self.px(16) - 4) / 1.07))
            return
        if not edges and self.on_cover(pos):
            edges = Qt.RightEdge | Qt.BottomEdge  # dragging the cover grows the card, and the cover with it
        if edges:
            handle.startSystemResize(edges)
        elif not self.isMaximized():
            handle.startSystemMove()

    def mouseReleaseEvent(self, event):
        if self.cover_drag and event.button() == Qt.LeftButton:
            self.cover_drag = None
            if self.side:
                self.settings.setValue("cover_share", self.cover_share)
            else:
                self.settings.setValue("card_cover", self.card_cover)
                self.keep_on_screen()  # (and remember the new size)
                self.fit_cover()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and not self.on_cover(event.position().toPoint()):
            self.toggle_maximize()

    def toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def set_topmost(self, on):
        if sys.platform == "win32":
            import ctypes
            flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
            ctypes.windll.user32.SetWindowPos(int(self.winId()), -1 if on else -2, 0, 0, 0, 0, flags)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.WindowStateChange:
            maximized = self.isMaximized()
            self.max_button.setText(GLYPH["restore" if maximized else "max"])
            self.max_button.setToolTip("Restore" if maximized else "Maximise")
            self.set_side_layout(maximized)
            if not maximized and not self.isMinimized() and (self.new_size or self.placed != self.placement()):
                self.place(self.placement())
                if self.new_size:
                    self.new_size = False
                    QTimer.singleShot(0, self.use_smallest)
            self.set_topmost(not maximized)
            self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.set_topmost(not self.isMaximized())

    def moveEvent(self, event):
        super().moveEvent(event)
        self.save_geometry()

    def save_geometry(self):
        if self.isVisible() and not (self.isMaximized() or self.isMinimized()):
            g = self.geometry()
            self.settings.setValue("geometry", [g.x(), g.y(), g.width(), g.height()])

    def restore_geometry(self):
        saved = self.settings.value("geometry")
        screen = QGuiApplication.primaryScreen().availableGeometry()
        x, y, w, h = screen.x() + MARGIN, screen.y() + MARGIN, self.base_width, self.base_height
        try:
            sx, sy, sw, sh = (int(v) for v in saved)
            if any(s.availableGeometry().intersects(QRect(sx, sy, max(sw, 80), max(sh, 80)))
                   for s in QGuiApplication.screens()):
                x, y = sx, sy
                if str(self.settings.value("card_layout")) == self.layout_name:
                    w, h = max(w, sw), max(h, sh)
                if (w, h) != (sw, sh):  # another shape than last time: don't let it hang off the screen
                    at = QGuiApplication.screenAt(QPoint(sx + sw // 2, sy + sh // 2)) or QGuiApplication.primaryScreen()
                    area = at.availableGeometry()
                    x = max(area.x(), min(x, area.right() + 1 - w))
                    y = max(area.y(), min(y, area.bottom() + 1 - h))
        except (TypeError, ValueError):
            pass
        self.settings.setValue("card_layout", self.layout_name)
        self.setGeometry(x, y, w, h)

    def present(self):
        self.refresh_effects()
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()

    def toggle_visible(self):
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self.present()

    def hideEvent(self, event):
        self.save_geometry()
        super().hideEvent(event)

    # ---- media state -----------------------------------------------------------
    def on_state(self, info):
        self.info = info
        title = info.get("title")
        self.title.set_full_text(title or "Nothing playing")
        self.artist.set_full_text(info.get("artist", ""))
        self.artist.setVisible(bool(info.get("artist")))
        self.update_album()
        playing = info.get("playing", False)
        self.play_button.setText(GLYPH["pause" if playing else "play"])
        self.prev_button.setEnabled(info.get("can_prev", True))
        self.next_button.setEnabled(info.get("can_next", True))
        length = info.get("length", 0)
        self.progress_row.setVisible(length > 0)
        self.seek.setEnabled(bool(info.get("can_seek")))
        if length > 0 and not self.seek.isSliderDown() and _now() > self.seek_guard_until:
            self.seek.blockSignals(True)
            self.seek.setRange(0, int(length))
            self.seek.setValue(int(info.get("position", 0)))
            self.seek.blockSignals(False)
            self.elapsed.setText(clock(info.get("position", 0)))
            self.total.setText(clock(length))
        for chip, key in ((self.shuffle, "shuffle"), (self.repeat, "repeat")):
            chip.setVisible(info.get(key) is not None)
            chip.blockSignals(True)
            chip.setChecked(bool(info.get(key)))
            chip.blockSignals(False)
        if tray:
            tray.setToolTip((title + " — " + info.get("artist", "")) if title else APP_NAME)
        self.guard.now_playing((title, info.get("artist")) if title else None)
        key = (title, info.get("artist"), playing)
        if title and key != self.last_key and not self.first_state and not self.isMinimized():
            self.present()
        if title:
            self.first_state = False
        self.last_key = key

    def update_album(self):
        album = self.info.get("album", "")
        self.album.set_full_text(album)
        self.album.setVisible(self.side and bool(album) and album != self.info.get("title"))

    def on_seek(self):
        self.seek_guard_until = _now() + 1.5
        self.media.command("seek", float(self.seek.value()))

    def reload_cover(self):
        self.reload_button.setChecked(True)  # lit until the picture is done
        self.media.reload_cover()

    def on_cover_note(self, text):
        picture = self.cover.pixmap
        if picture is None:
            self.cover_status.set_full_text(text if "still checking" in text else "")
        else:
            self.cover_status.set_full_text("%s  |  %d px" % (text, min(picture.width(), picture.height())))

    def on_cover_image(self, data):
        image = QImage.fromData(data) if data else QImage()
        image = trim_spotify(image, self.info.get("app"))
        if image.isNull():
            self.cover.pixmap, self.backdrop, self.accent = None, None, DEFAULT_ACCENT
        else:
            self.cover.pixmap = QPixmap.fromImage(image)
            # Shrinking to a few pixels and enlarging again gives a smooth blur.
            self.backdrop = image.scaled(5, 5, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).scaled(
                120, 120, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.accent = pick_accent(image)
        self.restyle()
        self.cover.update()
        self.update()

    # ---- volume --------------------------------------------------------------
    def sync_volume(self):
        if self.volume.isSliderDown():
            return
        # On a busy PC Windows may take a while to report the volume, or a headset may
        # connect later: each bar appears as soon as there is something to show.
        if self.meter.isHidden() and self.volume_ctl.peak() is not None:
            self.meter.show()
        value = self.volume_ctl.get()
        if value is None:
            return
        if self.volume_icon.isHidden():
            for widget in self.volume_widgets:
                widget.show()
        percent, muted = value
        self.syncing = True
        self.volume.setValue(percent)
        self.syncing = False
        self.show_volume(percent, muted)

    def show_volume(self, percent, muted=False):
        self.volume_label.setText(f"{percent}%")
        self.volume_icon.setText(GLYPH["mute" if muted or percent == 0 else "volume"])

    def on_volume_changed(self, percent):
        if not self.syncing:
            self.volume_ctl.set(percent)
            self.show_volume(percent)

    def step_volume(self, change):
        value = self.volume_ctl.get()
        if value is not None:
            self.volume_ctl.set(value[0] + change)
            self.sync_volume()

    def on_media_key(self):
        """A volume or skip key was pressed: this card takes the place of Windows' popup."""
        if not self.isMinimized():
            self.present()
        QTimer.singleShot(150, self.sync_volume)  # once Windows has changed the volume

    def update_meter(self):
        if self.meter.isVisible() and self.isVisible() and not self.isMinimized():
            self.meter.set_peak(self.volume_ctl.peak())

    # ---- sound extras ----------------------------------------------------------
    def refresh_effects(self, force=False):
        """Bass / treble / loudness / surround only work once Equalizer APO is installed;
        checked every few seconds, so they switch on by themselves after installing it."""
        available = self.effects.available()
        if available == self.effects_available and not force:
            return
        newly = available and self.effects_available is False
        changed = available != (self.effects_available is not False)
        self.effects_available = available
        self.show_parts()
        self.update_sound_chips()
        if changed:  # other controls are showing now, so the card needs another size
            self.update_base()
        if newly:
            self.save_effects()

    def save_effects(self):
        self.effects.bass, self.effects.treble = self.bass.value(), self.treble.value()
        self.effects.loudness = self.loudness.value()
        if not self.effects.apply() and self.effects.error and tray:
            tray.showMessage(APP_NAME, self.effects.error, QSystemTrayIcon.Warning)

    def pick_from(self, chip, labels, tips, current, choose, where=None, more=()):
        """A small drop-down menu under a chip, one tick for the current choice."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.setStyleSheet(
            "QMenu { background: rgb(32,32,38); color: white; border: 1px solid rgba(255,255,255,40);"
            " border-radius: 8px; padding: 4px; font-family: 'Segoe UI'; font-size: %dpt; }"
            "QMenu::item { padding: %dpx %dpx; border-radius: 5px; }"
            "QMenu::item:selected { background: rgba(255,255,255,30); }"
            % (round(9 * min(self.scale, 2.5)), self.px(6), self.px(18)))
        for key, text in labels:
            action = menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(key == current)
            action.setToolTip(tips.get(key, text))
            action.triggered.connect(lambda _checked=False, k=key: choose(k))
        if more:
            menu.addSeparator()
        for text, run, *ticked in more:  # (a third part makes it an on/off choice)
            action = menu.addAction(text)
            if ticked:
                action.setCheckable(True)
                action.setChecked(ticked[0])
            action.triggered.connect(lambda _checked=False, f=run: f())
        menu.exec(where or chip.mapToGlobal(QPoint(0, chip.height() + self.px(4))))
        self.update_sound_chips()  # (a chip that is a toggle flips when clicked; put it right)

    def update_sound_chips(self):
        mode, style = self.effects.mode, self.effects.style
        self.mode_chip.setText(("Surround: %s" % dict(MODE_LABELS)[mode] if mode != "off" else "Surround off")
                               + "  ▾")
        self.mode_chip.setChecked(mode != "off")
        self.mode_chip.setToolTip("Headphone surround mode. " + MODE_TIPS[mode])
        self.style_chip.setText("Tone: %s  ▾" % dict(STYLE_LABELS)[style])
        self.style_chip.setEnabled(mode != "off")
        self.style_chip.setToolTip(("Tone style while surround is on. " + STYLE_TIPS[style]) if mode != "off"
                                   else "Tone styles work while surround is on")
        self.leveler_chip.setChecked(self.effects.leveler)
        ready = self.effects.limiter_ready()
        self.leveler_chip.setEnabled(ready)
        if not ready:
            self.leveler_chip.setToolTip("Needs the LoudMax limiter in Equalizer APO's VSTPlugins folder")

    def set_mode(self, mode):
        self.effects.mode = mode
        self.update_sound_chips()
        self.save_effects()

    def set_style(self, style):
        self.effects.style = style
        self.update_sound_chips()
        self.save_effects()

    def on_leveler(self):
        self.effects.leveler = self.leveler_chip.isChecked()
        self.save_effects()

    def set_ceiling(self, db):
        """Drag handle on the level bar: the loudest the limiter lets the sound get."""
        if db != self.effects.ceiling:
            self.effects.ceiling = db
            self.show_guard()
            self.meter.refresh_tip()
            self.meter.update()
            self.effects_timer.start()

    def check_guard(self):
        """Click protection: turns the playing song down (or back up) when it asks for that."""
        self.guard.start()
        ease = self.guard.decide(_now())
        if ease != self.effects.ease:
            self.effects.ease = ease
            self.meter.refresh_tip()
            self.meter.update()
        self.guard.fader.set(ease)
        self.guard.fader.save()
        if self.guard.fader.problem and not self.guard.problem:
            self.guard.problem, self.guard.on = self.guard.fader.problem, False
        self.show_guard()

    def show_guard(self):
        """The Auto button, and beside it what the click protection is doing now."""
        guard, effects = self.guard, self.effects
        yours = "%g dB" % effects.ceiling
        if guard.problem:
            text, short = "Can't listen on this PC", "Not on this PC"
        elif not guard.on:
            text, short = "Off: only your limit, " + yours if effects.limiter_ready() else "Off", "Off"
        elif not effects.ease:
            text, short = "Listening: your limit is fine, " + yours if effects.limiter_ready() else "Listening: all fine", "Listening"
        elif effects.limiter_ready():
            short = "App: %.1f dB" % -effects.ease
            text = short + " now. Your limit %s" % yours
        else:
            text = short = "App: %.1f dB now" % -effects.ease
        text, short = text.replace("-", "\u2212"), short.replace("-", "\u2212")
        self.guard_status.setToolTip(text)
        if self.guard_status.fontMetrics().horizontalAdvance(text) > self.guard_status.width():
            text = short  # (little room in the strip layout)
        if text != self.guard_status.text():
            self.guard_status.setText(text)
        self.guard_chip.setChecked(guard.on)
        self.guard_chip.setEnabled(not guard.problem)

    def set_guard(self, on):
        self.settings.setValue("click_guard", on)
        self.guard.on, self.guard.problem, self.guard.fader.problem = on, "", ""
        self.check_guard()

    def guard_text(self):
        if self.guard.problem:
            return "Click protection (%s)" % self.guard.problem
        return "Click protection" + (": %g dB down now" % self.effects.ease if self.effects.ease else "")

    def on_keep_awake(self):
        on = self.awake.isChecked()
        self.settings.setValue("keep_awake", on)
        self.keep_awake_tone.set_on(on)

    def on_headset_clicks(self, count):
        """Does what is picked for this many presses in the headset button window."""
        action = press_action(self.settings, count)
        step = number(self.settings, "headset_volume_step", HEADSET_STEPS, VOLUME_STEP)
        if action in ("play", "next", "last"):
            self.media.command({"play": "toggle"}.get(action, action))
        elif action in ("restart", "forward", "back"):
            if self.info.get("can_seek"):
                at, length = self.info.get("position", 0), self.info.get("length", 0)
                at = {"restart": 0, "forward": at + 10, "back": at - 10}[action]
                if action == "forward" and at >= length:
                    self.media.command("next")
                else:
                    self.media.command("seek", float(max(0, at)))
        elif action in ("volume_up", "volume_down"):
            self.step_volume(step if action == "volume_up" else -step)
        elif action == "mute":
            value = self.volume_ctl.get()
            if value is not None:
                self.volume_ctl.mute(not value[1])
                self.sync_volume()
        elif action in ("shuffle", "repeat"):
            if self.info.get(action) is not None:  # (the player may not have it)
                self.media.command(action, not self.info[action])
        elif action == "card":
            self.toggle_visible()
        elif action == "awake":
            self.awake.setChecked(not self.awake.isChecked())
            self.on_keep_awake()
        elif action == "guard" and self.effects.available():
            self.set_guard(not self.guard.on)


def _now():
    import time
    return time.monotonic()


def pick_accent(image):
    """A bright, colourful tone taken from the cover, for sliders and buttons."""
    small = image.scaled(16, 16, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    scored = []
    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            rgb = (c.redF(), c.greenF(), c.blueF())
            _h, sat, val = colorsys.rgb_to_hsv(*rgb)
            scored.append((sat * val * (1 if val > 0.3 else 0.3), rgb))
    scored.sort(reverse=True)
    top = scored[:10]
    if not top or top[0][0] < 0.12:
        return DEFAULT_ACCENT if not top or top[0][0] < 0.04 else (0.92, 0.92, 0.95)
    hue, sat, _val = colorsys.rgb_to_hsv(*(sum(c[1][k] for c in top) / len(top) for k in range(3)))
    return colorsys.hsv_to_rgb(hue, min(0.70, max(0.45, sat)), 0.95)


def tray_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = QFont(ICON_FONT)
    font.setPixelSize(48)
    painter.setFont(font)
    painter.setPen(QColor("white"))
    painter.drawText(pixmap.rect(), Qt.AlignCenter, GLYPH["headphones"])
    painter.end()
    return QIcon(pixmap)


tray = None
only_copy_mark = None


def only_copy(name, seconds=45):
    """False when another copy is already starting up (it may take a while on a busy PC,
    before it can be reached): waits until that one can be asked to show its card."""
    global only_copy_mark
    if sys.platform != "win32":
        return True
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    only_copy_mark = kernel32.CreateMutexW(None, False, "Local\\" + name)
    if not only_copy_mark:
        return True
    until = _now() + seconds
    while kernel32.WaitForSingleObject(only_copy_mark, 0) not in (0, 0x80):  # ours, or left by a crashed copy
        socket = QLocalSocket()
        socket.connectToServer(name)
        if socket.waitForConnected(500):
            socket.write(b"show")
            socket.waitForBytesWritten(2000)
            socket.disconnectFromServer()
            return False
        if _now() > until:
            log("another copy is starting but can't be reached; not starting a second one")
            return False
        time.sleep(0.25)
    return True


def main():
    global tray, match_limit
    if sys.platform == "win32":
        try:  # own taskbar icon/group instead of Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NowPlayingFlyout")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    # One copy at a time: starting it again just shows the card ("--quit" closes it).
    server_name = "NowPlayingFlyout-" + os.environ.get("USERNAME", os.environ.get("USER", "user"))
    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if socket.waitForConnected(3000):
        socket.write(b"quit" if "--quit" in sys.argv else b"show")
        socket.flush()
        socket.waitForBytesWritten(2000)
        socket.disconnectFromServer()
        return 0
    if "--quit" in sys.argv:
        return 0  # nothing running
    if socket.error() not in (QLocalSocket.LocalSocketError.ServerNotFoundError,
                              QLocalSocket.LocalSocketError.ConnectionRefusedError):
        # A copy is running but didn't answer in time: never start a second one.
        log("another copy is running but busy (%s); not starting a second one" % socket.errorString())
        return 0
    if not only_copy(server_name):
        return 0
    QLocalServer.removeServer(server_name)  # clears what a crashed copy may have left behind
    server = QLocalServer()
    server.listen(server_name)
    log("started, process", os.getpid())

    media = DemoMedia() if DEMO else Media()
    settings = QSettings("NowPlayingFlyout", "Flyout")
    keep_awake = KeepAwake()
    flyout = Flyout(media, AudioWatcher(), settings, Effects(settings), keep_awake)
    media.hd_covers = flag(settings, "hd_covers", True) and not DEMO
    match_limit = int(settings.value("match_limit", match_limit))
    headset = HeadsetButton(flag(settings, "headset_clicks", True))
    headset.set_up(settings)
    headset.clicks.connect(flyout.on_headset_clicks)
    headset_window = HeadsetWindow(settings, headset)
    flyout.open_headset = headset_window.open
    # The launcher can change these settings too, while the app is open.
    headset_timer = QTimer(app, interval=2000, timeout=lambda: headset.set_up(settings))
    headset_timer.start()
    windows_flyout = WindowsFlyout(flag(settings, "hide_windows_flyout", True))
    headset.other_key.connect(lambda: flyout.on_media_key() if windows_flyout.enabled else None)
    icon = tray_icon()
    flyout.setWindowIcon(icon)
    app.setWindowIcon(icon)

    def on_connection():
        client = server.nextPendingConnection()

        def on_message():
            if b"quit" in bytes(client.readAll()):
                log("asked to quit (update or uninstall)")
                app.quit()
            else:
                flyout.present()
        client.readyRead.connect(on_message)
    server.newConnection.connect(on_connection)

    def on_quit():
        media.stopping = True
        keep_awake.set_on(False)
        windows_flyout.restore()
        flyout.guard.fader.close()  # every program back to its own volume
        if tray:
            tray.hide()  # take the icon away properly, so no ghost is left in the tray
        server.close()
    app.aboutToQuit.connect(on_quit)

    if QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(icon)
        tray.setToolTip(APP_NAME)
        menu = QMenu()
        show_action = QAction("Show / hide now playing", menu)
        show_action.triggered.connect(flyout.toggle_visible)
        clicks_action = QAction("Headset button...", menu)
        clicks_action.triggered.connect(lambda: headset_window.open())
        covers_action = QAction("Sharp covers (looks up album art on Apple, Deezer, MusicBrainz and YouTube)", menu, checkable=True)
        covers_action.setChecked(media.hd_covers)

        def set_covers(on):
            media.hd_covers = on
            settings.setValue("hd_covers", on)
        covers_action.toggled.connect(set_covers)
        native_action = QAction("Use this card instead of Windows' own volume / media popup", menu, checkable=True)
        native_action.setChecked(windows_flyout.enabled)

        def set_native(on):
            windows_flyout.set_enabled(on)
            settings.setValue("hide_windows_flyout", on)
        native_action.toggled.connect(set_native)
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(app.quit)
        menu.addAction(show_action)
        menu.addAction(clicks_action)
        menu.addAction(covers_action)
        check_menu = menu.addMenu("Cover check strictness")
        group = QActionGroup(check_menu)

        def set_limit(limit):
            global match_limit
            match_limit = limit
            settings.setValue("match_limit", limit)
            if isinstance(media, Media):
                media.hd_cache.clear()
                media.art_key = None  # look the current song up again straight away
        for name, limit in MATCH_LEVELS:
            action = check_menu.addAction(name)
            action.setCheckable(True)
            action.setActionGroup(group)
            action.setChecked(limit == match_limit)
            action.triggered.connect(lambda _on, value=limit: set_limit(value))
        layout_menu = menu.addMenu("Layout (or right-click the card)")
        layout_group = QActionGroup(layout_menu)
        for key, text in LAYOUTS:
            action = layout_menu.addAction(text)
            action.setCheckable(True)
            action.setActionGroup(layout_group)
            action.setData(key)
            action.triggered.connect(lambda _on, value=key: (flyout.set_layout(value), flyout.present()))

        def tick_layout():
            for action in layout_menu.actions():
                action.setChecked(action.data() == flyout.layout_name)
        layout_menu.aboutToShow.connect(tick_layout)
        menu.addAction(native_action)
        guard_action = QAction("Click protection", menu, checkable=True)
        guard_action.setToolTip("Turns a song down by itself when your bass and treble would push it over the top")
        guard_action.triggered.connect(flyout.set_guard)

        def show_guard():
            guard_action.setVisible(flyout.effects.available())
            guard_action.setChecked(flyout.guard.on)
            guard_action.setText(flyout.guard_text())
        menu.aboutToShow.connect(show_guard)
        menu.addAction(guard_action)
        notice_action = QAction("Tell me when there is a new version", menu, checkable=True)
        notice_action.triggered.connect(lambda on: settings.setValue("update_notice", on))
        menu.aboutToShow.connect(lambda: notice_action.setChecked(flag(settings, "update_notice", True)))
        menu.addAction(notice_action)
        menu.addSeparator()
        # The date of this file, written the same way as in the Music Flyout Launcher.
        built = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.abspath(__file__)))
        version_action = QAction("Version: %d %s" % (built.day, built.strftime("%b %Y, %H:%M")), menu)
        version_action.setEnabled(False)
        menu.addAction(version_action)
        menu.addAction(quit_action)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: flyout.toggle_visible()
                               if reason == QSystemTrayIcon.Trigger else None)
        tray.show()
        if not DEMO:
            notice = UpdateNotice(settings, tray)  # (kept in a variable, so it stays alive)

    if "--background" not in sys.argv:
        flyout.present()
    log("card ready after %.1f s" % (_now() - STARTED))

    def beat():  # the freeze detector watches this (see watch_for_freezes)
        global heartbeat
        heartbeat = _now()
    beat()
    beat_timer = QTimer(app, interval=1000, timeout=beat)
    beat_timer.start()
    code = app.exec()
    log("closed normally, exit code", code)
    return code


class UpdateNotice(QObject):
    """Now and then looks on GitHub for a newer version, and tells about each one once.
    Installing it is up to the launcher. "update_notice" turns this off (menu or launcher)."""
    found = Signal(dict)

    def __init__(self, settings, tray, url=UPDATE_URL, app_file=None):
        super().__init__()
        self.settings, self.tray, self.url = settings, tray, url
        self.app_file = app_file or os.path.abspath(__file__)
        self.told = False  # the last message was about an update, so clicking it opens the launcher
        self.found.connect(self.tell)
        tray.messageClicked.connect(self.open_launcher)
        self.timer = QTimer(self, interval=UPDATE_CHECK_MS, timeout=self.check)
        QTimer.singleShot(UPDATE_FIRST_CHECK_MS, self.check)
        self.timer.start()

    def enabled(self):
        return flag(self.settings, "update_notice", True)

    def check(self):
        if self.enabled():
            threading.Thread(target=self.look, name="update-check", daemon=True).start()

    def look(self):
        import hashlib
        import json
        import urllib.request
        try:
            request = urllib.request.Request(self.url, headers={"User-Agent": "NowPlayingFlyout"})
            with urllib.request.urlopen(request, timeout=20) as response:
                info = json.loads(response.read(100_000).decode("utf-8"))
            with open(self.app_file, "rb") as f:
                mine = hashlib.sha256(f.read()).hexdigest().upper()
            built = datetime.datetime.strptime(info["built"], "%Y-%m-%d %H:%M:%S")
            here = datetime.datetime.fromtimestamp(os.path.getmtime(self.app_file))
            if info["appSha256"] != mine and built > here:
                self.found.emit(info)
        except Exception as error:  # offline, most likely; it tries again later
            log("could not look for updates:", type(error).__name__, error)

    def tell(self, info):
        if not self.enabled() or str(self.settings.value("update_told")) == info["tag"]:
            return
        self.settings.setValue("update_told", info["tag"])
        self.told = True
        how = "Click here to open the launcher." if os.path.exists(LAUNCHER) else "Open the Music Flyout Launcher to get it."
        self.tray.showMessage("New Music Flyout version", (str(info.get("news", ""))[:120] + "\n" + how).strip(),
                              QSystemTrayIcon.Information)

    def open_launcher(self):
        if self.told and os.path.exists(LAUNCHER):
            os.startfile(LAUNCHER)
        self.told = False


def record_problems():
    """Write down why the app stops, should it ever do so unexpectedly: errors in
    any thread, and low-level crashes (with what every thread was doing)."""
    import faulthandler
    global crash_file
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        crash_file = open(os.path.join(LOG_DIR, "crash.txt"), "a", encoding="utf-8")
        faulthandler.enable(crash_file, all_threads=True)
    except OSError:
        pass
    sys.excepthook = lambda kind, error, tb: log("error:", "".join(traceback.format_exception(kind, error, tb)))
    threading.excepthook = lambda args: log("error in thread", args.thread.name, ":", "".join(
        traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
    threading.Thread(target=watch_for_freezes, name="freeze-watch", daemon=True).start()


heartbeat = None  # last time the card's own thread checked in (see main)


def watch_for_freezes():
    """If the card stops responding for 10 s, write down what every part of the
    app was doing at that moment (into crash.txt), so a freeze can be pinned down."""
    import faulthandler
    import time
    frozen_since = None
    while True:
        time.sleep(2)
        if heartbeat is None:
            continue
        stalled = _now() - heartbeat
        if stalled > 10 and frozen_since is None:
            frozen_since = heartbeat
            log("the card stopped responding; what each part was doing is in crash.txt")
            if crash_file:
                crash_file.write("\n==== %s: card not responding for %d s ====\n"
                                 % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), stalled))
                crash_file.flush()
                faulthandler.dump_traceback(crash_file, all_threads=True)
                crash_file.flush()
        elif stalled < 3 and frozen_since is not None:
            log("the card is responding again (it was stuck for about %d s)" % (heartbeat - frozen_since))
            frozen_since = None


crash_file = None

if __name__ == "__main__":
    if "--quit" in sys.argv:
        # Only here to tell the running copy to close: never let this helper hang
        # (an installer or uninstaller waits for it).
        threading.Timer(8, lambda: os._exit(0)).start()
        try:
            code = main()
        except Exception:
            code = 1
        os._exit(code or 0)
    record_problems()
    try:
        sys.exit(main())
    except Exception:
        log("crashed:", traceback.format_exc())
        raise
