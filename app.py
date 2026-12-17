"""Google Message Scheduler 🐰: queue Google Messages "Schedule send" messages on an Android phone from the PC.

The PC drives Google Messages over adb (USB or wireless debugging) to create native scheduled
messages, so the phone sends them later (RCS, full-quality images) whether or not the PC is on.
"""
import base64, json, math, os, re, shutil, subprocess, sys, tempfile, threading, time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

import webview

HERE = Path(__file__).resolve().parent
DATA = HERE / 'data.json'
PKG = 'com.google.android.apps.messaging'
REMOTE_DIR = '/sdcard/Download/msched'
REMOTE_TXT = '/data/local/tmp/msched.txt'
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


# ---------- adb ----------

def find_adb():
    p = shutil.which('adb')
    if p:
        return p
    pkgs = Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft/WinGet/Packages'
    for c in pkgs.glob('Google.PlatformTools*/platform-tools/adb.exe'):
        return str(c)
    raise RuntimeError('adb not found (Windows: winget install Google.PlatformTools, Arch: pacman -S android-tools)')


ADB = None


def pick_device():
    """USB and wireless debugging can both be connected; adb then refuses to guess. Prefer the cable.
    ANDROID_SERIAL is read by adb and by scrcpy."""
    run = lambda *a: subprocess.run([ADB, *a], capture_output=True, timeout=20, creationflags=NOWIN).stdout.decode()
    serials = lambda: [l.split('\t')[0] for l in run('devices').splitlines() if l.endswith('\tdevice')]
    found = serials()
    if not found:
        # adb forgets Wi-Fi connections when it restarts: reconnect to phones advertising wireless debugging.
        # Only phones that already trust this PC accept.
        for ep in re.findall(r'_adb-tls-connect\._tcp\s+(\S+)', run('mdns', 'services')):
            run('connect', ep)
        found = serials()
    if not found:
        raise RuntimeError('phone not connected (USB cable or wireless debugging)')
    found.sort(key=lambda s: ':' in s or '_adb-tls-connect' in s)  # USB serials first
    os.environ['ANDROID_SERIAL'] = found[0]


def adb(*args, timeout=60):
    global ADB
    ADB = ADB or find_adb()
    for attempt in (1, 2):
        r = subprocess.run([ADB, *args], capture_output=True, timeout=timeout, creationflags=NOWIN)
        out, err = r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')
        if not r.returncode:
            return out
        if attempt == 1 and re.search(r'more than one device|not found|no devices|offline', err):
            pick_device()  # cable plugged/unplugged, or wireless came and went
            continue
        raise RuntimeError((err or out).strip() or f'adb {args[0]} failed')


def sh(cmd, **kw):
    return adb('shell', cmd, **kw)


def phone_name():
    if 'device' not in adb('get-state').strip():
        raise RuntimeError('phone not connected')
    return sh('getprop ro.product.model').strip()


def contacts():
    out = sh('content query --uri content://com.android.contacts/data/phones --projection display_name:data1')
    seen, res = set(), []
    for line in out.splitlines():
        m = re.search(r'display_name=(.*), data1=(.*)$', line)
        if not m:
            continue
        name, num = m.group(1).strip(), re.sub(r'[^\d+]', '', m.group(2))
        if num and num[-10:] not in seen:
            seen.add(num[-10:])
            res.append({'name': name, 'number': num})
    return sorted(res, key=lambda c: c['name'].lower())


# ---------- UI automation ----------

class Node:
    def __init__(self, e):
        self.text, self.id, self.desc = e.get('text', ''), e.get('resource-id', ''), e.get('content-desc', '')
        x1, y1, x2, y2 = map(int, re.findall(r'\d+', e.get('bounds', '[0,0][0,0]')))
        self.x, self.y, self.w = (x1 + x2) // 2, (y1 + y2) // 2, x2 - x1

    def __repr__(self):
        return f'<{self.text or self.desc or self.id} @{self.x},{self.y}>'


