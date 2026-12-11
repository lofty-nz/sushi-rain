#!/usr/bin/env python3
"""Sushi Rain screensaver.

Runs in the background while you're logged in. When the computer has had no
mouse or keyboard for a few minutes (screensaver.json, default 5), Sushi Rain
fills every monitor: a full-screen Firefox kiosk window per screen (its own
profile, separate from your normal Firefox), your notes spread across the
screens and the time on your main screen. The moment you touch the mouse or
keyboard it closes again.

It starts over the desktop: a picture of each monitor is taken first, the page
shows it with the rain already falling over it, and only once the page has
painted (and warmed up) is the window switched on, all screens at once, so the
switch can't be seen. Then the black fades in over the desktop picture inside the
page itself (smooth, on the graphics card), not by fading the window. Each window
is made invisible the moment it is created, so nothing flashes up first; if the
picture can't be taken it falls back to fading the window (opacity, which
Cinnamon's compositor honours). Press P while it's showing to lock it: then only the
password set in the Esc menu closes it (or "Always ask for the password").
The lock is a deterrent, not real security: Alt+Tab and friends still work,
and if someone closes a window while it's locked it is opened again.

It stays out of the way:
  - not while a video or game keeps the screen awake (the session's "idle inhibit"),
  - not while the window in front is full screen,
  - and it steps aside for the real lock screen: Cinnamon still locks exactly as before.

On/off, minutes, fade, password and "Try it now" are in Sushi Rain's Esc menu (stored in
screensaver.json through server.py).

    screensaver.py               watch (the background service runs this)
    screensaver.py --dry-run [--minutes 0.1]   only log what it would do
    screensaver.py --now [--for 8]   show it right away, close after N seconds or on input
"""
import argparse
import ctypes
import ctypes.util
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

import gi
gi.require_version('Gdk', '3.0')
gi.require_version('Gtk', '3.0')
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

try:
    from Xlib import X, Xatom, display as xdisplay
except ImportError:   # no fading without python3-xlib: the rain just appears, as before
    X = None

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, 'screensaver.json')
PORT = int(os.environ.get('SUSHI_RAIN_PORT', '8777'))
BASE = 'http://127.0.0.1:%d' % PORT
# this visit only: a bit bigger text, and 30 frames a second is plenty for rain
URL = BASE + '/?screensaver=1&fontSize=24&fps=30' + os.environ.get('SUSHI_RAIN_SAVER_EXTRA', '')
PROFILE = os.path.expanduser('~/.local/share/sushi-rain/firefox-screensaver')
DEFAULTS = {'enabled': True, 'minutes': 5, 'fade': 1, 'hold': 5, 'letters': 0.8, 'lockAlways': False, 'pw': None,
            'preview': 0, 'compose': 0, 'wake': 0, 'lockedAt': 0, 'unlock': 0}
TICK_MS = 250            # how often to look at the idle time
GRACE = 2.0              # seconds after showing in which input is ignored (Firefox starting, the "Try it now" click)
HIDE_DELAY = 0.6         # seconds to wait before waking, so a note being typed can say so first
RECHECK = 10             # seconds between checks while something keeps the screen awake
FADE_FPS = 40            # opacity steps a second while fading in
READY_WAIT = 6.0         # seconds to wait for the pages to paint before showing them anyway
DESK_DIR = os.path.join(os.environ.get('XDG_RUNTIME_DIR') or '/run/user/%d' % os.getuid(), 'sushi-rain')
PREFS = '''// Sushi Rain screensaver profile (rewritten by screensaver.py): no first-run pages,
// no restore prompts, no sound, no "press Esc to leave full screen" notice.
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("startup.homepage_welcome_url", "");
user_pref("startup.homepage_welcome_url.additional", "");
user_pref("browser.aboutwelcome.enabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.policy.firstRunURL", "");
user_pref("toolkit.telemetry.reportingpolicy.firstRun", false);
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("toolkit.startup.max_resumed_crashes", -1);
user_pref("browser.tabs.warnOnClose", false);
user_pref("browser.warnOnQuit", false);
user_pref("full-screen-api.warning.timeout", 0);
user_pref("full-screen-api.transition-duration.enter", "0 0");
user_pref("full-screen-api.transition-duration.leave", "0 0");
user_pref("browser.startup.page", 0);
user_pref("extensions.pocket.enabled", false);
user_pref("browser.translations.automaticallyPopup", false);
user_pref("media.autoplay.default", 5);
user_pref("gfx.canvas.accelerated", true);
user_pref("gfx.webrender.all", true);
user_pref("layers.acceleration.force-enabled", true);
'''


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


