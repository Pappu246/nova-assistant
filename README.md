# NOVA

NOVA is a Windows desktop assistant written in Python. It is designed to sit close to the operating system and turn natural voice or text commands into practical desktop actions.

The project combines speech input, speech output, wake-word handling, persistent memory, reminders, browser automation, media controls, screenshots, desktop utilities and a modular tool layer.

NOVA is intended for local use on a Windows machine. Model-backed responses can use a configured cloud provider, with Ollama available as a local fallback.

## Current Capabilities

| Component | Status | Implementation |
| --- | --- | --- |
| Voice input | Available | Whisper + sounddevice |
| Voice output | Available | Microsoft Edge-TTS |
| Wake word | Available | openWakeWord |
| Voice identification | Available | SpeechBrain ECAPA |
| Continuous listening | Available | `main.py --continuous` |
| Desktop control | Available | `tools.py` |
| Browser automation | Available | `browser_agent.py` |
| Memory and notes | Available | SQLite |
| Reminders | Available | `reminders.py` |
| Screen monitoring | Available | `screen_watcher.py` |
| Desktop HUD | Available | `hud.py` |
| Text mode | Available | `main.py --text` |
| Offline skills (calculator, units, exact volume, battery, brightness, date, timer, Windows settings) | Available | `skills.py` |
| Instant offline commands (no LLM round-trip) | Available | `fast_router.py` |
| Offline LLM fallback | Optional | Ollama (`NOVA_OLLAMA_MODEL`) |
| Repeating reminders, alarms, delete one reminder | Available | `reminders.py` |
| Shopping / to-do lists | Available | `lists.py` |
| World clock, currency, stopwatch, password, coin/dice, internet check, window shortcuts, dark mode, morning briefing, latest download, clipboard | Available | `extra_skills.py` |
| Proactive battery alerts | Available | `system_watch.py` |
| Days-until / age / weekday, EMI, GST, discount, bill split, FD, SIP, BMI, focus mode | Available | `life_skills.py` |
| Expense tracker, habit tracker (paani, exercise ...), birthdays | Available | `trackers.py` |
| Jokes, paheliyan, suvichar, fun facts, pahade | Available | `fun_skills.py` |
| "PC slow kyun hai", temp cleanup, voice speed / male-female voice | Available | `pc_tools.py` |
| "dobara bolo" repeats the last reply | Available | `brain.py`, `rt_brain.py` |

## What NOVA Does

NOVA is organized around executable tools rather than a chat-only interface.

It can currently:

- open Windows applications, folders and supported websites
- take and open screenshots
- search files
- type text and copy content to the clipboard
- control system volume and media playback
- lock Windows
- schedule or cancel shutdown and restart commands
- search the web
- search and open YouTube content
- open and search Spotify
- perform browser tasks through the browser automation layer
- create, list and clear reminders
- store, recall and remove facts
- create and list notes
- monitor the screen at a configured interval
- respond through voice or text

## Desktop HUD

When NOVA starts, the desktop HUD provides a compact visual status view around the central NOVA core. The current interface shows the system state, clock and readiness state while the assistant is running.

![NOVA Desktop HUD](docs/nova-hud.svg)

The HUD is implemented by `hud.py` and is updated by the runtime as NOVA moves between states such as ready, listening, thinking and speaking.

## System Architecture

NOVA follows a simple control pipeline:

```text
Input
  |
  +--> Voice --------------------+
  |                              |
  +--> Text ---------------------+
                                 v
                         Perception Layer
                                 |
                         Whisper / text input
                                 |
                                 v
                           Decision Core
                              brain.py
                                 |
                    +------------+------------+
                    |                         |
                 tool needed               no tool
                    |                         |
                    v                         v
                tools.py               direct response
                    |
                    v
             Windows / Browser /
             Memory / Media /
             Reminders / Screen
                    |
                    v
              Execution result
                    |
                    v
               Final response
                    |
             +------+------+
             |             |
          Edge-TTS       Terminal
             |
           Speaker
```

## NOVA Execution Workflow

The following diagram represents the runtime control flow used by the project. It is intentionally structured as an execution loop: receive input, interpret it, select an operation, execute the operation, return the result, update state, and continue listening.

![NOVA Desktop Control Flow](docs/nova-workflow.svg)

### Workflow in text

```text
COMMAND RECEIVED
      |
      v
+-------------------+
| INPUT             |
| Voice / Text      |
+---------+---------+
          |
          v
+-------------------+
| PERCEPTION        |
| Wake / VAD        |
| Voice ID          |
| Whisper STT       |
+---------+---------+
          |
          v
+-------------------+
| DECISION CORE     |
| brain.py          |
| Context + history |
| Model routing     |
+---------+---------+
          |
          v
+-------------------+
| TOOL REQUIRED?    |
+-----+---------+---+
      |         |
     YES        NO
      |         |
      v         v
+-----------+  +----------------+
| tools.py  |  | Direct reply   |
+-----+-----+  +-------+--------+
      |                |
      v                |
+-------------------+  |
| EXECUTE ACTION    |  |
| Desktop           |  |
| Browser           |  |
| Memory            |  |
| Reminders         |  |
| Media             |  |
| Screen            |  |
+---------+---------+  |
          |            |
          +-----+------+
                |
                v
        +---------------+
        | RESULT        |
        | Success/Error |
        +-------+-------+
                |
                v
        +---------------+
        | STATE UPDATE  |
        | History       |
        | Memory        |
        | Reminders     |
        +-------+-------+
                |
                v
        +---------------+
        | OUTPUT        |
        | Edge-TTS      |
        | Terminal      |
        | HUD           |
        +-------+-------+
                |
                v
        +---------------+
        | CONTINUE      |
        | Listen again  |
        +-------+-------+
                |
                +----------------------+
                                       |
                                       v
                                NEXT COMMAND
```