def screen():
    for _ in range(6):
        # rm first: a failed dump must not leave us reading the previous screen
        xml = sh(f'rm -f {REMOTE_DIR}/ui.xml; uiautomator dump {REMOTE_DIR}/ui.xml >/dev/null 2>&1; cat {REMOTE_DIR}/ui.xml 2>/dev/null || true')
        if xml.lstrip().startswith('<?xml'):
            return [Node(e) for e in ET.fromstring(xml[xml.index('<hierarchy'):]).iter('node')]
        time.sleep(0.4)  # "could not get idle state" while animating
    raise RuntimeError('could not read phone screen')


def match(n, text=None, desc=None, id=None):
    return ((text is None or re.fullmatch(text, n.text)) and (desc is None or re.fullmatch(desc, n.desc))
            and (id is None or n.id.split('/')[-1] == id) and n.w > 0)


def find(nodes, **kw):
    return next((n for n in nodes if match(n, **kw)), None)


def wait(step, *specs, timeout=8):
    """Dump the screen until every spec (dict of match() args) is on it; returns the nodes.
    ponytail: each uiautomator dump costs ~2.4s, so callers reuse one dump for several taps."""
    end = time.time() + timeout
    while True:
        nodes = screen()
        if all(find(nodes, **s) for s in specs):
            return nodes
        if time.time() > end:
            seen = [n.text or n.desc for n in nodes if (n.text or n.desc) and n.w][:5]
            raise RuntimeError(f'{step}: did not find {specs}; phone showed {seen}')
        time.sleep(0.3)


def tap(n):
    inp(f'tap {n.x} {n.y}')


def set_minutes(nodes, m):
    """Clock dial: taps snap to 5-minute marks, drags allow any minute (read back and correct).
    Returns the last screen dump."""
    zero, half = find(nodes, desc='0 minutes', text=''), find(nodes, desc='30 minutes', text='')
    cx, cy, r = zero.x, (zero.y + half.y) / 2, (half.y - zero.y) / 2
    pos = lambda a: (round(cx + r * math.sin(math.radians(a))), round(cy - r * math.cos(math.radians(a))))
    aim = m * 6
    for _ in range(5):
        if m % 5 == 0:
            inp('tap %d %d' % pos(aim))
        else:
            (x0, y0), (x1, y1) = pos(aim - 12), pos(aim)
            inp(f'swipe {x0} {y0} {x1} {y1} 400')
        time.sleep(0.4)
        nodes = screen()
        got = find(nodes, desc=r'\d+ minutes', text=r'\d+')  # the header, not the dial
        got = int(got.desc.split()[0]) if got else -1
        if got == m:
            return nodes
        aim += ((m - got + 30) % 60 - 30) * 6  # nudge by the error
    raise RuntimeError(f'could not set minutes to {m}')


def find_scrcpy():
    p = shutil.which('scrcpy')
    if p:
        return p
    pkgs = Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft/WinGet/Packages'
    for c in pkgs.glob('Genymobile.scrcpy*/scrcpy-*/scrcpy.exe'):
        return str(c)
    raise RuntimeError('scrcpy not found (Windows: winget install Genymobile.scrcpy, Arch: pacman -S scrcpy)')


SCRCPY = None   # the scrcpy process that keeps the hidden display alive
DISPLAY = None  # its display id on the phone
WAS_ASLEEP = False


