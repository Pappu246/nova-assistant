"""NOVA lists - shopping list, to-do list, any named list.

"shopping list me doodh, anda aur bread daalo"  -> list_add
"meri shopping list batao"                     -> list_show
"doodh list se hata do"                         -> list_remove
"shopping list khali karo"                      -> list_clear (asks once)

Stored in lists.json (atomic write, a damaged file is moved aside, never
overwritten silently) - same safety rules as reminders.json.
"""
import datetime
import json
import os
import re
import threading

DB_PATH = os.environ.get("NOVA_LISTS_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "lists.json")
MAX_ITEMS = 200
_lock = threading.Lock()

_LIST_ALIASES = {
    "shopping": "shopping", "shoping": "shopping", "grocery": "shopping", "groceries": "shopping",
    "saman": "shopping", "samaan": "shopping", "kirana": "shopping", "bazaar": "shopping",
    "bazar": "shopping", "market": "shopping",
    "todo": "todo", "to-do": "todo", "to do": "todo", "kaam": "todo", "tasks": "todo",
    "task": "todo", "kaamon": "todo",
}
_LIST_TITLES = {"shopping": "Shopping list", "todo": "To-do list"}


def _list_name(raw):
    name = re.sub(r"\b(list|ki|ka|ke|wali|wala|meri|mera|my|the)\b", " ", str(raw or "").lower())
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        return "todo"
    return _LIST_ALIASES.get(name, name[:30])


def _title(name):
    return _LIST_TITLES.get(name, name.title() + " list")


def _load():
    """(data dict, ok). ok=False means the file exists but is unreadable."""
    if not os.path.exists(DB_PATH):
        return {}, True
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not a dict")
        clean = {}
        for k, v in data.items():
            if isinstance(k, str) and isinstance(v, list):
                clean[k] = [str(x) for x in v if isinstance(x, (str, int, float)) and str(x).strip()]
        return clean, True
    except Exception:
        return {}, False


def _save(data, load_ok=True):
    tmp = "%s.tmp-%d" % (DB_PATH, os.getpid())
    try:
        if not load_ok and os.path.exists(DB_PATH):
            stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup, n = "%s.corrupt-%s" % (DB_PATH, stamp), 1
            while os.path.exists(backup):
                n += 1
                backup = "%s.corrupt-%s-%d" % (DB_PATH, stamp, n)
            os.replace(DB_PATH, backup)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, DB_PATH)
        return True
    except Exception as e:
        print("[lists] save fail: " + str(e)[:60])
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def split_items(text):
    """'doodh, anda aur bread' -> ['doodh', 'anda', 'bread']."""
    t = str(text or "").strip()
    parts = re.split(r"\s*,\s*|\s+(?:aur|and|tatha|&|evam)\s+|\s*;\s*|\n", t)
    out = []
    for p in parts:
        p = p.strip(" .").strip()
        if p and p.lower() not in (x.lower() for x in out):
            out.append(p[:80])
    return out


def _norm(s):
    return re.sub(r"\s+", " ", str(s).lower()).strip()


def _args(args):
    return args if isinstance(args, dict) else {"item": str(args or "")}


def list_add(args):
    """Args: {item: str (comma/aur separated ok), list: str}."""
    a = _args(args)
    name = _list_name(a.get("list") or a.get("list_name") or a.get("name"))
    items = split_items(a.get("item") or a.get("items") or a.get("text") or "")
    if not items:
        return "Boss, list me kya daalna hai?"
    with _lock:
        data, ok = _load()
        cur = data.setdefault(name, [])
        added = [i for i in items if _norm(i) not in {_norm(x) for x in cur}]
        if len(cur) + len(added) > MAX_ITEMS:
            return f"Boss, {_title(name)} bahut lambi ho gayi ({MAX_ITEMS} items)."
        cur.extend(added)
        saved = _save(data, ok)
    if not added:
        return f"{', '.join(items)} pehle se {_title(name)} me hai."
    msg = f"{', '.join(added)} {_title(name)} me daal diya. Ab {len(cur)} items hain."
    return msg if saved else msg + " (file save nahi hui)"


