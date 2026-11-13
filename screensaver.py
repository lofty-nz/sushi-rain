#!/usr/bin/env python3
"""Sushi Rain screensaver.

Runs in the background while you're logged in. When the computer has had no
mouse or keyboard for a few minutes (screensaver.json, default 5), Sushi Rain
fills every monitor: a full-screen Firefox kiosk window per screen (its own
profile, separate from your normal Firefox), your notes spread across the
screens and the time on your main screen. The moment you touch the mouse or
keyboard it closes again.

It stays out of the way:
  - not while a video or game keeps the screen awake (the session's "idle inhibit"),
  - not while the window in front is full screen,
  - and it steps aside for the real lock screen: Cinnamon still locks exactly as before.

On/off, minutes and "Try it now" are in Sushi Rain's Esc menu (stored in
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

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, 'screensaver.json')
PORT = int(os.environ.get('SUSHI_RAIN_PORT', '8777'))
BASE = 'http://127.0.0.1:%d' % PORT
# this visit only: a bit bigger text, and 30 frames a second is plenty for rain
URL = BASE + '/?screensaver=1&fontSize=24&fps=30' + os.environ.get('SUSHI_RAIN_SAVER_EXTRA', '')
PROFILE = os.path.expanduser('~/.local/share/sushi-rain/firefox-screensaver')
DEFAULTS = {'enabled': True, 'minutes': 5, 'preview': 0, 'compose': 0, 'wake': 0}
TICK_MS = 250            # how often to look at the idle time
GRACE = 2.0              # seconds after showing in which input is ignored (Firefox starting, the "Try it now" click)
HIDE_DELAY = 0.5         # seconds to wait before waking, so a note being typed can say so first
RECHECK = 10             # seconds between checks while something keeps the screen awake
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


def locked(bus):      # Cinnamon's own screensaver / lock screen is up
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


class Rain:
    """The Firefox kiosk windows, one per monitor."""
    def __init__(self):
        self.proc = None
        self.pending = {}
        self.later = []
        self.t0 = 0.0

    def start(self):
        os.makedirs(PROFILE, exist_ok=True)
        with open(os.path.join(PROFILE, 'user.js'), 'w', encoding='utf-8') as f:
            f.write(PREFS)
        mons = monitors()
        n = len(mons)
        main = next((i for i, m in enumerate(mons) if m[4]), n // 2)   # the clock goes on the main screen
        urls = [URL + '&part=%d&parts=%d&ssid=%d&clock=%d' % (i, n, i, 1 if i == main else 0) for i in range(n)]
        self.proc = subprocess.Popen(['firefox', '--new-instance', '--profile', PROFILE, '--kiosk', urls[0]],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
        self.pending = {i: mons[i] for i in range(n)}
        self.later = urls[1:]
        self.t0 = time.time()
        GLib.timeout_add(200, self.arrange)

    def arrange(self):
        """Put each window on its monitor as it appears; open the others once Firefox is up."""
        if not self.proc or not self.pending:
            return False
        titles = {}
        for line in run(['wmctrl', '-l']).splitlines():
            parts = line.split(None, 3)
            if len(parts) == 4:
                titles[parts[0]] = parts[3]
        for i, (x, y, w, h, _) in list(self.pending.items()):
            wid = next((k for k, t in titles.items() if 'Sushi Rain screensaver %d' % i in t), None)
            if not wid:
                continue
            for args in (['-b', 'remove,fullscreen'], ['-e', '0,%d,%d,%d,%d' % (x, y, w, h)], ['-b', 'add,fullscreen,above']):
                run(['wmctrl', '-i', '-r', wid] + args)
            del self.pending[i]
            if i == 0 and self.later:
                for u in self.later:
                    subprocess.Popen(['firefox', '--profile', PROFILE, '--new-window', u],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.later = []
        if time.time() - self.t0 > 20:
            log('gave up placing windows:', sorted(self.pending))
            self.pending = {}
        return bool(self.pending)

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
        p, self.proc, self.pending, self.later = self.proc, None, {}, []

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

    def step(self):
        now, idle = time.time(), self.idle.ms()
        cfg = self.cfg.get()
        if self.showing():
            if self.close_at and now > self.close_at:
                self.hide('time is up')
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
                    if locked(self.bus):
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
               else 'the lock screen is up' if locked(self.bus)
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
        log('rain on (%s)' % why)
        if not self.dry:
            self.rain.start()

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
