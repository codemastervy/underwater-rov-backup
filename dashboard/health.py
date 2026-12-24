"""Things that end a dive early: a hot computer, a weak power supply, an empty laptop battery."""
import glob
import os

HOT, WARM = 80, 70               # degrees: a Pi slows itself down from 80
LOW_BATTERY = 20                 # percent
ZONE = "/sys/class/thermal/thermal_zone0/temp"
THROTTLED = "/sys/devices/platform/soc/soc:firmware/get_throttled"          # Raspberry Pi only
BATTERIES = "/sys/class/power_supply/BAT*"
WEAK_NOW, WEAK_BEFORE = 1 << 0, 1 << 16


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def check():
    """(summary, problem): a line for the SYSTEM page, and what the pilot should know now ("" if all is well)."""
    parts, problems = [], []
    battery = next(iter(sorted(glob.glob(BATTERIES))), None)
    if battery:
        level = read(os.path.join(battery, "capacity"))
        if level.isdigit():
            plugged_in = read(os.path.join(battery, "status")) != "Discharging"
            parts.append(f"battery {level}%" + (" (plugged in)" if plugged_in else ""))
            if int(level) <= LOW_BATTERY and not plugged_in:
                problems.append(f"Laptop battery {level}%: plug it in")
    power = read(THROTTLED)
    if power:
        try:
            flags = int(power, 16)
        except ValueError:
            flags = 0
        if flags & WEAK_NOW:
            problems.append("The Pi's power supply is too weak: check the 5 V supply and its cable")
        parts.append("power TOO LOW" if flags & WEAK_NOW else "power was too low" if flags & WEAK_BEFORE else "power OK")
    millidegrees = read(ZONE)
    if millidegrees.lstrip("-").isdigit():
        degrees = int(millidegrees) // 1000
        parts.insert(0, f"{degrees} °C")
        if degrees >= HOT and power:                 # laptops look after themselves
            problems.append(f"The Pi is {degrees} °C: let the case cool down")
    return " · ".join(parts), problems[0] if problems else ""