## Decision and Tool Routing

The main decision point lives in `brain.py`.

The model is not responsible for directly controlling Windows. It returns a structured result containing:

- the selected tool
- the arguments for that tool
- the response text

`tools.py` then maps the selected operation to an actual Python function.

This separation keeps the reasoning layer and the operating-system action layer independent.

Current model routing in `brain.py`:

```python
GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_FALLBACK = "openai/gpt-oss-20b"
OLLAMA_MODEL = "llama3.2"
```

The normal route attempts the configured Groq model first. If that path is unavailable, NOVA can fall back to Ollama when it is installed and configured.

## Voice Pipeline

```text
Microphone
    |
    v
sounddevice
    |
    v
Audio calibration / activity detection
    |
    v
Whisper
    |
    v
Transcribed command
    |
    v
brain.py
    |
    v
Tool execution or direct response
    |
    v
Edge-TTS
    |
    v
Speaker
```

The current voice configuration includes:

```python
EDGE_VOICE = "hi-IN-MadhurNeural"
EDGE_RATE = "+5%"
EDGE_PITCH = "+0Hz"
```

The wake-word module currently listens for:

```text
Hey Jarvis
```

Voice registration is handled by `voice_id.py`, which stores the local reference profile as `boss_voice.npy` (plain NumPy, written and read with `allow_pickle=False`, so loading the profile can never run code).

Voice commands are **fail-closed** (`voice_auth.is_authorized_speaker`): every
microphone buffer, in `main.py --continuous` (`suno`) and in the realtime
`rt_main.py` loop including barge-in audio, must be positively accepted by the
speaker verifier before it is transcribed or acted on. A missing or broken
SpeechBrain/torch install, no registered voice, a verifier error or any verdict
other than a real `True` means the audio is ignored. There is no environment
override (`NOVA_ALLOW_ANY` was removed). At startup NOVA checks the setup
(SpeechBrain/torch, a registered voice, a profile that loads with the model's
192-value size, and the speaker model itself, which is loaded once there) and
says when verification is not ready and why; typed commands in `main.py` keep
working. Only the
"stop/ruko" listener (which can only stop NOVA speaking) runs without
verification.

## Core Modules

| File | Responsibility |
| --- | --- |
| `main.py` | Main entry point for voice, continuous and text modes |
| `brain.py` | Model calls, context handling, response parsing and tool selection |
| `tools.py` | Desktop, browser, media, clipboard, memory and reminder operations |
| `suno.py` | Microphone capture, Whisper transcription and stop-command listening |
| `bolo.py` | Speech output, Edge-TTS playback and interruption handling |
| `wake.py` | Wake-word detection |
| `voice_id.py` | Voice registration and speaker verification |
| `browser_agent.py` | Browser automation. `close_browser` closes only the browser NOVA itself started for automation (a child of the NOVA process with a remote-debugging/automation flag); your own Chrome, Edge or Brave windows are never closed, and if `psutil` is missing nothing is closed. |
| `browser_prompt.py` | Browser task prompt construction |
| `memory.py` | Persistent facts and notes using SQLite |
| `reminders.py` | Reminder storage and watcher |
| `screen_watcher.py` | Periodic screen observation |
| `hud.py` | Floating desktop status display |
| `nova_startup.bat` / `nova_silent.vbs` / `nova_stop.bat` | Start NOVA with this folder's `.venv\Scripts\python.exe` (window titled "NOVA", `main.py` by absolute path; without a `.venv` it shows the setup commands instead of starting with the wrong Python); stop only the NOVA process trees started from this folder (no global window-title, python or browser kills). A NOVA started by an older `nova_startup.bat` (relative path) is not matched: close it once manually. |
| `nova_make_shortcuts.bat` | Double-click once: creates "NOVA Start" and "NOVA Stop" shortcuts on the Desktop that point to this folder's `nova_startup.bat` / `nova_stop.bat`. Only those two shortcut names are written (re-running overwrites them); nothing is started or stopped. Run it again after moving the folder. |
| `requirements.txt` | Python dependencies |
| `.github/workflows/python-check.yml` | GitHub Actions syntax validation |

## Tool Layer

### Desktop

- application and folder opening
- screenshot capture
- file search
- clipboard copy
- text typing
- workstation lock
- shutdown and restart commands

### Browser

- web search
- browser task automation
- browser closing
- YouTube search and playback
- Spotify search

### Media

- volume up, down and mute
- play and pause
- next and previous track

### Productivity

- reminders
- persistent facts
- notes

#### How reminder and calendar times are read

The same rules are used by reminders and by calendar events
(`comms_agent.calendar_add`):