def hidden_display():
    """A virtual display that only exists on the phone (scrcpy, no PC window, video thrown away).
    Google Messages runs there, so nothing that pops up on the phone can get in the way, and the phone
    stays locked. Touches are only delivered while the phone is awake, so we hold a wake lock (works on
    battery too) and wake it; scrcpy's -S then powers the real panel off. Returns the display id."""
    global SCRCPY, DISPLAY, WAS_ASLEEP
    if SCRCPY and SCRCPY.poll() is None and DISPLAY is not None:
        return DISPLAY
    stop_hidden_display()
    ids = lambda: set(re.findall(r'"scrcpy", displayId (\d+)', sh('dumpsys display | grep \'"scrcpy", displayId\' || true')))
    old = ids()  # displays of an earlier scrcpy can linger for a few seconds while they shut down: skip them
    WAS_ASLEEP = 'mWakefulness=Awake' not in sh('dumpsys power | grep mWakefulness=')
    # A locked phone dozes again within seconds (dropping touches, and turning the panel back on when it
    # wakes), so hold a wake lock for the batch. Then wake it; the lock screen stays up.
    sh('cmd power set-wakelock acquire FULL_WAKE_LOCK; input keyevent KEYCODE_WAKEUP')
    time.sleep(0.5)
    SCRCPY = subprocess.Popen(
        [find_scrcpy(), '--new-display=1080x2340/450', '--no-vd-system-decorations', '--no-window', '--no-audio',
         '--turn-screen-off', '--record', os.devnull, '--record-format=mkv', '--max-fps=2', '--video-bit-rate=200K'],
        env={**os.environ, 'ADB': ADB or find_adb()},  # same adb as ours, or the two adb servers fight
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NOWIN)
    for _ in range(40):
        new = ids() - old
        if new:
            DISPLAY = int(new.pop())
            time.sleep(1)  # -S has just powered the real panel off
            return DISPLAY
        if SCRCPY.poll() is not None:
            break
        time.sleep(0.25)
    stop_hidden_display()
    raise RuntimeError('could not create the hidden display (scrcpy)')


def stop_hidden_display():
    global SCRCPY, DISPLAY, WAS_ASLEEP
    if SCRCPY and SCRCPY.poll() is None:
        SCRCPY.terminate()
    try:  # a killed client can leave its server (and display) running on the phone
        # sleep only after the server is gone: on exit it powers the panel back on
        sh('pkill -f [c]om.genymobile.scrcpy.Server || true; cmd power set-wakelock release FULL_WAKE_LOCK || true'
           + ('; sleep 1.5; input keyevent KEYCODE_SLEEP' if WAS_ASLEEP else ''))
    except Exception:
        pass
    SCRCPY = DISPLAY = None
    WAS_ASLEEP = False


def inp(*cmds):
    """Touch/keys on the hidden display."""
    sh('; '.join(f'input -d {DISPLAY} {c}' for c in cmds))


SEND = dict(id='Compose:Draft:Send')  # send button; the mic button has the same id while the draft is empty
FIELD = dict(id='compose_message_text')


def open_thread(number, extra=''):
    for i in range(10):
        try:
            return sh(f'am start -W --display {DISPLAY} -f 0x10008000 -a android.intent.action.SENDTO -d smsto:{number} -p {PKG}{extra}')
        except RuntimeError as e:  # a just-created display is refused for a moment ("Permission Denial")
            if 'Permission Denial' not in str(e) or i == 9:
                raise
            time.sleep(0.5)


def clear_draft(number):
    """Empty the conversation's draft (schedule, attachments, text) so leftovers never ride along."""
    open_thread(number)
    try:
        wait('open thread', FIELD, timeout=6)
    except RuntimeError:  # launched while the lock screen was still animating away: launch again
        open_thread(number)
    for _ in range(10):
        nodes = wait('open thread', FIELD, timeout=10)
        if n := find(nodes, desc='Remove schedule|Remove Draft .*|Delete media'):
            tap(n); time.sleep(0.3)
        elif find(nodes, desc='Send .*'):  # same id as the mic button, but labelled "Send ..." only with text
            tap(find(nodes, **FIELD))
            inp('keycombination KEYCODE_CTRL_LEFT KEYCODE_A', 'keyevent KEYCODE_DEL')
        else:
            return
    raise RuntimeError('could not clear the old draft in this conversation')


def schedule_one(number, text, image_remote, when, now=False):
    try:
        _schedule_one(number, text, image_remote, when, now)
    except Exception:
        try:  # keep what the hidden display showed, for debugging: last_error.txt next to app.py
            (HERE / 'last_error.txt').write_text(sh('dumpsys window | grep mCurrentFocus') +
                                                 '\n'.join(map(repr, screen())), 'utf-8')
        except Exception:
            pass
        try:
            clear_draft(number)  # leave no half-built draft behind
        except Exception:
            pass
        raise


