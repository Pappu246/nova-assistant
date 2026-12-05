"""PC helpers: what is slowing the PC, temp-file cleanup, NOVA's voice settings.

"PC slow kyun hai", "kaunsa app zyada RAM le raha hai"  -> top_processes
"temp files saaf karo"                                  -> clean_temp (asks once)
"dheere bolo", "thoda tez bolo", "normal speed"         -> set_voice_speed
"female voice karo", "male voice"                       -> set_voice
"""
import os
import re
import tempfile
import time

from json_store import JsonStore

# ========================================================= top_processes ==

_IGNORE = {"system idle process", "idle", "system", "registry", "memory compression", "secure system"}


def _proc_rows(sample_cpu=True):
    """[(name, rss_bytes, cpu_percent)] for all processes."""
    import psutil
    procs = []
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            if sample_cpu:
                p.cpu_percent(None)
            procs.append(p)
        except Exception:
            pass
    if sample_cpu:
        time.sleep(0.6)
    rows = []
    for p in procs:
        try:
            name = (p.info.get("name") or "").strip()
            mem = p.info.get("memory_info")
            cpu = p.cpu_percent(None) if sample_cpu else 0.0
            rows.append((name, getattr(mem, "rss", 0) or 0, cpu or 0.0))
        except Exception:
            pass
    return rows


def _pretty(name):
    n = re.sub(r"\.exe$", "", name, flags=re.I)
    return {"msedge": "Edge", "chrome": "Chrome", "code": "VS Code", "explorer": "File Explorer",
            "firefox": "Firefox", "whatsapp": "WhatsApp", "python": "Python (NOVA)",
            "pythonw": "Python", "msmpeng": "Windows Defender", "searchhost": "Windows Search",
            "discord": "Discord", "spotify": "Spotify", "teams": "Teams", "ms-teams": "Teams"}.get(n.lower(), n)


def _size(b):
    gb = b / (1024 ** 3)
    return ("%.1f GB" % gb) if gb >= 1 else ("%d MB" % round(b / (1024 ** 2)))


def top_processes(args=None, rows=None, mem_percent=None, cpu_count=None):
    """Args: {by: ram|cpu|both}. Groups processes by app (Chrome's 20
    processes count as one)."""
    a = args if isinstance(args, dict) else {"by": str(args or "")}
    by = str(a.get("by") or "both").lower()
    try:
        if rows is None:
            rows = _proc_rows(sample_cpu=by != "ram")
        if mem_percent is None or cpu_count is None:
            import psutil
            mem_percent = psutil.virtual_memory().percent if mem_percent is None else mem_percent
            cpu_count = (psutil.cpu_count() or 1) if cpu_count is None else cpu_count
    except Exception as e:
        return "Boss, process list nahi mili (psutil?): " + str(e)[:60]
    apps = {}
    for name, rss, cpu in rows:
        if not name or name.lower() in _IGNORE:
            continue
        key = _pretty(name)
        r, c = apps.get(key, (0, 0.0))
        apps[key] = (r + rss, c + cpu)
    if not apps:
        return "Koi process nahi mila."
    out = []
    if by in ("ram", "memory", "both"):
        top = sorted(apps.items(), key=lambda x: -x[1][0])[:4]
        out.append("Sabse zyada RAM: " + ", ".join("%s %s" % (n, _size(v[0])) for n, v in top)
                   + ". Kul RAM use %d%%." % round(mem_percent))
    if by in ("cpu", "both"):
        top = [x for x in sorted(apps.items(), key=lambda x: -x[1][1]) if x[1][1] >= 1][:3]
        if top:
            out.append("Sabse zyada CPU: " + ", ".join(
                "%s %d%%" % (n, round(v[1] / max(1, cpu_count))) for n, v in top) + ".")
        else:
            out.append("CPU abhi free hai.")
    if mem_percent >= 85:
        out.append("RAM kaafi bhari hai - jo app use nahi ho raha use band kar do, PC tez ho jayega.")
    return " ".join(out)


# ============================================================= clean_temp ==

def _temp_folder():
    return os.environ.get("TEMP") or os.environ.get("TMP") or tempfile.gettempdir()


def _safe_temp(folder):
    """Only a real temp folder - never home, a drive root or a system folder."""
    if not folder:
        return False
    p = os.path.normcase(os.path.realpath(folder))
    base = os.path.basename(p.rstrip("\\/")).lower()
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    if p == home or p == os.path.dirname(p) or len(p) < 4:
        return False
    return base in ("temp", "tmp")