| You say | NOVA schedules |
|---|---|
| `10 minute baad`, `in 2 hours 15 mins`, `1 ghanta 30 minute baad`, `aadha ghanta baad`, `dedh ghante baad`, `3 din baad` | that long from now |
| `shaam 7 baje`, `7 baje shaam`, `evening 7` | 19:00 (`shaam`, `kaam` or `naam` no longer count as "am") |
| `subah 9 baje`, `dopahar 1 baje`, `raat 9 baje` | 09:00, 13:00, 21:00 |
| `raat 12 baje`, `midnight`, `raat 2 baje` | 00:00, 00:00, 02:00 (the coming night) |
| `saadhe 5 baje`, `sawa 9`, `paune 1`, `dedh baje`, `dhai baje` | 5:30, 9:15, 12:45, 1:30, 2:30 |
| `5 baje` (no AM/PM, today) | the next 5 o'clock still ahead: 17:00 when said at 08:00, 05:00 tomorrow when said at 23:30 |
| `kal 9 baje`, `kal 5 baje` (later day, no AM/PM) | 7-11 = morning, 12 = noon, 1-6 = afternoon/evening |
| `kal subah 9 baje`, `kal shaam`, `parso 10 baje`, `day after tomorrow 4 pm` | that day (`kal shaam` = 18:00, `kal` alone = 09:00) |
| `5 pm`, `5:30 am`, `12 noon` | exactly that; am/pm needs an hour from 1 to 12 (`13 pm` is refused) |
| `17:00`, `5:30`, `07 baje` | 24-hour clock (a plain `HH:MM` or a leading zero is never moved by 12 hours) |
| `25 dec shaam 6 baje`, `25/12 10:30` (calendar) | that date, same clock rules |
| `next week 5 pm`, `agle hafte shaam 7 baje` (calendar) | 7 days from today at that time (`next week` alone keeps the current time) |
| `monday 5 baje`, `somvar ko shaam 7 baje`, `friday 10 am`, `shukravar` | the coming weekday, same later-day rules (`friday` alone = 09:00). Said on that weekday: today if the time is still ahead, otherwise next week |
| `agle monday 5 baje`, `next friday` | the next such weekday, never today |
| `roz subah 8 baje`, `daily 9 pm`, `har shaam 7 baje` | every day at that time (`roz 9 baje` = 9 AM, same 7-11 AM / 1-6 PM rule) |
| `har 2 ghante`, `har aadhe ghante`, `har 30 minute`, `hourly` | repeating from now (5 minutes to 24 hours) |
| `har monday 10 baje`, `every friday 5 pm` | every week on that day |
| `weekdays 9 baje`, `kaam wale din 9 baje` | Monday to Friday |

NOVA asks again instead of guessing when something does not fit: a number it
cannot place (`25 dec shaam 6 baje` as a reminder, `room 204 me 5 baje`), two
times, two different days (`aaj kal`), contradictions (`subah 9 pm`), a
named day whose time has already passed (`aaj 5 am` at noon), two weekdays
(`monday ya friday`), a weekday plus `kal`, or a date word it does not support
yet (short forms such as `mon`/`tue`, month names in reminders, `agle hafte`
in reminders - these are refused, never silently dropped). The
confirmation always repeats the exact date and time.

`reminders.json` is written atomically (temporary file + replace). If the file
cannot be read when NOVA starts, it is left untouched and moved aside to
`reminders.json.corrupt-<time>` before anything new is saved, so a damaged file
never silently wipes your reminders. One malformed entry (bad time or no
text) is skipped instead of stopping the other reminders. Each reminder is
saved as done only after it has been announced, so if NOVA closes while
several are due, the rest are announced on the next start.

### Communication

- email sending through a Gmail app password
- WhatsApp messages to a saved contact or by in-app chat search
- WhatsApp voice and video calls through the `whatsapp_call` tool
  (opens the chat with `search -> contact name -> enter`, then clicks the
  call button - pywinauto first, vision click as fallback). The contact name
  must match exactly: "Sam" never resolves to "Samir", and a name saved with
  different numbers is refused before WhatsApp is touched.

WhatsApp messages and replies are sent directly on a single command, with no
confirmation prompt, in normal, voice and agent mode. A reply requires an
explicit recipient (contact name or number); it never uses an implicit last
chat. Calls still require confirmation. Repeating a request is not
confirmation: explicitly answer yes or no. Cancellation takes priority over
ambiguous approval. Deleting matching calendar events, clearing reminders,
forgetting facts, and some UI actions also require confirmation.

What NOVA does directly and what it asks about first:

| Runs directly (no question) | Asks once ("haan" / "nahi") |
|---|---|
| Opening an app, folder or website by name (`notepad kholo`, `youtube kholo`) | Opening something given as a file path, file name or URI (`C:\...\x.exe`, `setup.bat`, `ms-settings:`) |
| Music and video (`koi gaana bajao` plays `latest hindi songs`; no "kaunsa gaana?" question), search, volume, screenshots | PC shutdown/restart/lock |
| Typing text, clicking buttons, menus, normal key presses | Typing that contains Enter/Tab, a button/menu/window with words such as Delete, Remove, Send, Submit, Pay, Buy, Order, Confirm, Logout, and Delete / Alt+F4 / Win+L key presses |
| Reminders, calendar entries, WhatsApp messages | Email, WhatsApp calls, deleting calendar events, clearing reminders, forgetting facts, drag & drop |