class XIdle:
    """Milliseconds since the last key press or mouse move (X11 screensaver extension)."""
    class Info(ctypes.Structure):
        _fields_ = [('window', ctypes.c_ulong), ('state', ctypes.c_int), ('kind', ctypes.c_int),
                    ('til_or_since', ctypes.c_ulong), ('idle', ctypes.c_ulong), ('eventMask', ctypes.c_ulong)]

    def __init__(self):
        x11 = ctypes.cdll.LoadLibrary(ctypes.util.find_library('X11'))
        self.xss = ctypes.cdll.LoadLibrary(ctypes.util.find_library('Xss'))
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XDefaultRootWindow.restype = ctypes.c_ulong
        x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(self.Info)
        self.xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(self.Info)]
        self.dpy = x11.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError('cannot open the X display (DISPLAY=%s)' % os.environ.get('DISPLAY'))
        self.root = x11.XDefaultRootWindow(self.dpy)
        self.info = self.xss.XScreenSaverAllocInfo()

    def ms(self):
        self.xss.XScreenSaverQueryInfo(self.dpy, self.root, self.info)
        return int(self.info.contents.idle)


def dbus_bool(bus, name, path, iface, method, args=None):
    try:
        r = bus.call_sync(name, path, iface, method, args, None, Gio.DBusCallFlags.NONE, 800, None)
        return bool(r.unpack()[0])
    except GLib.Error:
        return False


def inhibited(bus):   # a video player or game asked the session not to go idle
    return dbus_bool(bus, 'org.gnome.SessionManager', '/org/gnome/SessionManager', 'org.gnome.SessionManager',
                     'IsInhibited', GLib.Variant('(u)', (8,)))


def locked_screen(bus):   # Cinnamon's own screensaver / lock screen is up
    return dbus_bool(bus, 'org.cinnamon.ScreenSaver', '/org/cinnamon/ScreenSaver', 'org.cinnamon.ScreenSaver', 'GetActive')


def run(args, timeout=2):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def fullscreen_in_front():
    try:
        wid = run(['xprop', '-root', '_NET_ACTIVE_WINDOW']).strip().split()[-1]
        if not wid.startswith('0x') or int(wid, 16) == 0:
            return False
        return '_NET_WM_STATE_FULLSCREEN' in run(['xprop', '-id', wid, '_NET_WM_STATE'])
    except (ValueError, IndexError):
        return False


def server_up():
    try:
        with urllib.request.urlopen(BASE + '/api/ping', timeout=1) as r:
            return r.status == 200
    except OSError:
        return False


def monitors():
    """[(x, y, w, h, primary)] left to right."""
    disp = Gdk.Display.get_default()
    out = []
    for i in range(disp.get_n_monitors()):
        m = disp.get_monitor(i)
        g = m.get_geometry()
        out.append((g.x, g.y, g.width, g.height, bool(m.is_primary())))
    return sorted(out)


class Config:
    def __init__(self):
        self.mtime, self.cfg = None, dict(DEFAULTS)

    def get(self):
        try:
            m = os.stat(CONFIG).st_mtime_ns
        except FileNotFoundError:
            return self.cfg
        if m != self.mtime:
            self.mtime = m
            try:
                with open(CONFIG, encoding='utf-8') as f:
                    got = json.load(f)
                cfg = dict(DEFAULTS)
                if isinstance(got, dict):
                    cfg.update({k: got[k] for k in DEFAULTS if k in got})
                self.cfg = cfg
            except (OSError, ValueError):
                pass
        return self.cfg


