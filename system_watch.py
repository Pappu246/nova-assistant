"""Proactive alerts - NOVA speaks up on its own.

* Battery low: once at 20% and once at 10% while unplugged (resets when the
  charger goes in), and once when it reaches 100% while charging.
* Birthdays saved with "Rahul ka birthday 5 march hai": said once that day.
Checks every 2 minutes in a daemon thread; every failure is silent.
NOVA_SYSTEM_WATCH=0 turns it off.
"""
import os
import threading
import time

CHECK_EVERY = 120
LOW_LEVELS = (20, 10)


class BirthdayWatch:
    """Says today's birthdays once per day (at start-up, then after midnight)."""

    def __init__(self):
        self.said_for = None

    def check(self, today=None, line=None):
        import datetime
        today = today or datetime.date.today()
        if self.said_for == today:
            return None
        self.said_for = today
        if line is None:
            try:
                import trackers
                line = trackers.birthday_line(today)
            except Exception:
                line = ""
        return "Boss, " + line[0].lower() + line[1:] if line else None


class BatteryWatch:
    def __init__(self):
        self.warned = set()
        self.full_said = False

    def check(self, battery):
        """battery: object with .percent and .power_plugged, or None.
        Returns a message to speak, or None."""
        if battery is None:
            return None
        pct = int(round(battery.percent))
        if battery.power_plugged:
            self.warned.clear()
            if pct >= 100 and not self.full_said:
                self.full_said = True
                return "Boss, battery full ho gayi hai, charger nikal sakte ho."
            if pct < 95:
                self.full_said = False
            return None
        self.full_said = False
        for level in sorted(LOW_LEVELS):
            if pct <= level and level not in self.warned:
                self.warned.update(l for l in LOW_LEVELS if l >= level)
                extra = " Jaldi charger lagao!" if level <= 10 else " Charger laga lo."
                return f"Boss, battery sirf {pct}% bachi hai.{extra}"
        return None


_started = False


def start(on_alert, interval=CHECK_EVERY):
    """Start the background watcher once. on_alert(text) speaks."""
    global _started
    if _started or os.environ.get("NOVA_SYSTEM_WATCH", "1").strip().lower() in ("0", "false", "off", "no"):
        return False
    try:
        import psutil
    except Exception:
        return False
    _started = True
    watch = BatteryWatch()
    bdays = BirthdayWatch()

    def loop():
        time.sleep(20)                      # let the greeting finish first
        while True:
            for check in (lambda: bdays.check(), lambda: watch.check(psutil.sensors_battery())):
                try:
                    msg = check()
                    if msg:
                        on_alert(msg)
                except Exception:
                    pass
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="nova-system-watch").start()
    print("[system_watch] Battery + birthday alerts active")
    return True