def list_show(args=None):
    """Args: {list: str optional}. No list -> every list."""
    a = _args(args) if args else {}
    raw = a.get("list") or a.get("list_name") or a.get("name")
    with _lock:
        data, _ok = _load()
    if not raw:
        filled = {k: v for k, v in data.items() if v}
        if not filled:
            return "Boss, abhi koi list nahi hai."
        return " ".join(f"{_title(k)}: {', '.join(v)}." for k, v in filled.items())
    name = _list_name(raw)
    items = data.get(name) or []
    if not items:
        return f"{_title(name)} khali hai."
    return f"{_title(name)} me {len(items)} items: " + ", ".join(items) + "."


def _sound_key(text):
    """Rough Hinglish sound key: 'doodh' / 'dudh' / 'dood' -> 'dud'."""
    t = _norm(text)
    t = t.replace("oo", "u").replace("ee", "i").replace("aa", "a").replace("w", "v")
    t = re.sub(r"(?<=[bcdgjkpt])h", "", t)
    t = re.sub(r"(.)\1+", r"\1", t)
    return t


def _sounds_like(want, items):
    """[item] when exactly one list item sounds like `want` (speech-to-text
    wrote "dur" for "doodh"), else []."""
    import difflib
    key = _sound_key(want)
    if len(key) < 3:
        return []
    scored = sorted(((difflib.SequenceMatcher(None, key, _sound_key(x)).ratio(), x) for x in items),
                    key=lambda p: -p[0])
    if not scored or scored[0][0] < 0.66:
        return []
    if len(scored) > 1 and scored[1][0] >= scored[0][0] - 0.1:
        return []                                  # two close items -> don't guess
    return [scored[0][1]]


def list_remove(args):
    """Args: {item: str, list: str optional}. Removes matching items."""
    a = _args(args)
    raw = a.get("list") or a.get("list_name") or a.get("name")
    items = split_items(a.get("item") or a.get("items") or a.get("text") or "")
    if not items:
        return "Boss, list se kya hatana hai?"
    with _lock:
        data, ok = _load()
        names = [_list_name(raw)] if raw else list(data)
        removed = []
        for want in items:
            w = _norm(want)
            for name in names:
                cur = data.get(name) or []
                hit = [x for x in cur if _norm(x) == w] or [x for x in cur if w in _norm(x)] \
                    or _sounds_like(w, cur)
                if len(hit) == 1 or (hit and all(_norm(h) == w for h in hit)):
                    data[name] = [x for x in cur if x not in hit]
                    removed.append(hit[0])
                    break
        if removed:
            _save(data, ok)
    if not removed:
        return f"{', '.join(items)} kisi list me nahi mila."
    missing = [i for i in items if _norm(i) not in {_norm(r) for r in removed}
               and not any(_norm(i) in _norm(r) for r in removed)]
    msg = f"{', '.join(removed)} list se hata diya."
    if missing:
        msg += f" {', '.join(missing)} nahi mila."
    return msg


def list_clear(args=None):
    """Args: {list: str}. Asked once by policy before running."""
    a = _args(args) if args else {}
    name = _list_name(a.get("list") or a.get("list_name") or a.get("name"))
    with _lock:
        data, ok = _load()
        count = len(data.get(name) or [])
        data[name] = []
        _save(data, ok)
    return f"{_title(name)} khali kar di ({count} items hataye)."


LIST_TOOLS = {"list_add": list_add, "list_show": list_show,
              "list_remove": list_remove, "list_clear": list_clear}

LIST_SPECS = {
    "list_add": "Add item(s) to a list. Args: {item: str (comma/aur separated ok), list: 'shopping'|'todo'|<name>}. USE FOR 'shopping list me doodh daalo', 'todo me report likhna add karo'.",
    "list_show": "Read a list. Args: {list: str optional (none = all lists)}.",
    "list_remove": "Remove item(s) from a list. Args: {item: str, list: str optional}. USE FOR 'doodh list se hatao', 'doodh le liya'.",
    "list_clear": "Empty a whole list. Args: {list: str}. Requires confirmation.",
}