def _is_link(path):
    try:
        if os.path.islink(path):
            return True
        isj = getattr(os.path, "isjunction", None)          # Python 3.12+
        return bool(isj and isj(path))
    except OSError:
        return True


def clean_temp(args=None, folder=None, now=None, min_age_hours=24):
    """Deletes files older than a day from the user's TEMP folder. Files in
    use and anything that is not a plain file are skipped."""
    folder = folder or _temp_folder()
    if not _safe_temp(folder):
        return "Boss, temp folder safe nahi laga (%s), kuch delete nahi kiya." % folder
    cutoff = (now or time.time()) - min_age_hours * 3600
    freed = files = skipped = 0
    walked = []
    for root, dirs, names in os.walk(folder, topdown=True, followlinks=False):
        # never step into a link/junction - it can point outside TEMP
        dirs[:] = [d for d in dirs if not _is_link(os.path.join(root, d))]
        walked.append((root, names))
    for root, names in reversed(walked):
        for n in names:
            path = os.path.join(root, n)
            try:
                st = os.lstat(path)
                if os.path.islink(path) or st.st_mtime > cutoff:
                    continue
                os.remove(path)
                freed += st.st_size
                files += 1
            except OSError:
                skipped += 1
        if root != folder:
            try:
                if not os.listdir(root) and os.lstat(root).st_mtime <= cutoff and not _is_link(root):
                    os.rmdir(root)
            except OSError:
                pass
    if not files:
        return "Temp folder pehle se saaf hai (purani files nahi mili)."
    msg = "Temp saaf: %d files hatayi, %s jagah khali hui." % (files, _size(freed))
    if skipped:
        msg += " %d files use me thi, unhe chhod diya." % skipped
    return msg


# ========================================================= voice settings ==

