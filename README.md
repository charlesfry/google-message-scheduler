# 🐰 Google Message Scheduler

Designed to schedule texts from the comfort of your computer. Queue "good morning" texts to your loved ones
and dazzle them with your consistency.

Queue good-morning texts (text + full-quality pictures) from your PC. Google Message Scheduler drives
**Google Messages' own "Schedule send"** on your Android phone over adb, so the messages live on the
phone and go out at the right time whether or not the PC is on.

It works on a **hidden virtual display** (made with scrcpy, no window on the PC): your phone's real screen
stays dark and locked, and notifications or calls can't get in the way. They're RCS when the chat is RCS and
show up in your normal conversation (tap *Scheduled messages* there to edit or cancel one).

## Requirements

- An Android phone with **Google Messages** as its default messaging app (tested: Samsung Galaxy A16, Android 16).
- A Windows 10/11 or Arch Linux PC with **Python 3.10+**.
- A USB cable for the first connection. After that, the same Wi-Fi network works too.

## Setup

### 1. Get the code
```sh
git clone https://github.com/charlesfry/google-message-scheduler.git
cd google-message-scheduler
```
No git? On [the repo page](https://github.com/charlesfry/google-message-scheduler), use **Code › Download ZIP** and unzip it.

### 2. Install the tools

**Windows** (PowerShell):
```powershell
winget install Python.Python.3.13
winget install Google.PlatformTools
winget install Genymobile.scrcpy
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```
WebView2, which draws the window, is built into Windows 11. On Windows 10 install the
[WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) if the window stays blank.
You don't need to fix PATH: Google Message Scheduler finds adb and scrcpy in winget's folder by itself.

**Arch Linux:**
```sh
sudo pacman -S android-tools scrcpy python-gobject webkit2gtk-4.1
python -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
chmod +x google-message-scheduler.sh
```

### 3. Set up the phone

1. Settings › About phone › Software information: tap **Build number** 7 times to unlock Developer options.
2. Settings › Developer options: turn on **USB debugging**.
3. Samsung only: Settings › Security and privacy › **Auto Blocker**: off (it blocks USB commands).
4. Unlock the phone and plug it into the PC. Accept **Allow USB debugging?** and tick *Always allow from this
   computer*. Android won't show this prompt while the phone is locked.
5. Optional, so you don't need the cable: Developer options › turn on **Wireless debugging** (phone and PC on
   the same Wi-Fi). A PC that's already allowed over USB doesn't need a pairing code.

Check the connection. The phone should show up as `device`:
```sh
adb devices
```
(On Windows, if `adb` isn't found yet, open a new terminal so winget's PATH change applies.)

### 4. First run

Open **Google Message Scheduler.bat** (Arch: `./google-message-scheduler.sh`). Two windows appear:

- **Google Message Scheduler**: the composer. The top right shows your phone's model when it's connected.
- **Google Message Scheduler: history**: messages.google.com, so you can read past conversations. Pair it once with the QR
  code (phone: Google Messages › profile picture › *Device pairing*). The sign-in is kept in `webdata/`.

To add it to the **Start Menu** with the bunny icon (Windows), run this once from the project folder:
```powershell
powershell -ExecutionPolicy Bypass -File .\add-to-start-menu.ps1
```
Then press Start and type *Google Message Scheduler*. Right-click it › *Pin to Start* to keep it there.

## Daily use

1. Phone plugged in, or on the same Wi-Fi with **Wireless debugging** on. Leave it alone: locked, dark, PIN and all.
2. Open Google Message Scheduler and pick the recipient once in **To**. The list comes from the phone's contacts.
3. Type, paste (Ctrl+V) or drop a picture, then press **Enter** (Shift+Enter adds a new line).
   The composer clears and *Send at* jumps ahead by **Then +hours** (default 24), so you can keep going:
   paste, type, Enter, paste, type, Enter... for weeks of mornings.
   - **Now** and **Tomorrow 8 AM** set *Send at* in one click.
   - The **Day**, **Hour** and **Min** ▲▼ arrows nudge it (hold to repeat). They never go earlier than now.
   - Anything due within a minute is sent right away instead of scheduled.
4. Each message takes about 40 s on the phone. They queue up, so you don't have to wait. Failed ones get a
   **↻ retry** button.

During a batch the app holds a wake lock so the phone stays awake (touches need that) while scrcpy keeps the
real screen off. Afterwards the lock is released and the phone goes back to sleep.

Notes:
- Several pictures in one message become separate messages at the same time (Android's `am` can only hand over
  one picture per message).
- Pictures are copied to `Download/msched` on the phone (they may show in Gallery). Leave them until they're sent.
- Times use the phone's time zone.

## Troubleshooting

- **"phone not connected"**:
  - Run `adb devices`.
  - **USB:** if nothing is listed, unlock the phone and replug, then accept the prompt.
  - **Wi-Fi:** the app reconnects by itself when the phone and PC are on the same network. Wireless debugging turns
    itself off when the phone changes networks, so check it's still on, then press **↻**. Still nothing? Run
    `adb connect <ip:port>` with the address shown on the Wireless debugging screen.
  - **Phone Link** being connected doesn't help: it's a separate Microsoft connection the app can't use.
- **"unauthorized"** in `adb devices`: unlock the phone and accept *Allow USB debugging?*.
- **A message failed**: press **↻ retry**. `last_error.txt` shows what the phone's screen had on it when it failed,
  and the error names the step. A Google Messages update that changes its screens is the usual cause.
- **Clicked the buttons but nothing changed**: close both windows and reopen Google Message Scheduler. It always loads the
  current `index.html`.

## Privacy

These files hold personal data. They're written by the app, kept out of git by `.gitignore`, and never committed:

| File | Contains |
|---|---|
| `data.json` | recipients, last send time, time step |
| `webdata/` | your messages.google.com sign-in (cookies) |
| `last_error.txt` | a dump of the phone's screen (can include message text and contact names) |

There are no keys or passwords to configure. adb's own key stays in your home folder (`~/.android`).

## How it works

`app.py` (pywebview window + adb automation) and `index.html` (the composer).

1. scrcpy creates a virtual display (`--new-display`, with its video thrown away).
2. Google Messages is started there with `am start --display`, driven with `input -d`, and read with `uiautomator`.
3. For each message it clears the conversation's draft, then opens the conversation with your text and picture.
4. It long-presses Send › *Pick date and time*, types the date, and sets the clock dial.
5. It only presses Send after the phone shows exactly the time you asked for.