class Opacity:
    """How see-through a window is (_NET_WM_WINDOW_OPACITY, honoured by Cinnamon's compositor).

    While catching, every new top-level window is made invisible the moment it is
    created, before it reaches the screen, so Firefox can't flash up before the fade.
    """
    def __init__(self):
        self.d = None
        if X is None:
            return
        try:
            self.d = xdisplay.Display()
        except Exception as e:   # noqa: BLE001 - no X connection: no fading
            log('no fading:', repr(e))
            return
        self.d.set_error_handler(lambda *a: None)   # a window that's already gone is fine
        self.root = self.d.screen().root
        self.atom = self.d.intern_atom('_NET_WM_WINDOW_OPACITY')
        self.catching = False
        self.caught = set()
        GLib.io_add_watch(self.d.fileno(), GLib.IO_IN, lambda *a: self.events() or True)

    def events(self):
        if not self.d:
            return
        while self.d.pending_events():
            ev = self.d.next_event()
            if ev.type == X.CreateNotify and self.catching and not ev.override:
                self.set(ev.window.id, 0)
                self.caught.add(ev.window.id)

    def catch(self, on):
        if not self.d or on == self.catching:
            return
        self.catching = on
        self.root.change_attributes(event_mask=X.SubstructureNotifyMask if on else 0)
        self.d.flush()

    def release(self, ours):
        """Stop catching; caught windows of other programs (not in the PIDs `ours`) get their opacity back."""
        if not self.d:
            return
        self.catch(False)
        self.events()
        for wid in self.caught:
            if self.pid(wid) not in ours:
                self.clear(wid)
        self.caught = set()

    def pid(self, wid):
        try:
            p = self.d.create_resource_object('window', wid).get_full_property(
                self.d.intern_atom('_NET_WM_PID'), Xatom.CARDINAL)
            return int(p.value[0]) if p and len(p.value) else None
        except Exception:   # noqa: BLE001 - the window has gone
            return None

    def set(self, wid, a):
        if not self.d:
            return
        w = self.d.create_resource_object('window', wid)
        w.change_property(self.atom, Xatom.CARDINAL, 32, [int(0xffffffff * min(1.0, max(0.0, a)))])
        self.d.flush()

    def clear(self, wid):
        if not self.d:
            return
        self.d.create_resource_object('window', wid).delete_property(self.atom)
        self.d.flush()


def grab_desktop(mons):
    """A JPEG of each monitor in DESK_DIR (served to the page by server.py, deleted within seconds). True if all worked."""
    try:
        os.makedirs(DESK_DIR, mode=0o700, exist_ok=True)
        os.chmod(DESK_DIR, 0o700)
        root = Gdk.get_default_root_window()
        for i, (x, y, w, h, _) in enumerate(mons):
            pb = Gdk.pixbuf_get_from_window(root, x, y, w, h)
            if pb is None:
                raise OSError('no picture of monitor %d' % i)
            tmp = os.path.join(DESK_DIR, 'desktop-%d.tmp' % i)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.close(fd)
            pb.savev(tmp, 'jpeg', ['quality'], ['90'])
            os.replace(tmp, os.path.join(DESK_DIR, 'desktop-%d.jpg' % i))
        return True
    except Exception as e:   # noqa: BLE001 - no picture: fade the windows in instead
        log('no desktop picture:', repr(e))
        drop_desktop()
        return False


def drop_desktop():
    try:
        for f in os.listdir(DESK_DIR):
            if f.startswith('desktop-'):
                os.remove(os.path.join(DESK_DIR, f))
    except OSError:
        pass


def tell_server(body):
    try:
        req = urllib.request.Request(BASE + '/api/screensaver', data=json.dumps(body).encode(), method='PUT',
                                     headers={'Content-Type': 'application/json'})
        urllib.request.urlopen(req, timeout=1).read()
    except Exception as e:   # noqa: BLE001 - the pages start their fade on their own after a while
        log('server:', repr(e))