SETTINGS_PATH = os.environ.get("NOVA_SETTINGS_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "nova_settings.json")

_SPEEDS = {"slow": "-15%", "normal": None, "fast": "+20%", "very_fast": "+35%"}
_VOICES = {"male": "hi-IN-MadhurNeural", "female": "hi-IN-SwaraNeural"}


def _settings():
    data, ok = JsonStore(SETTINGS_PATH, "settings").load()
    return data if ok else {}


def _update(**kw):
    st = JsonStore(SETTINGS_PATH, "settings")
    with st.lock:
        data, ok = st.load()
        data = data if ok else {}
        for k, v in kw.items():
            if v is None:
                data.pop(k, None)
            else:
                data[k] = v
        return st.save(data, load_ok=ok)


def edge_rate(default):
    """Speech rate for edge-tts: Boss's choice or the module default."""
    r = _settings().get("edge_rate")
    return r if isinstance(r, str) and re.fullmatch(r"[+-]\d{1,2}%", r) else default


def edge_voice(default):
    v = _settings().get("edge_voice")
    return v if v in _VOICES.values() else default


def set_voice_speed(args):
    """Args: {speed: slow|normal|fast|very_fast}."""
    a = args if isinstance(args, dict) else {"speed": str(args or "")}
    s = str(a.get("speed") or "").lower().strip()
    s = {"dheere": "slow", "dheema": "slow", "dhire": "slow", "aaram": "slow", "slower": "slow",
         "tez": "fast", "jaldi": "fast", "faster": "fast", "default": "normal", "theek": "normal"}.get(s, s)
    if s not in _SPEEDS:
        return "Speed kaunsi? slow, normal ya fast."
    ok = _update(edge_rate=_SPEEDS[s])
    text = {"slow": "Theek hai Boss, ab main aaram se bolunga.", "normal": "Normal speed pe aa gaya.",
            "fast": "Theek hai, ab thoda tez bolunga.", "very_fast": "Ab kaafi tez bolunga!"}[s]
    return text if ok else text + " (setting save nahi hui)"


def set_voice(args):
    """Args: {voice: male|female}."""
    a = args if isinstance(args, dict) else {"voice": str(args or "")}
    v = str(a.get("voice") or "").lower().strip()
    v = {"ladki": "female", "aurat": "female", "lady": "female", "woman": "female", "girl": "female",
         "ladka": "male", "aadmi": "male", "man": "male", "boy": "male", "mard": "male"}.get(v, v)
    if v not in _VOICES:
        return "Kaunsi awaaz? male ya female."
    ok = _update(edge_voice=_VOICES[v])
    text = "Awaaz badal di - ab nayi awaaz me bolunga." if v == "female" else "Purani male awaaz wapas aa gayi."
    return text if ok else text + " (setting save nahi hui)"


# ============================================================== radios ==
# Bluetooth / Wi-Fi on-off through the Windows Runtime Radio API (the same
# switch as the Action Center). Needs Windows PowerShell 5.1 (powershell.exe).
_RADIO_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
Function Await($WinRtTask, $ResultType) {
  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
  $netTask = $asTask.Invoke($null, @($WinRtTask))
  $netTask.Wait(-1) | Out-Null
  $netTask.Result
}
[Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
[Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r = $radios | Where-Object { $_.Kind -eq '__KIND__' } | Select-Object -First 1
if (-not $r) { Write-Output 'NO_RADIO'; exit 0 }
$res = Await ($r.SetStateAsync('__STATE__')) ([Windows.Devices.Radios.RadioAccessStatus])
Write-Output ('RESULT=' + $res)
"""
_RADIO_KINDS = {"bluetooth": ("Bluetooth", "Bluetooth"), "wifi": ("WiFi", "Wi-Fi")}
_ON_WORDS = {"on", "chalu", "start", "enable", "true", "1", "kholo", "laga", "lagao", "jalao"}
_OFF_WORDS = {"off", "band", "bandh", "stop", "disable", "false", "0", "hatao", "bujhao"}


def radio_toggle(args, runner=None, system=None):
    """Args: {radio: bluetooth|wifi, state: on|off}. Turns the radio on/off."""
    import platform
    import subprocess
    a = args if isinstance(args, dict) else {"radio": "bluetooth", "state": str(args or "")}
    radio = str(a.get("radio") or a.get("device") or "bluetooth").lower().replace("-", "").replace(" ", "")
    radio = {"bt": "bluetooth", "blutooth": "bluetooth", "wi fi": "wifi", "wireless": "wifi"}.get(radio, radio)
    state = str(a.get("state") or a.get("action") or "").lower().strip()
    if radio not in _RADIO_KINDS:
        return "Boss, sirf Bluetooth ya Wi-Fi on/off kar sakta hoon."
    if state in _ON_WORDS:
        state = "On"
    elif state in _OFF_WORDS:
        state = "Off"
    else:
        return "Boss, %s on karna hai ya off?" % _RADIO_KINDS[radio][1]
    kind, label = _RADIO_KINDS[radio]
    word = "on" if state == "On" else "off"
    if (system or platform.system()) != "Windows":
        return "Boss, %s %s sirf Windows pe hota hai." % (label, word)
    script = _RADIO_PS.replace("__KIND__", kind).replace("__STATE__", state)
    run = runner or subprocess.run
    try:
        out = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                  capture_output=True, text=True, timeout=25)
        text = (getattr(out, "stdout", "") or "") + (getattr(out, "stderr", "") or "")
    except Exception as e:
        text = "ERROR " + str(e)
    if "RESULT=Allowed" in text:
        return "%s %s kar diya Boss." % (label, word)
    if "NO_RADIO" in text:
        return "Boss, is PC me %s radio nahi mila." % label
    if "DeniedByUser" in text or "DeniedBySystem" in text:
        reason = ("Windows ne permission nahi di - Settings > Privacy > Radios me apps ko allow karo."
                  if "DeniedByUser" in text else "Windows ne mana kar diya (shayad Airplane mode on hai).")
        return "Boss, %s %s nahi hua: %s" % (label, word, reason)
    try:
        import skills
        skills.open_settings({"page": radio})
        return "Boss, %s seedha %s nahi ho paya, isliye settings khol di - wahan toggle dabao." % (label, word)
    except Exception:
        return "Boss, %s %s nahi ho paya." % (label, word)


PC_TOOLS = {
    "radio_toggle": radio_toggle,
    "top_processes": top_processes,
    "clean_temp": clean_temp,
    "set_voice_speed": set_voice_speed,
    "set_voice": set_voice,
}

PC_SPECS = {
    "radio_toggle": "Turn Bluetooth or Wi-Fi ON/OFF. Args: {radio: bluetooth|wifi, state: on|off}. USE FOR 'bluetooth on karo'.",
    "top_processes": "Which apps use most RAM/CPU. Args: {by: ram|cpu|both}. USE FOR 'PC slow kyun hai'.",
    "clean_temp": "Delete old temp files to free space. Args: {}. Requires confirmation.",
    "set_voice_speed": "NOVA's speaking speed. Args: {speed: slow|normal|fast}.",
    "set_voice": "NOVA's voice. Args: {voice: male|female}.",
}