def _schedule_one(number, text, image_remote, when, now=False):
    extra = ''
    if text:
        extra += f' --es sms_body "$(cat {REMOTE_TXT})"'
    if image_remote:
        extra += f' --eu android.intent.extra.STREAM {media_uri(image_remote)} --grant-read-uri-permission'
    specs = [dict(desc='Send .*'), FIELD] + ([dict(desc='Draft image.*')] if image_remote else [])
    for attempt in (1, 2):  # a launch can get lost right after the lock screen goes away: clean up, try again
        clear_draft(number)
        open_thread(number, extra)
        try:
            nodes = wait('compose', *specs, timeout=10)
            break
        except RuntimeError:
            if attempt == 2:
                raise
    got_text = find(nodes, **FIELD).text.replace('\r\n', '\n').strip()
    n_media = sum(n.desc == 'Delete media' for n in nodes)
    if (text and got_text != text.strip()) or n_media != (1 if image_remote else 0):
        raise RuntimeError(f'draft does not match this message (text {got_text[:30]!r}, {n_media} images); not sent')
    send = find(nodes, **SEND)
    if now:  # due within a minute: plain Send, then wait for the draft to empty
        tap(send)
        end = time.time() + 15
        while find(screen(), desc='Send .*'):
            if time.time() > end:
                raise RuntimeError('pressed Send but the message is still in the draft')
            time.sleep(0.3)
        return
    inp(f'swipe {send.x} {send.y} {send.x} {send.y} 1200')  # long-press = Schedule send menu
    tap(find(wait('schedule menu', PICK := dict(text='Pick date and time')), **PICK))
    tap(find(wait('date picker', TXT := dict(desc='Switch to text input mode')), **TXT))

    BOX = dict(text=r'[\d/.\-]+')  # the date EditText, e.g. "12/17/2026"
    nodes = wait('date field', LBL := dict(desc='Date, .*'), BOX)  # label desc like "Date, MM/DD/YYYY"
    fmt = find(nodes, **LBL).desc.split(', ', 1)[1]
    date = fmt.replace('YYYY', f'{when.year:04}').replace('MM', f'{when.month:02}').replace('DD', f'{when.day:02}')
    tap(find(nodes, **BOX))
    inp('keyevent KEYCODE_MOVE_END', 'keyevent ' + ' '.join(['67'] * 12), f'text {re.sub(r"[^0-9]", "", date)}')
    nodes = wait('date entry', dict(text=re.escape(date)), NEXT := dict(text='Next'))
    tap(find(nodes, **NEXT))

    h12, ampm = (when.hour % 12) or 12, 'AM' if when.hour < 12 else 'PM'
    nodes = wait('time picker', HOUR := dict(desc=f"{h12} o'clock", text=''), AP := dict(text=ampm))
    tap(find(nodes, **AP))
    tap(find(nodes, **HOUR))  # dial number (header has text); dial then flips to minutes
    nodes = wait('minutes dial', dict(desc='0 minutes', text=''), dict(desc='30 minutes', text=''))
    nodes = set_minutes(nodes, when.minute)
    if not find(nodes, desc=f"{h12} o'clock", text=r'\d+'):
        raise RuntimeError(f'time picker hour is not {h12}')
    tap(find(nodes, text='Set'))

    # Only press Send once the draft header shows exactly the time we asked for.
    nodes = wait('schedule header', HEAD := dict(id='Compose:Draft:Header:Text'), SEND)
    head = find(nodes, **HEAD).text  # "Thu, Dec 24, 8:36 PM EST", "Sat, Dec 19, 8 AM EST", "Today at 11:03 AM EST"
    mins = '(:00)?' if when.minute == 0 else f':{when.minute:02}'
    days = (when.date() - datetime.now().date()).days
    day = f'{when:%b} {when.day}' + {0: '|Today', 1: '|Tomorrow'}.get(days, '')
    if not re.search(rf'\b({day})\b.*\b{h12}{mins}\s{ampm}\b', head):
        raise RuntimeError(f'phone shows "{head}", expected {when:%b} {when.day} {h12}:{when.minute:02} {ampm}; not sent')
    tap(find(nodes, **SEND))
    time.sleep(1)
    if find(screen(), **HEAD):
        raise RuntimeError('schedule still in draft after pressing send')