class Rain:
    """The Firefox kiosk windows, one per monitor, faded in over the desktop."""
    def __init__(self):
        self.proc = None
        self.pending = {}    # monitor index -> geometry, windows not placed yet
        self.later = []      # (index, url) to open once Firefox is up
        self.urls = []
        self.mons = []
        self.main = 0
        self.wins = {}       # monitor index -> X window id
        self.fade_at = {}    # monitor index -> when its fade starts
        self.fade = 3.0
        self.released = False
        self.fading = False
        self.t0 = 0.0
        self.desk = False
        self.first_urls = []
        self.placed_at = 0.0
        self.op = Opacity()

    def start(self, fade=3.0, hold=0.0, letters=0.8):
        os.makedirs(PROFILE, exist_ok=True)
        with open(os.path.join(PROFILE, 'user.js'), 'w', encoding='utf-8') as f:
            f.write(PREFS)
        self.mons = monitors()
        n = len(self.mons)
        self.main = next((i for i, m in enumerate(self.mons) if m[4]), n // 2)   # the clock goes on the main screen
        self.urls = [URL + '&part=%d&parts=%d&ssid=%d&clock=%d' % (i, n, i, 1 if i == self.main else 0) for i in range(n)]
        self.wins, self.fade_at, self.released = {}, {}, False
        self.fade = max(0.0, float(fade or 0))
        # the rain starts over a picture of the desktop and the black fades in inside the page
        self.desk = bool(self.op.d and grab_desktop(self.mons))
        if self.desk:
            tok = '%x' % int(time.time() * 1000)
            self.first_urls = [u + '&desk=%s&fadein=%g&hold=%g&letters=%g' % (tok, self.fade, float(hold or 0), float(letters or 0))
                               for u in self.urls]
        else:
            self.first_urls = list(self.urls)
        self.launch(range(n))

    def launch(self, which):
        """Open the windows for these monitors (all at the start, or ones that were closed)."""
        which = list(which)
        if not which:
            return
        self.op.catch(True)   # invisible from birth
        self.t0 = time.time()
        urls = self.urls if self.released else self.first_urls   # a window opened again: no desktop picture
        for i in which:
            self.pending[i] = self.mons[i]
            self.wins.pop(i, None)
            self.fade_at.pop(i, None)
        if not self.family():   # Firefox isn't running: start it with one window, the rest once it's up
            first = which[0]
            self.proc = subprocess.Popen(['firefox', '--new-instance', '--profile', PROFILE, '--kiosk', urls[first]],
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         start_new_session=True)
            self.later = [(i, urls[i]) for i in which[1:]]
        else:
            for i in which:
                self.open_window(urls[i])
        GLib.timeout_add(150, self.arrange)

    @staticmethod
    def open_window(url):
        subprocess.Popen(['firefox', '--profile', PROFILE, '--new-window', url],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    @staticmethod
    def titles():
        out = {}
        for line in run(['wmctrl', '-l']).splitlines():
            parts = line.split(None, 3)
            if len(parts) == 4:
                out[parts[0]] = parts[3]
        return out

    def arrange(self):
        """Put each window on its monitor as it appears; open the others once Firefox is up."""
        if not self.proc or not self.pending:
            return False
        self.op.events()
        titles = self.titles()
        for i, (x, y, w, h, _) in list(self.pending.items()):
            wid = next((k for k, t in titles.items() if 'Sushi Rain screensaver %d' % i in t), None)
            if not wid:
                continue
            for args in (['-b', 'remove,fullscreen'], ['-e', '0,%d,%d,%d,%d' % (x, y, w, h)], ['-b', 'add,fullscreen,above']):
                run(['wmctrl', '-i', '-r', wid] + args)
            del self.pending[i]
            self.wins[i] = int(wid, 16)
            if self.released:   # a window opened again while locked: show it straight away
                self.fade_at[i] = time.time() + 0.3
                run(['wmctrl', '-i', '-a', wid])
                self.kick()
            if self.later:
                for _, u in self.later:
                    self.open_window(u)
                self.later = []
        if time.time() - self.t0 > 20:
            log('gave up placing windows:', sorted(self.pending))
            self.pending = {}
        if not self.pending:
            if not self.released:
                self.released = True
                main = self.wins.get(self.main)
                if main:   # the keyboard goes to the main screen (the clock, notes, the password)
                    run(['wmctrl', '-i', '-a', '0x%08x' % main])
                if self.desk:   # wait until every page has painted the desktop picture, then switch them all on
                    self.placed_at = time.time()
                    GLib.timeout_add(40, self.reveal)
                else:
                    start = time.time() + 0.35   # let the pages paint first
                    for i in self.wins:
                        self.fade_at[i] = start
                    self.kick()
            self.op.release(self.family())
        return bool(self.pending)

    def reveal(self):
        """Each page puts "ready" in its title once the desktop picture and the rain are painted and
        running smoothly. Then all windows are switched fully on at once (they look just like the
        desktop, so nothing seems to happen) and the pages start fading the black in."""
        if not self.proc or not self.desk:
            return False
        titles = self.titles()
        state = {}
        for i, wid in self.wins.items():
            t = titles.get('0x%08x' % wid, '')
            state[i] = 'fade' if 'nodesk' in t else ('ready' if 'ready' in t else 'wait')
        late = time.time() - self.placed_at > READY_WAIT
        if not late and any(v == 'wait' for v in state.values()):
            return True
        for i, wid in self.wins.items():
            if state[i] == 'ready':
                self.op.set(wid, 1.0)
            else:   # no picture on that page (or it never said so): fade that window in the old way
                self.fade_at[i] = time.time()
        self.desk = False
        if self.fade_at:
            self.kick()
        tell_server({'revealed': True})
        GLib.timeout_add(1500, lambda: drop_desktop() or False)   # the pages have it by now
        if late:
            log('pages not ready in time:', state)
        return False

    def kick(self):
        if not self.fading:
            self.fading = True
            GLib.timeout_add(int(1000 / FADE_FPS), self.fade_step)

    def fade_step(self):
        if not self.proc:
            self.fading = False
            return False
        now, busy = time.time(), False
        for i, t in list(self.fade_at.items()):
            wid = self.wins.get(i)
            if not wid:
                continue
            if now < t:
                busy = True
                continue
            x = 1.0 if self.fade <= 0 else min(1.0, (now - t) / self.fade)
            self.op.set(wid, x * x * (3 - 2 * x))   # eased
            if x >= 1.0:
                del self.fade_at[i]
            else:
                busy = True
        self.fading = busy
        return busy

    def missing(self):
        """Monitors whose window has been closed (Alt+F4, Ctrl+W, Ctrl+Q...)."""
        if not self.proc or self.pending or not self.released:
            return []
        have = {int(k, 16) for k in self.titles()}
        return [i for i in range(len(self.urls)) if self.wins.get(i) not in have]

    @staticmethod
    def family():
        """PIDs of the screensaver's Firefox (found by its profile) and everything it started."""
        procs = {}
        for d in os.listdir('/proc'):
            if not d.isdigit():
                continue
            try:
                with open('/proc/%s/stat' % d) as f:
                    ppid = int(f.read().rsplit(')', 1)[1].split()[1])
                with open('/proc/%s/cmdline' % d, 'rb') as f:
                    cmd = f.read()
            except (OSError, ValueError, IndexError):
                continue
            procs[int(d)] = (ppid, cmd)
        fam = {pid for pid, (_, cmd) in procs.items() if PROFILE.encode() in cmd}
        grew = True
        while grew:
            grew = False
            for pid, (ppid, _) in procs.items():
                if ppid in fam and pid not in fam:
                    fam.add(pid)
                    grew = True
        return fam

    def stop(self):
        if not self.proc:
            return
        for wid in self.wins.values():   # gone at once, while Firefox takes its time closing
            self.op.set(wid, 0)
        self.op.release(self.family())
        p, self.proc, self.pending, self.later = self.proc, None, {}, []
        self.wins, self.fade_at, self.desk = {}, {}, False
        drop_desktop()

        def kill(sig):
            for pid in self.family():
                try:
                    os.kill(pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            try:
                os.killpg(p.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            p.poll()
        kill(signal.SIGTERM)
        GLib.timeout_add(2500, lambda: kill(signal.SIGKILL) or False)


class Saver:
    def __init__(self, dry=False, minutes=None, now_for=None):
        self.dry, self.minutes_override = dry, minutes
        self.idle, self.cfg, self.rain = XIdle(), Config(), Rain()
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.shown_at = 0.0
        self.prev_idle = 0
        self.blocked_until = 0.0
        self.last_lock_check = 0.0
        self.last_why = None
        self.close_at = 0.0
        self.hide_due = 0.0
        self.was_locked = False
        self.last_win_check = 0.0
        self.seen_preview = self.cfg.get().get('preview', 0)   # an old "Try it now" doesn't count
        self.seen_wake = self.cfg.get().get('wake', 0)         # ditto for an old saved note
        GLib.timeout_add(TICK_MS, self.tick)
        log('Sushi Rain screensaver watching%s' % (' (dry run)' if dry else ''))
        if now_for:
            self.show('--now')
            self.close_at = time.time() + now_for

    def showing(self):
        return self.shown_at > 0

    def tick(self):
        try:
            self.step()
        except Exception as e:   # never die over one bad tick
            log('tick failed:', repr(e))
        return True

    def locked(self, cfg):
        """Only the password closes it: P was pressed during this show, or "always ask" is on."""
        if not self.showing() or not cfg.get('pw'):
            return False
        return bool(cfg.get('lockAlways')) or cfg.get('lockedAt', 0) >= self.shown_at * 1000

    def step(self):
        now, idle = time.time(), self.idle.ms()
        cfg = self.cfg.get()
        if self.showing():
            locked = self.locked(cfg)
            if self.close_at and now > self.close_at:
                self.hide('time is up')
            elif locked and cfg.get('unlock', 0) >= self.shown_at * 1000:
                self.hide('unlocked with the password')
            elif locked:   # input doesn't count; keep the windows there
                self.hide_due = 0.0
                if not self.was_locked:
                    self.was_locked = True
                    log('locked')
                if now - self.last_win_check > 1:
                    self.last_win_check = now
                    gone = self.rain.missing()
                    if gone:
                        log('window closed while locked, opening it again:', gone)
                        self.rain.launch(gone)
                if now - self.last_lock_check > 2:
                    self.last_lock_check = now
                    if locked_screen(self.bus):
                        self.hide('the lock screen came up')
            elif cfg.get('wake', 0) > self.seen_wake:   # a note was saved from the screensaver
                self.seen_wake = cfg['wake']
                self.hide('a note was saved')
            else:
                if now * 1000 < cfg.get('compose', 0):   # a note is being typed: don't wake up yet
                    self.hide_due = 0.0
                elif self.hide_due:
                    if now >= self.hide_due:            # the page never said it was composing: wake up
                        self.hide("you're back")
                elif now - self.shown_at > GRACE and idle < self.prev_idle:
                    # wait a moment, in case the page is just about to say it is composing
                    self.hide_due = now + HIDE_DELAY
                if self.showing() and now - self.last_lock_check > 2:
                    self.last_lock_check = now
                    if locked_screen(self.bus):
                        self.hide('the lock screen came up')
            self.prev_idle = idle
            return
        if self.close_at:   # --now: done
            return
        self.prev_idle = idle
        self.hide_due = 0.0
        self.seen_wake = cfg.get('wake', 0)
        if cfg.get('preview', 0) > self.seen_preview:   # "Try it now"
            self.seen_preview = cfg['preview']
            if server_up():
                self.show('try it now')
            return
        minutes = self.minutes_override if self.minutes_override is not None else cfg.get('minutes', 5)
        if not cfg.get('enabled', True) or idle < minutes * 60000 or now < self.blocked_until:
            return
        why = ('a video or game is keeping the screen awake' if inhibited(self.bus)
               else 'the lock screen is up' if locked_screen(self.bus)
               else 'a full-screen window is in front' if fullscreen_in_front()
               else 'the Sushi Rain server is not running' if not server_up() else None)
        if why:
            if why != self.last_why:   # say it once, not every 10 seconds of a two-hour film
                log('idle %ds, not starting: %s' % (idle // 1000, why))
            self.last_why = why
            self.blocked_until = now + RECHECK
            return
        self.last_why = None
        self.show('idle %d min' % (idle // 60000))

    def show(self, why):
        self.shown_at = time.time()
        self.last_lock_check = self.shown_at
        self.was_locked = False
        log('rain on (%s)' % why)
        if not self.dry:
            c = self.cfg.get()
            self.rain.start(c.get('fade', 3), c.get('hold', 0), c.get('letters', 0.8))

    def hide(self, why):
        log('rain off (%s)' % why)
        self.shown_at = 0.0
        self.hide_due = 0.0
        self.rain.stop()
        if self.close_at:   # --now: one show, then exit (after Firefox has been closed)
            GLib.timeout_add(3000, lambda: Gtk.main_quit() or False)


def main():
    ap = argparse.ArgumentParser(description='Sushi Rain screensaver')
    ap.add_argument('--dry-run', action='store_true', help='only log what would happen')
    ap.add_argument('--minutes', type=float, help='idle minutes before starting (overrides screensaver.json)')
    ap.add_argument('--now', action='store_true', help='show it right away (for testing)')
    ap.add_argument('--for', dest='secs', type=float, default=8, help='with --now: close after this many seconds')
    a = ap.parse_args()
    Gtk.init(None)
    if not a.now:
        lockf = open(os.path.join(os.environ.get('XDG_RUNTIME_DIR', '/tmp'),
                                  'sushi-rain-screensaver%s.lock' % ('-dry' if a.dry_run else '')), 'w')
        try:
            fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)   # only one watcher at a time
        except OSError:
            log('already running')
            return 0
    saver = Saver(dry=a.dry_run, minutes=a.minutes, now_for=a.secs if a.now else None)

    def stopping():
        if saver.showing():
            saver.hide('stopping')
        GLib.timeout_add(500, lambda: Gtk.main_quit() or False)
        return False
    for sig in (signal.SIGTERM, signal.SIGINT):   # close the rain if the service is stopped
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, stopping)
    Gtk.main()


if __name__ == '__main__':
    sys.exit(main())