A single spoken "haan" approves: speech is never left in Urdu script (see
[Speech recognition](#speech-recognition)), and `haan`, `haan ji`, `ji`,
`theek hai`, `bilkul`, `हाँ` and `ہاں` all count.

Reminder and calendar times always come from your own words: the LLM's
version of the time is not trusted (it used to turn `kal shaam 7 baje` into
`kal 7 baje`, i.e. 07:00 AM). If NOVA cannot read one clear time from what you
said, it asks again instead of using the LLM's guess.

Agent mode refuses plans containing actions that the policy marks as blocked or
requiring confirmation; it does not automatically approve them. Ask for a
confirmation-required action separately through the normal command flow. If a
replan is blocked, earlier completed steps may already have taken effect. Policy
classifications are not a complete security sandbox: not every browser or UI
action is classified as confirmation-required.

Before pressing Enter, NOVA checks that the open chat's header exactly matches
the recipient (by-name path: the contact name; phone-number path: the saved name
or the number) and that the composer holds the message, all on the same
WhatsApp window that receives Enter. A saved number is used for a direct send
only when the contact name matches exactly ("Sam" never picks "Samir"; no exact
match -> the by-name path with its exact header check). Two exact entries with
different numbers are refused (nothing is sent; say the number instead).
Numbers keep their country code: `+1 415 555 2671` is never rewritten into an
Indian number; a number without `+` must be a 10-digit Indian number (or
`0`/`91` + 10 digits), anything else is refused. `save contact` stores the full
number with its country code (`+919876543210`, `+14155552671`) and refuses a
number it would have to guess. Contacts saved by older versions hold only the
last 10 digits (a foreign country code may be lost), so that number is not used:
NOVA tries the verified by-name path and, if that fails, asks you to save the
contact again with its country code. If any
check fails, Enter is not pressed and NOVA says the message was not sent. NOVA
says "bhej diya" only after the composer empties, which means WhatsApp accepted
the message; delivery ticks are not checked (offline, it can still be queued).
If a send cannot be verified *after* Enter, it may still have been sent; NOVA
reports that uncertainty. `auto_send: false` only prepares the draft. See
`docs/WHATSAPP_HARDENING.md`.

### Telegram bridge safety

The optional Telegram bridge requires `TELEGRAM_BOT_TOKEN` and a positive
numeric `TELEGRAM_CHAT_ID` belonging to the authorized user. It refuses to
start when the chat ID is missing or invalid, and accepts commands only when
both the sender ID and the private chat ID match. Group and channel chats are
not supported. Do not share the bot token or configure a group as the allowed
chat. This access check is not a complete sandbox: commands can still invoke
NOVA's desktop and network capabilities. Review the remaining security risks
before enabling the bridge.

## Installation

NOVA is primarily intended for Windows 10 and Windows 11.

### Requirements

- Windows 10 or Windows 11
- **Python 3.11 or 3.12** (3.12 recommended). Python 3.13 and 3.14 are not
  supported yet: `rapidocr-onnxruntime` (screen OCR) has no build for them, so
  `pip install -r requirements.txt` fails with
  `No matching distribution found for rapidocr-onnxruntime`.
- working microphone
- speakers or headphones
- enough RAM for Whisper inference
- internet access for cloud model calls, Edge-TTS and browser-related features when enabled

Clone the repository:

```bash
git clone https://github.com/Pappu246/nova-assistant.git
cd nova-assistant
```

Create a virtual environment with Python 3.12 (`py -0` lists the installed
versions; install 3.12 with `winget install Python.Python.3.12` if it is missing):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
```

`nova_startup.bat` (and the "NOVA Start" shortcut) runs NOVA with
`.venv\Scripts\python.exe` from this folder, so the packages must be installed
into this `.venv`.

Install the current requirements:

```powershell
pip install -r requirements.txt
```

For the local model fallback, install Ollama and pull the configured model:

```powershell
ollama pull llama3.2
```

If using the Groq route, configure the API key:

```powershell
setx GROQ_API_KEY "your_key"
```

Restart the terminal after changing environment variables with `setx`.

## Running

### Voice mode

```powershell
python main.py
```

### Continuous mode

Continuous mode listens for commands without requiring the wake word for every command.

```powershell
python main.py --continuous
```

### Text mode

Useful for testing the decision and tool layers without microphone input.

```powershell
python main.py --text
```

### Voice registration

```powershell
python voice_id.py
```

## Example Commands

```text
time kya hai
chrome kholo
screenshot lo
volume badhao
youtube pe Kesariya bajao
whatsapp pe Pinkesh ko message karo hello
Pinkesh ko call karo
Pinkesh ko video call karo
google pe weather Delhi search karo
5 minute baad yaad dilana chai peena
kal shaam 7 baje yaad dilana dawai leni hai
mera naam Pappu hai
mera naam kya hai
mere notes dikhao
browser mein Google kholo
monday shaam 7 baje yaad dilana meeting
volume 40 kar do
brightness kam karo
battery kitni hai
2000 ka 15 percent
5 km kitne mile
10 minute ka timer lagao
aaj kaunsa din hai
christmas me kitne din baaki
bluetooth settings kholo
```

### More things to say

```text
har 2 ghante paani peene ki yaad dilana
roz subah 8 baje dawai yaad dilana
chai wala reminder hatao
subah 6 baje ka alarm laga do
shopping list me doodh, anda aur bread daalo
meri shopping list batao
doodh list se hata do
new york me kitne baje hain
100 dollar kitne rupaye
stopwatch start karo / stopwatch kitni hui
sikka uchhalo / dice roll karo
password bana do
internet chal raha hai / mera ip kya hai
desktop dikhao / window left side karo
dark mode on karo
good morning
last download kholo
clipboard padho
tum kya kya kar sakte ho
```

```text
15 august me kitne din baaki hain / 10 din baad kya date hogi
26 january 2027 ko kaunsa din hai / 1995 me paida hua to umar kitni
10 lakh ka loan 9% pe 5 saal emi / 1000 pe 18% gst / 2000 pe 30% discount
1200 ka bill 4 logon me baanto / 1 lakh ki fd 7% pe 3 saal / 5000 mahina sip 12% 10 saal
mera weight 70 kg height 5 feet 8 inch bmi
200 rupaye chai pe kharch kiye / aaj ka kharcha / is mahine ka kharcha / aakhri kharcha hatao
maine 2 glass paani piya / aaj kitna paani piya / maine exercise kar li / roz 10 glass paani ka goal
rahul ka birthday 5 march hai / aaj kiska birthday hai / rahul ka birthday kab hai
focus mode on karo / 50 minute ka focus mode / focus mode band karo
eye care mode on karo / paani peene ki yaad dilate rehna
ek joke sunao / paheli pucho / motivate karo / koi fact batao / 7 ka pahada
pc slow kyun hai / temp files saaf karo
dheere bolo / tez bolo / normal speed me bolo / female voice karo / male awaaz lagao
dobara bolo / kya kaha
bluetooth on karo / bluetooth band karo / wifi off karo
pc ko sleep karo / pc lock karo (both ask once)
dark mode karo phir light mode karo / paheli pucho phir jawab batao
```

Hinglish spellings and Devanagari are understood the same way (`hinglish.py`):
`5 bhaje` / `5 bje` = `5 baje`, `har paanch minute` = `har 5 minute`,
`do glass` = `2 glass`, `hajaar` = `hazaar`, `bandh` = `band`, and
`मैंने दो गलास पानी पिया` = `maine 2 glass paani piya`. Two or more short
commands joined with `phir` / `aur phir` / `then` run one after the other
when every part is an instant command; otherwise the whole sentence goes to
the LLM. On standby, a real command (`temp files saaf karo`) wakes NOVA up and
is carried out. Only a short `stop` / `ruko` / `bas karo` stops NOVA -
`stop watch start karo` is a command. If edge-tts drops the connection NOVA
tries once more and then speaks offline (pyttsx3 if installed, else Windows
SAPI). `=` is read as "barabar".

Expenses, habits and birthdays are kept in `trackers.json`, voice choices in
`nova_settings.json` (both next to NOVA, ignored by git; a damaged file is
moved aside, never overwritten). Today's birthdays are announced once at
start-up and in "good morning". `temp files saaf karo` asks once and only
deletes files older than a day from your own TEMP folder - it never follows
links out of it. "PC ko sleep karo" goes to the PC; "so jao" puts NOVA on
standby.

Safety: `last download kholo` opens documents/media only - a program
(`.exe`, `.bat`, scripts) is just shown in Explorer, never run. The password
is copied to the clipboard and never spoken. Emptying a list, the Recycle Bin
or putting the PC to sleep asks once. Battery alerts (20%, 10%, full) can be
turned off with `NOVA_SYSTEM_WATCH=0`. `NOVA_CITY` sets the briefing's
weather city (default Jaipur).

### Instant commands (work without internet)

`fast_router.py` answers short, unambiguous commands directly - time, date,
volume (exact level, up/down, mute), next/previous/pause, screenshot, battery
/ CPU / RAM, brightness, timers, Windows settings pages, known apps
(`notepad kholo`), maths and unit conversion. The whole sentence must match;
anything longer or unclear goes to the LLM exactly as before. It never
produces delete/send/call/shutdown actions; `pc ko sleep karo`, `pc lock
karo` and `temp files saaf karo` are routed but still ask once. Set `NOVA_FAST_ROUTER=0` to turn
it off.

### Offline brain (optional)

If Groq or the internet is down, NOVA can answer through a local
[Ollama](https://ollama.com) model: install Ollama, run
`ollama pull llama3.2:3b`, then set `NOVA_OLLAMA_MODEL=llama3.2:3b`
(for example in `nova_startup.bat` or with `setx`). Without that variable
nothing changes.

### Confirmation only once

Irreversible actions (shutdown, email, call, delete) ask once. If NOVA's
previous message already asked about that same action and target ("'meeting'
wala event delete karun?") a single "haan" runs it - it is not asked again.
Refusals are understood in Latin, Devanagari and Urdu script (`nahi`,
`नहीं`, `نہیں`).

## Configuration

### Model routing

When a gpt-oss model answers with "Tool choice is none, but model called a
tool" (or hits a 429), NOVA runs that tool if it is one of its own, otherwise
retries once with a no-tools reminder, then tries the next model
(`think.GROQ_FALLBACK2 = "llama-3.3-70b-versatile"`) before "Brain fail".

Edit the model constants in `brain.py`:

```python
GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_FALLBACK = "openai/gpt-oss-20b"
OLLAMA_MODEL = "llama3.2"
```

### Text-to-speech

Edit the voice configuration in `bolo.py`:

```python
EDGE_VOICE = "hi-IN-MadhurNeural"
EDGE_RATE = "+5%"
EDGE_PITCH = "+0Hz"
```

### Microphone

NOVA records from the Windows default microphone. To use another one, set
`NOVA_MIC_DEVICE` to its index or part of its name, then restart the terminal:

```powershell
.venv\Scripts\python.exe -c "import sounddevice as sd; print(sd.query_devices())"
setx NOVA_MIC_DEVICE "Realtek"     # or the index, e.g. "1"
```

An unknown value falls back to the default microphone (with a message), and
voice registration (`voice_id.py`) uses the same setting.

### Speech recognition

Whisper first detects the language. If it decides on anything other than
English or Hindi (Hinglish was sometimes detected as Urdu and written in
Arabic script, so a spoken `haan` was not understood and NOVA searched YouTube
for Urdu text), the same audio is transcribed again as Hindi. Common Devanagari
words, including time words (`शाम`, `बजे`, `कल`, `मिनट` ...) and `हाँ`/`नहीं`,
are converted to Latin as whole words. Text still in Arabic/CJK script is
ignored instead of being executed.

### Wake word

Wake-word sensitivity is configured in `wake.py`:

```python
THRESHOLD = 0.30
```

### Voice profile

Run:

```powershell
python voice_id.py
```

The registration flow stores the local reference voice as `boss_voice.npy`
(atomic write, owner-only permissions via `file_security`, read back after
saving). The voice print is biometric data: if the permissions cannot be
restricted (for example `icacls` fails on Windows), nothing is saved and
registration reports FAIL. The temporary file is restricted while it is still
empty, so the voice print is never readable by other accounts, not even
briefly. `.npy` files are parsed header-first (float array of exactly 192
values, no objects), so a crafted header cannot trigger a huge allocation.

Upgrading from an older NOVA that saved `boss_voice.pkl`: you do not need to
register again. On the first start the old file is read once through a
restricted loader that can only rebuild a plain NumPy array (anything else,
for example a pickle that tries to call `os.system`, is refused), saved as
`boss_voice.npy`, and renamed to `boss_voice.pkl.migrated` (owner-only; if
that copy cannot be protected it is deleted instead). After that the pickle
is never loaded. If the new file cannot be saved, the old profile is used for
that run and the conversion is tried once more on the next start. If the old file is refused or damaged, NOVA says so
at startup and asks you to run `python voice_id.py`. Once `boss_voice.npy`
exists it always wins; a damaged `.npy` never falls back to the old pickle.
Until a voice is registered (and SpeechBrain is installed), NOVA ignores all
spoken commands and tells you so at startup.

A voice counts as yours only when its similarity to the registered print is
above **0.40** (it was 0.25, which let other people through: on a real PC the
owner scored 0.50-0.68 and other people 0.17-0.34). Every check prints
`[voice_id] similarity: ...` with the limit. `NOVA_VOICE_THRESHOLD` can make
the check stricter (e.g. `setx NOVA_VOICE_THRESHOLD 0.45`), never looser:
values below 0.40 are ignored. If your own commands start getting rejected,
register again in your usual place and distance from the microphone
(`python voice_id.py`) instead of lowering the limit.

### Email credentials

The password is resolved from exactly two places, in this order:

1. `NOVA_GMAIL_ADDRESS` / `NOVA_GMAIL_APP_PASSWORD` environment variables
2. the OS credential store (Windows Credential Manager via the optional `keyring`
   package, service name `nova-assistant`)

**`comms_config.json` is never a password source.** The Gmail *address* may be
read from it (an address is not a secret), but an `app_password` key in that
file is ignored: it is not returned, not logged, and not deleted. If one is
present NOVA prints a one-time notice on stderr telling you how to migrate it.
`get_email_credentials()` therefore reports only `env`, `keyring` or `missing` -
there is no `config` source at all.

Environment support is retained on purpose (useful for CI and for a machine
where you do not want a stored credential), with two consequences: an env
password always wins over the credential store, and `setup_gmail_keyring.py
--check` / `--test-auth` refuse to treat an env-sourced password as proof that
the credential store works.

`comms_config.example.json` shows the file layout. Do not commit
`comms_config.json`; it is already in `.gitignore`, and NOVA never prints the
password in replies, logs or error messages (`comms_agent.redact_secrets`).

### Storing the App Password (recommended)

```powershell
pip install keyring
python setup_gmail_keyring.py              # prompts, input hidden
python setup_gmail_keyring.py --check      # verify, prints no secret
python setup_gmail_keyring.py --test-auth  # SMTP login only, sends nothing
```

The script stores the password in the OS credential store under service
`nova-assistant` and account `<your gmail address, lower-cased>` - exactly what
`comms_agent.KEYRING_SERVICE` / `_keyring_get()` read. It never writes the
password to a file, a log or the screen, and it fails instead of falling back
to plaintext if no credential store is available. Only the address (not a
secret) is written to `comms_config.json` so NOVA can find the entry; if that
file is corrupt it is left untouched rather than overwritten.

### One setup path, two ways to reach it

There is exactly **one** credential writer: `setup_gmail_keyring.py`. The
spoken/typed NOVA command ("setup email ...") calls the same function, so both
routes get the same backend gate, the same transactional order and the same
rollback. Nothing else in NOVA writes a Gmail credential - there is no second,
weaker path.

Both routes run the same ten steps, in this order:

1. validate the address and the App Password (before any side effect),
2. identify the backend and **pin** it for the whole transaction,
3. probe the pinned backend with a throwaway entry,
4. pre-flight `comms_config.json`,
5. confirm the address NOVA will actually look up,
6. capture the previous credential,
7. write the new one through the pinned backend,
8. read it back and compare (`hmac.compare_digest`),
9. update the non-secret address,
10. verify NOVA's own lookup - and only then report success.

Backend validation happens **before** any credential write:

- `keyring.backends.fail`, `keyring.backends.null` and every `keyrings.alt`
  backend (plaintext *and* the reversible "encrypted" one) are refused,
- `ChainerBackend` is inspected **recursively** - if any backend reachable in
  the chain is unsafe, the whole chain is refused,
- **on Windows only the genuine `WinVaultKeyring` (Windows Credential Manager)
  is accepted**. This is decided by **class identity**, not by name: a backend
  whose module or class merely *contains* the string `WinVaultKeyring` is
  refused, and so is a subclass. A SecretService / kwallet / macOS backend is
  refused rather than silently used,
- an empty chain, an unidentifiable backend or a cycle in the chain is refused.

The script then performs a set → get → delete round trip on a **unique**
throwaway probe entry (one per run, so two setups cannot collide) before it
touches your real password. The probe's removal is **verified**: if the entry
cannot be confirmed gone, the backend is reported as unusable instead of
"clean".

`--check` and `--test-auth` must **both** pass: the first proves the value is
read from the credential store, the second proves Gmail accepts it. Neither
sends an email.

### If a legacy plaintext `app_password` is still in the file

It is ignored. Gmail cannot authenticate from it, and `--check` / `--test-auth`
will correctly fail until the password is in the credential store. Move it once:

```powershell
python setup_gmail_keyring.py                 # stores it in Credential Manager
python setup_gmail_keyring.py --purge-plaintext   # optional: also delete the old key
```

Without `--purge-plaintext` the old key stays where it is: deleting a field from
your configuration without being asked is not something NOVA does. Once the
password is in the credential store, delete it yourself (or use the flag above).

### Setups that involve a broken `comms_config.json`

A stored password whose address NOVA cannot read is an *orphan* credential, so
the setup is transactional and validates the file **before** writing anything:

| Situation | Result |
| --- | --- |
| file missing or valid | address is written, credential stored, then verified |
| file malformed, `NOVA_GMAIL_ADDRESS` set | credential stored, file left **byte-for-byte** untouched |
| file malformed, no env address | **aborts before storing**, file untouched |
| `--no-config`, address reachable elsewhere | no file write, credential verified |
| `--no-config`, address unreachable | aborts before storing |
| any late failure (read-back, config write, verification) | the keyring entry is **rolled back** to its previous state |

Success is reported only for a complete run. A partial run returns `ok is False`
and says what was rolled back.

### What if Windows Credential Manager is unavailable

The setup script refuses rather than falling back to a plaintext file. In that
case:

1. `python -c "import keyring; print(keyring.get_keyring())"` - if this prints
   `keyring.backends.fail.Keyring` or `keyring.backends.null.Keyring`, the
   `keyring` package could not find a usable backend.
2. Make sure you are **not** running inside Windows Sandbox, a service account
   with no user profile, or an elevated session with a *different* user than the
   one that will run NOVA. Windows Credential Manager is per-user.
3. Confirm the `keyring` version is current: `pip install --upgrade keyring`.
4. If you genuinely cannot get a credential store, use the environment instead:
   set `NOVA_GMAIL_ADDRESS` and `NOVA_GMAIL_APP_PASSWORD` for the user that runs
   NOVA. That is supported on purpose, but it means the password lives in the
   process environment, and `--check` / `--test-auth` will not pass by design.

### Replacing a credential safely

`python setup_gmail_keyring.py` is the supported way to replace an App Password.
It is transactional: the new value is written, read back and compared, the
address is updated and NOVA's own lookup is verified. If **any** of that fails,
the previous credential is restored - so a run that fails does not leave you
with a broken Gmail setup.

Two failure behaviours worth knowing:

- if the address is the **same** as before and a later step fails, your
  previously working password is put back, not lost;
- if another process changed the keyring entry while the setup was running,
  that other change is left alone and the run says so instead of overwriting it.

The old password is never shown, echoed or logged during any of this.

### Using environment variables instead

**Windows Credential Manager is the recommended way to store the App Password.**
The environment is an alternative for advanced deployments, and it is **not
equivalent** to the credential store.

Do **not** put a Gmail App Password into your persistent user environment. A
permanently stored user variable is readable by every process running as you,
inherited by child processes, and easy to leak into logs or screen shares. That
is strictly weaker than Credential Manager, which encrypts the value per user.

If you must inject the secret through the environment - for example inside a
container or a service - let a secure runtime or secret manager supply it to
just the NOVA process, never a persistent user variable:

```powershell
# Session-only, and only for this shell. Prefer Credential Manager.
$env:NOVA_GMAIL_ADDRESS = "you@gmail.com"
$env:NOVA_GMAIL_APP_PASSWORD = "<inject from your secret manager>"
```

An environment password **outranks** the credential store, so `--check` and
`--test-auth` deliberately refuse to treat an env-sourced password as proof that
Credential Manager works. If you ask NOVA to set up email while
`NOVA_GMAIL_APP_PASSWORD` is set, it will tell you which source wins and how to
switch to keyring storage - it will **not** claim it saved your password to the
credential store.

### Testing the credential

```powershell
python setup_gmail_keyring.py --check      # does NOVA read it from the store?
python setup_gmail_keyring.py --test-auth  # does Gmail accept it? sends nothing
```

`--check` only reads. `--test-auth` performs an SMTP login and **never sends a
message**. Both refuse to pass on an environment-sourced password.

> `comms_agent.py` has no command-line interface for testing authentication.
> `python comms_agent.py --test-auth` is **not** a supported command - use
> `python setup_gmail_keyring.py --test-auth`.

### Troubleshooting failed authentication

| Symptom | Meaning |
| --- | --- |
| `--check` says *no Gmail address configured* | Set `NOVA_GMAIL_ADDRESS` or re-run the script without `--no-config`. |
| `--check` says *plaintext app_password ... ignored* | The password is only in the config file. Run `python setup_gmail_keyring.py` to move it into Credential Manager. |
| `--check` says *resolved from the environment* | A leftover `NOVA_GMAIL_APP_PASSWORD` is set. Unset it for the check. |
| `--test-auth` says *Gmail rejected the App Password* | The password is wrong, revoked, or belongs to another account. Create a new App Password, then re-run the setup script. |
| `--test-auth` reports an SSL or timeout error | Network, proxy or TLS interception. No credential problem. |
| The script says *backend is not usable* | See the section above; nothing was saved. |
| The script says *the probe entry could not be removed* | The store would not clean up the throwaway entry. Nothing of yours was saved; remove the named probe account manually and check that Credential Manager is healthy. |
| The script says *changed on disk* | `comms_config.json` was edited during the run. It was **not** overwritten and your credential was rolled back. Re-run it. |
| The script says *would be an orphan* | The address being stored is not the address NOVA will read (an env address disagrees, or the file is corrupt with no env address). Fix the address situation first - nothing was stored. |
| NOVA replies *environment variable set hai ... keyring mein bhi nahi save kiya* | An env password is winning. Unset it and re-run the setup script to store in Credential Manager. |

Nothing above ever prints the password; every diagnostic reports only the
*source*, the *account* and *which step* refused.

### What is actually verified

The unit suite (Linux CI and locally) exercises the full logic - retrieval
precedence, transactional storage, rollback, backend rejection, SMTP
isolation - against **mocked** credential stores and a **fake** SMTP server. It
does not and cannot prove that Windows Credential Manager behaves the same way.

The following are **only** verified on a real Windows 11 machine by running the
manual sequence in `WINDOWS_READINESS_REPORT.md` / the section below:

- that `keyring` selects `WinVaultKeyring`,
- that the entry really appears in Credential Manager (`cmdkey /list`),
- that a real Gmail App Password authenticates over SMTP.

Until you have run those three checks on Windows, treat the Windows path as
unverified.

Protection on disk is handled by `file_security.py`: `os.chmod(0o600)` is a
POSIX concept and does almost nothing on Windows, so on Windows the file also
gets

```text
icacls <file> /inheritance:r /grant:r <you>:(F)
```

run as an argv list (no shell). The same helper protects `boss_voice.npy`.

If you ever stored the app password in a tracked file, in a chat log or in a
screenshot, revoke it at <https://myaccount.google.com/apppasswords> and create
a new one - removing the file from the working tree does not remove it from git
history.


## Safety and Host Control

NOVA can execute real operations on the Windows machine.

Actions such as:

- opening applications
- typing text
- controlling media
- locking Windows
- taking screenshots
- interacting with websites
- scheduling shutdown or restart

affect the host system directly.

For this reason, NOVA should be treated as a personal desktop automation program rather than a sandboxed application. Review commands before using continuous or unattended operation.

## Development

The repository includes a GitHub Actions workflow:

```text
.github/workflows/python-check.yml
```

The current workflow validates Python syntax for:

```text
main.py
brain.py
tools.py
```

Run the same check locally:

```powershell
python -m py_compile main.py brain.py tools.py
```

## Project Structure

```text
nova-assistant/
|
+-- .github/
|   +-- workflows/
|       +-- python-check.yml
|
+-- docs/
|   +-- nova-workflow.svg
|   +-- nova-hud.svg
|
+-- main.py
+-- brain.py
+-- tools.py
+-- suno.py
+-- bolo.py
+-- wake.py
+-- voice_id.py
+-- browser_agent.py
+-- browser_prompt.py
+-- screen_watcher.py
+-- memory.py
+-- reminders.py
+-- hud.py
+-- nova_startup.bat
+-- nova_stop.bat
+-- nova_silent.vbs
+-- nova_make_shortcuts.bat
+-- requirements.txt
+-- README.md
```

## Roadmap

The codebase already contains the main building blocks for a desktop assistant. The next development areas are focused on reliability, packaging and broader integrations.

```text
Current
  |
  +--> Reliability and error handling
  |
  +--> More robust browser automation
  |
  +--> Better screen-based control
  |
  +--> Additional productivity integrations
  |
  +--> Device / companion support
  |
  +--> Mobile interface
  |
  +--> Installer and background service
```

## License

MIT

## Author

Built and maintained by [Pappu246](https://github.com/Pappu246).

Repository:

https://github.com/Pappu246/nova-assistant