def media_uri(remote):
    sh(f'am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d file://{remote}')
    for _ in range(20):
        out = sh(f"content query --uri content://media/external/images/media --projection _id --where \"_data LIKE '%{remote.split('/')[-1]}'\"")
        m = re.search(r'_id=(\d+)', out)
        if m:
            return f'content://media/external/images/media/{m.group(1)}'
        time.sleep(0.3)
    raise RuntimeError('phone media store did not pick up the image')


# ---------- app ----------

def load():
    try:
        return json.loads(DATA.read_text('utf-8'))
    except (FileNotFoundError, ValueError):
        return {'inc': 24, 'last': {}, 'lastTo': ''}


def save(d):
    DATA.write_text(json.dumps(d, indent=1), 'utf-8')


LOCK = threading.Lock()  # one phone, one automation at a time; later jobs wait their turn
PENDING = [0]  # jobs queued or running; the hidden display is shut when this drops to 0


class Api:
    def __init__(self):
        self._contacts = None

    def state(self, reload=False):
        d = load()
        try:
            d['phone'] = phone_name()
            if reload or self._contacts is None:
                self._contacts = contacts()
        except Exception as e:
            d['phone'], d['error'] = None, str(e)
        d['contacts'] = self._contacts or []
        return d

    def set_inc(self, inc):
        d = load(); d['inc'] = float(inc); save(d)

    def schedule(self, job):
        PENDING[0] += 1
        with LOCK:
            try:
                when = datetime.fromisoformat(job['when'])
                sh(f'mkdir -p {REMOTE_DIR}')
                text = job.get('text') or ''
                if text:
                    tmp = Path(tempfile.gettempdir()) / 'msched.txt'
                    tmp.write_bytes(text.replace('\r\n', '\n').encode('utf-8'))  # bytes: no Windows \r\n
                    adb('push', str(tmp), REMOTE_TXT); tmp.unlink()
                remotes = []
                for i, im in enumerate(job.get('images') or []):
                    head, b64 = im['data'].split(',', 1)
                    ext = re.search(r'image/(\w+)', head).group(1).replace('jpeg', 'jpg')
                    local = Path(tempfile.gettempdir()) / f'msched_{int(time.time() * 1000)}_{i}.{ext}'
                    local.write_bytes(base64.b64decode(b64))
                    remote = f'{REMOTE_DIR}/{local.name}'
                    adb('push', str(local), remote); local.unlink()
                    remotes.append(remote)
                # ponytail: am can't pass a URI list, so extra images go as their own messages at the same time
                parts = [(text, remotes[0] if remotes else None)] + [('', r) for r in remotes[1:]]
                hidden_display()
                now = when <= datetime.now() + timedelta(minutes=1)  # checked here: a queued job may be due by now
                for t, r in parts:
                    schedule_one(job['to'], t, r, when, now)
                d = load()
                d['last'][job['to']] = job['when']; d['lastTo'] = job.get('label', '')
                save(d)
                return {'ok': True, 'sent': now}
            except Exception as e:
                return {'ok': False, 'error': str(e)}
            finally:
                PENDING[0] -= 1
                if not PENDING[0]:
                    stop_hidden_display()  # phone back to sleep until the next batch


if __name__ == '__main__':
    stop_hidden_display()  # undo anything a crashed run left on the phone
    api = Api()
    # html= rather than a file path: the persistent web storage would otherwise serve a cached, stale page
    webview.create_window("Google Message Scheduler", html=(HERE / 'index.html').read_text('utf-8'), js_api=api,
                          width=520, height=860, x=40, y=40)
    webview.create_window("Google Message Scheduler: history", 'https://messages.google.com/web/conversations', width=900, height=860, x=570, y=40)
    linux_ua = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
    try:
        webview.start(private_mode=False, storage_path=str(HERE / 'webdata'),
                      user_agent=linux_ua if sys.platform.startswith('linux') else None)
    finally:
        stop_hidden_display()
