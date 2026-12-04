"""Proactive alerts - NOVA speaks up on its own.

* Battery low: once at 20% and once at 10% while unplugged (resets when the
  charger goes in), and once when it reaches 100% while charging.
Checks every 2 minutes in a daemon thread; every failure is silent.
NOVA_SYSTEM_WATCH=0 turns it off.
"""
import os
import threading
import time

CHECK_EVERY = 120
LOW_LEVELS = (20, 10)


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

    def loop():
        while True:
            try:
                msg = watch.check(psutil.sensors_battery())
                if msg:
                    on_alert(msg)
            except Exception:
                pass
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="nova-system-watch").start()
    print("[system_watch] Battery alerts active")
    return True
