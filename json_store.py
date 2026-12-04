"""Small safe JSON file store shared by NOVA's trackers and settings.

* Atomic write (temp file + fsync + os.replace) - a crash never leaves half a file.
* A damaged file is moved aside as <name>.corrupt-<stamp> before a new one is
  written, so Boss's old data is never silently overwritten.
"""
import datetime
import json
import os
import threading


class JsonStore:
    def __init__(self, path, tag="store"):
        self.path = path
        self.tag = tag
        self.lock = threading.RLock()

    def load(self):
        """(data dict, ok). ok=False -> the file exists but is unreadable."""
        if not os.path.exists(self.path):
            return {}, True
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("not a dict")
            return data, True
        except Exception:
            return {}, False

    def save(self, data, load_ok=True):
        tmp = "%s.tmp-%d" % (self.path, os.getpid())
        try:
            folder = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(folder, exist_ok=True)
            if not load_ok and os.path.exists(self.path):
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                backup, n = "%s.corrupt-%s" % (self.path, stamp), 1
                while os.path.exists(backup):
                    n += 1
                    backup = "%s.corrupt-%s-%d" % (self.path, stamp, n)
                os.replace(self.path, backup)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            return True
        except Exception as e:
            print("[%s] save fail: %s" % (self.tag, str(e)[:60]))
            try:
                os.remove(tmp)
            except OSError:
                pass
            return False
