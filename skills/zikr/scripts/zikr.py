#!/usr/bin/env python3
"""zikr: decide when a quiet cue is due. Standard library only.

The script owns all timing (prayer windows, cooldowns, snoozes) because a
language model cannot reliably tell the time. The model only words the cue.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API = "https://api.aladhan.com/v1/timingsByCity/{date}?{query}"
LOCATE = "https://get.geojs.io/v1/ip/geo.json"
ORDER = ("Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha")
# The window that ends when this time arrives.
CLOSES = {"Sunrise": "Fajr", "Asr": "Dhuhr", "Maghrib": "Asr", "Isha": "Maghrib"}

PRAYER_LEAD = 20 * 60
JUMUAH_LEAD = 60 * 60
DHIKR_EVERY = 3 * 3600
FETCH_RETRY = 30 * 60
SETUP_EVERY = 24 * 3600
DHUHA_AFTER_SUNRISE = 20 * 60
# All of one hook run's network calls; the tools kill a hook after 10 to 15 seconds.
HOOK_NETWORK_LIMIT = 7
_deadline = None

COME = "Hayya 'alas-solah (come to prayer)"
BETTER = "As-solatu khayrun minan-nawm (prayer is better than sleep)"
SUCCESS = "Success is only through Allah SWT"


def config_path() -> Path:
    return Path(os.environ.get("ZIKR_CONFIG") or Path.home() / ".zikr.json")


def load() -> dict:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(cfg: dict) -> None:
    path = config_path()
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def fetch_day(cfg: dict, date) -> dict:
    """Return the API's data block for one date. Raises on any failure."""
    query = {"city": cfg["city"], "country": cfg["country"], "iso8601": "true"}
    # With no method given, AlAdhan picks the authority nearest the city.
    if cfg.get("method") is not None:
        query["method"] = cfg["method"]
    if cfg.get("school") is not None:
        query["school"] = cfg["school"]
    url = API.format(date=date.strftime("%d-%m-%Y"), query=urllib.parse.urlencode(query))
    return get_json(url, 4)["data"]


def get_json(url: str, timeout: float):
    """GET and decode JSON. Inside a hook, also give up at the overall deadline.

    urlopen's timeout is per address and per read, and leaves out DNS, so a
    silent firewall can hold it far longer than asked.
    """
    result = []

    def work():
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "zikr-skill"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result.append((json.load(resp), None))
        except Exception as exc:
            result.append((None, exc))

    if _deadline is None:
        work()
    else:
        left = _deadline - time.monotonic()
        if left > 0:
            thread = threading.Thread(target=work, daemon=True)
            thread.start()
            thread.join(left)
    if not result:
        raise TimeoutError("zikr: the network took too long")
    data, error = result[0]
    if error:
        raise error
    return data


def keep_times(data: dict) -> dict:
    return {k: data["timings"][k][:25] for k in ORDER + ("Lastthird",)}


def parse_day(times: dict) -> dict | None:
    """Turn cached strings into datetimes, or None if the day makes no sense.

    Near the poles the sun may not set or rise, and the calculated times
    collapse onto each other. Staying quiet is better than guessing.
    """
    try:
        parsed = {k: datetime.fromisoformat(v) for k, v in times.items()}
        if parsed["Isha"] < parsed["Maghrib"] and parsed["Isha"].hour < 6:
            parsed["Isha"] += timedelta(days=1)  # Isha after midnight
        seq = [parsed[k] for k in ORDER]
    except (KeyError, TypeError, ValueError):
        return None
    return parsed if all(a < b for a, b in zip(seq, seq[1:])) else None


def city_now(cfg: dict, now: datetime) -> datetime:
    """`now` on the city's clock, which may differ from this machine's."""
    for day in sorted(cfg.get("days", {}), reverse=True):
        try:
            return now.astimezone(datetime.fromisoformat(cfg["days"][day]["Dhuhr"]).tzinfo)
        except (KeyError, ValueError):
            continue
    return now.astimezone()


def refresh(cfg: dict, now: datetime) -> None:
    """Make sure yesterday and today are cached (yesterday covers after-midnight)."""
    if not cfg.get("city"):
        return
    if now.timestamp() - cfg.get("fetch_failed", 0) < FETCH_RETRY:
        return
    today = city_now(cfg, now).date()
    wanted = [today - timedelta(days=1), today]
    days = cfg.get("days", {})
    missing = [date for date in wanted if date.isoformat() not in days]
    if missing:
        # Recorded first, so a run that gets killed is not repeated on every prompt.
        cfg["fetch_failed"] = now.timestamp()
        save(cfg)
        try:
            for date in missing:
                days[date.isoformat()] = keep_times(fetch_day(cfg, date))
            cfg.pop("fetch_failed")
        except Exception:
            pass
    cfg["days"] = {d: t for d, t in days.items() if d >= wanted[0].isoformat()}


def fetch_today(cfg: dict, now: datetime) -> None:
    """Cache today's times and note how they were calculated. Raises on failure."""
    date = now.astimezone().date()
    data = fetch_day(cfg, date)
    meta = data["meta"]
    cfg["method_name"] = meta["method"]["name"]
    cfg["timezone"] = meta["timezone"]
    cfg["days"] = {date.isoformat(): keep_times(data)}
    cfg.pop("fetch_failed", None)


def hhmm(moment: datetime) -> str:
    return moment.strftime("%H:%M")


def jumuah_time(cfg: dict, date: str, dhuhr: datetime) -> datetime | None:
    """When Friday prayer is for this user, or None if they turned it off."""
    setting = cfg.get("jumuah", "auto")
    if setting == "off" or datetime.fromisoformat(date).weekday() != 4:
        return None
    if setting == "auto":
        return dhuhr
    hour, minute = map(int, setting.split(":"))
    return dhuhr.replace(hour=hour, minute=minute, second=0)


def prayer_cue(cfg: dict, now: datetime, fired: dict) -> str | None:
    if not cfg.get("prayers", True):
        return None
    for date, raw in sorted(cfg.get("days", {}).items()):
        day = parse_day(raw)
        if not day:
            continue

        friday = jumuah_time(cfg, date, day["Dhuhr"])
        if friday and 0 < (friday - now).total_seconds() <= JUMUAH_LEAD:
            key = f"{date}:Jumuah"
            if key not in fired:
                fired[key] = now.timestamp()
                mins = int((friday - now).total_seconds() // 60)
                return f"JUMUAH: Friday prayer at {hhmm(friday)} (in {mins} min)."

        for name in ORDER:
            if name == "Dhuhr" and friday:
                continue  # the Jumu'ah cue covers it
            seconds = (day[name] - now).total_seconds()
            key = f"{date}:{name}"
            if not 0 < seconds <= PRAYER_LEAD or key in fired:
                continue
            fired[key] = now.timestamp()
            mins = max(1, int(seconds // 60))
            if name == "Sunrise":
                dhuha = day[name] + timedelta(seconds=DHUHA_AFTER_SUNRISE)
                return (f"CLOSING: Fajr ends in {mins} min, at sunrise ({hhmm(day[name])}). "
                        f"Next: Dhuha from about {hhmm(dhuha)}, then {noon_prayer(day, friday)}.")
            if name in CLOSES:
                return f"PRAYER: {CLOSES[name]} ends in {mins} min, then {name} at {hhmm(day[name])}."
            return f"PRAYER: {name} at {hhmm(day[name])} (in {mins} min)."

        # Last third of the night that began on `date`, up to the next Fajr.
        start = day.get("Lastthird")
        fajr = day["Fajr"] + timedelta(days=1)
        key = f"{date}:Tahajjud"
        if start and start <= now < fajr - timedelta(seconds=PRAYER_LEAD) and key not in fired:
            fired[key] = now.timestamp()
            return f"TAHAJJUD: the last third of the night. Next: Fajr around {hhmm(fajr)}."

        # Dhuha: from a little after sunrise until the Dhuhr reminder takes over.
        opens = day["Sunrise"] + timedelta(seconds=DHUHA_AFTER_SUNRISE)
        key = f"{date}:Dhuha"
        closes = day["Dhuhr"] - timedelta(seconds=PRAYER_LEAD)
        if friday:
            closes = min(closes, friday - timedelta(seconds=JUMUAH_LEAD))
        if opens <= now < closes and key not in fired:
            fired[key] = now.timestamp()
            return f"DHUHA: the time for Dhuha, a voluntary prayer, is open. Next: {noon_prayer(day, friday)}."
    return None


def noon_prayer(day: dict, friday: datetime | None) -> str:
    return f"Jumu'ah at {hhmm(friday)}" if friday else f"Dhuhr at {hhmm(day['Dhuhr'])}"


def run_command() -> str:
    """How the agent can call this script."""
    python = "python3"
    if os.name == "nt":
        python = "py" if not shutil.which("python") and shutil.which("py") else "python"
    return f'{python} "{Path(__file__).resolve()}"'


def in_cloud() -> bool:
    """A Claude Code cloud session: a fresh server somewhere else each time."""
    return os.environ.get("CLAUDE_CODE_REMOTE") == "true"


def locate() -> tuple[str, str] | None:
    """(city, country code) for this connection's IP address, or None."""
    try:
        data = get_json(LOCATE, 3)
        city, country = data["city"].strip(), data["country_code"].strip()
    except Exception:
        return None
    # The model will read this, so accept only what looks like a place name.
    plain = 0 < len(city) <= 40 and len(city.split()) <= 5 and all(c.isalpha() or c in " .-'" for c in city)
    return (city, country) if plain and len(country) == 2 and country.isalpha() else None


def env_setup(cfg: dict, now: datetime) -> None:
    """Fill a missing city from ZIKR_CITY and ZIKR_COUNTRY, without asking."""
    city = os.environ.get("ZIKR_CITY", "").strip()
    country = os.environ.get("ZIKR_COUNTRY", "").strip()
    if cfg.get("city") or not (city and country):
        return
    if now.timestamp() - cfg.get("fetch_failed", 0) < FETCH_RETRY:
        return
    cfg["fetch_failed"] = now.timestamp()  # in case this run is killed
    save(cfg)
    found = dict(cfg, city=city, country=country)
    try:
        fetch_today(found, now)
    except Exception:
        return
    found.pop("fetch_failed", None)
    cfg.pop("fetch_failed")
    cfg.update(found)


def env_city_given() -> bool:
    """The user named a city in the environment, so never guess one."""
    return bool(os.environ.get("ZIKR_CITY") or os.environ.get("ZIKR_COUNTRY"))


def auto_setup(cfg: dict, now: datetime) -> str | None:
    """Set a missing city from the IP address. Returns the cue saying so, or None."""
    ts = now.timestamp()
    if cfg.get("city") or not cfg.get("prayers", True) or os.environ.get("ZIKR_NO_LOCATE"):
        return None
    if env_city_given():
        return None
    if in_cloud():
        return None  # this IP address is the cloud server's, not the user's
    if ts < cfg.get("snoozed_until", 0) or ts - cfg.get("locate_tried", 0) < SETUP_EVERY:
        return None
    cfg["locate_tried"] = ts
    save(cfg)  # before the network, in case this run is killed
    place = locate()
    if not place:
        return None
    found = dict(cfg, city=place[0], country=place[1])
    try:
        fetch_today(found, now)
    except Exception:
        return None
    cfg.update(found)
    run = run_command()
    return (
        f"LOCATED: no city was set, so zikr looked up this IP address and chose {place[0]}, {place[1]}. "
        'Tell the user the city, that it came from their IP address, and that "zikr setup <city>, <country>" '
        f'changes it (a VPN can make it wrong). To change it, run {run} setup "<city>" "<country>". '
        f"If they want no prayer reminders, run {run} prayers off."
    )


def setup_cue() -> str:
    """Have the agent ask where the user is, then run setup itself."""
    run = run_command()
    if env_city_given():
        return ("SETUP: zikr has no prayer times yet for the city in ZIKR_CITY and ZIKR_COUNTRY. Tell the user "
                "to check that both are set and spelled correctly, and that api.aladhan.com is reachable "
                "(in a cloud session, add it to the environment's allowed domains).")
    cue = (
        "SETUP: no city is set, so zikr has no prayer times. If your instructions, memory or project files "
        "already say which city the user lives in, run setup with it and tell them. Otherwise ask them, naming "
        "zikr, which city and country they are in, and say it is sent to api.aladhan.com to fetch the times. "
        f'Setup: {run} setup "<city>" "<country>". If they decline, run {run} prayers off.'
    )
    if in_cloud():
        cue += (" If setup cannot fetch the times, tell them to add api.aladhan.com to this cloud "
                "environment's allowed domains.")
    return cue


def next_cue(cfg: dict, now: datetime) -> str | None:
    """Return at most one cue and record that it was used. Mutates cfg."""
    if not cfg.get("enabled", True):
        return None
    ts = now.timestamp()

    if ts < cfg.get("snoozed_until", 0):
        return None

    fired = {k: v for k, v in cfg.get("fired", {}).items() if ts - v < 3 * 86400}
    cfg["fired"] = fired

    # Ask again a day later if it was skipped. "prayers off" ends the asking.
    if not cfg.get("city") and cfg.get("prayers", True) and ts - cfg.get("setup_asked", 0) >= SETUP_EVERY:
        cfg["setup_asked"] = ts
        return setup_cue()

    cue = prayer_cue(cfg, now, fired)
    if cue:
        return cue
    if cfg.get("dhikr", True) and ts - cfg.get("last_dhikr", 0) >= DHIKR_EVERY:
        cfg["last_dhikr"] = ts
        return "DHIKR: an optional moment for remembrance."
    return None


GUIDANCE = "After your answer, add '---' and one or two short sentences to the user. You are a tool, never a worshipper."
FLEXIBLE = "Skip if they are debugging or stressed."
TIMELY = "Include it. You may offer to run a long task meanwhile; start or commit nothing unasked."


def phrase_for(cue: str) -> str:
    """The call to include with a prayer cue."""
    if cue.startswith("DHUHA"):
        return f' Include: "{SUCCESS}".'
    call = BETTER if cue.startswith(("CLOSING", "TAHAJJUD", "PRAYER: Fajr")) else COME
    return f' Include one of: "{call}" or "{SUCCESS}".'


def due_message() -> str:
    """The line to hand to the model, or an empty string."""
    global _deadline
    _deadline = time.monotonic() + HOOK_NETWORK_LIMIT
    try:
        return build_message()
    finally:
        _deadline = None


def build_message() -> str:
    cfg = load()
    now = datetime.now(timezone.utc)
    if cfg.get("enabled", True):
        env_setup(cfg, now)
        located = auto_setup(cfg, now)
        if located:
            also = prayer_cue(cfg, now, cfg.setdefault("fired", {}))
            if also:  # a prayer that is due must not wait for the next message
                located += f" Also tell them: {also}{phrase_for(also)}"
            save(cfg)  # the other day's times can wait for the next message
            return f"[zikr] {located} {GUIDANCE} Include it."
        refresh(cfg, now)
    cue = next_cue(cfg, now)
    save(cfg)
    if not cue:
        return ""
    if cue.startswith(("PRAYER", "CLOSING", "JUMUAH", "DHUHA", "TAHAJJUD")):
        return f"[zikr] {cue}{phrase_for(cue)} {GUIDANCE} {TIMELY}"
    # A cloud session starts from nothing, so its setup line cannot wait.
    tail = "Include it." if in_cloud() and cue.startswith("SETUP") else FLEXIBLE
    return f"[zikr] {cue} {GUIDANCE} {tail}"


def emit(message: str, fmt: str) -> None:
    """Each tool expects hook output in its own shape."""
    if fmt == "gemini":
        output = {}
        if message:
            output["hookSpecificOutput"] = {"hookEventName": "BeforeAgent", "additionalContext": message}
        print(json.dumps(output))
    elif fmt == "antigravity":
        steps = [{"systemMessage": {"systemMessage": message}}] if message else []
        print(json.dumps({"injectSteps": steps}))
    elif message:
        if fmt == "codex":  # Codex takes text starting with "[" for broken JSON
            message = json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                         "additionalContext": message}})
        print(message)


def cmd_hook(args) -> None:
    message = ""
    try:
        message = due_message()
    finally:
        emit(message, args.format)  # JSON formats need output even on failure


def describe(cfg: dict) -> str:
    if not cfg.get("city"):
        return 'No city set. Run: setup "<city>" "<country>"'
    today = city_now(cfg, datetime.now(timezone.utc)).date().isoformat()
    raw = cfg.get("days", {}).get(today)
    lines = [f"{cfg['city']}, {cfg['country']} on {today}"]
    if cfg.get("method_name"):
        lines.append(f"Method: {cfg['method_name']} ({cfg.get('timezone')})")
    if not raw:
        lines.append("Prayer times unavailable right now.")
    elif not parse_day(raw):
        lines.append("Times at this latitude are unreliable today, so prayer cues are paused.")
    else:
        lines.append("  ".join(f"{k} {raw[k][11:16]}" for k in ORDER))
    off = [n for n, on in (("all cues", cfg.get("enabled", True)), ("prayer cues", cfg.get("prayers", True)), ("dhikr cues", cfg.get("dhikr", True))) if not on]
    if off:
        lines.append("Muted: " + ", ".join(off))
    return "\n".join(lines)


def cmd_setup(args) -> None:
    cfg = load()
    new = dict(cfg, city=args.city.strip(), country=args.country.strip(), enabled=True, days={})
    if not cfg.get("city"):
        new["prayers"] = True  # a first setup undoes an earlier "no thanks"
    new["method"] = args.method
    new["school"] = 1 if args.hanafi else None
    new.pop("fetch_failed", None)
    now = datetime.now(timezone.utc)
    try:
        fetch_today(new, now)
    except Exception as exc:
        sys.exit(f"zikr could not fetch prayer times for that city, so nothing was changed ({exc}).")
    refresh(new, now)
    save(new)
    print(describe(new))
    print("Compare these with your local mosque or authority; calculated times can differ by a few minutes.")


def cmd_status(_args) -> None:
    cfg = load()
    refresh(cfg, datetime.now(timezone.utc))
    save(cfg)
    print(describe(cfg))


def cmd_set(**changes) -> None:
    cfg = load()
    cfg.update(changes)
    save(cfg)


def cmd_switch(args) -> None:
    cmd_set(enabled=args.command == "on")
    print(f"zikr {args.command}.")


def cmd_snooze(args) -> None:
    until = datetime.now(timezone.utc) + timedelta(hours=args.hours)
    cmd_set(snoozed_until=until.timestamp())
    print(f"zikr snoozed for {args.hours:g}h.")


def cmd_prayers(args) -> None:
    cmd_set(prayers=args.state == "on")
    print(f"zikr prayer cues {args.state}.")


def cmd_dhikr(args) -> None:
    cmd_set(dhikr=args.state == "on")
    print(f"zikr dhikr cues {args.state}.")


def clock_or_word(value: str) -> str:
    value = value.lower()
    if value in ("auto", "off"):
        return value
    try:
        return datetime.strptime(value, "%H:%M").strftime("%H:%M")
    except ValueError:
        raise argparse.ArgumentTypeError("use auto, off, or a 24-hour time such as 13:30")


def cmd_jumuah(args) -> None:
    cmd_set(jumuah=args.value)
    print(f"zikr Jumu'ah cue: {args.value}.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="zikr")
    sub = parser.add_subparsers(dest="command", required=True)

    setup = sub.add_parser("setup", help="set your city")
    setup.add_argument("city")
    setup.add_argument("country")
    setup.add_argument("--method", type=int, help="AlAdhan method id (default: nearest authority)")
    setup.add_argument("--hanafi", action="store_true", help="Hanafi timing for Asr")
    setup.set_defaults(func=cmd_setup)

    sub.add_parser("status", help="show today's times").set_defaults(func=cmd_status)
    hook = sub.add_parser("hook", help="print a cue if one is due")
    hook.add_argument("--format", choices=("text", "codex", "gemini", "antigravity"), default="text")
    hook.set_defaults(func=cmd_hook)
    for name in ("on", "off"):
        sub.add_parser(name).set_defaults(func=cmd_switch)

    snooze = sub.add_parser("snooze", help="mute for some hours")
    snooze.add_argument("hours", type=float)
    snooze.set_defaults(func=cmd_snooze)

    prayers = sub.add_parser("prayers", help="mute or unmute prayer cues only")
    prayers.add_argument("state", choices=("on", "off"))
    prayers.set_defaults(func=cmd_prayers)

    dhikr = sub.add_parser("dhikr", help="mute or unmute dhikr cues only")
    dhikr.add_argument("state", choices=("on", "off"))
    dhikr.set_defaults(func=cmd_dhikr)

    jumuah = sub.add_parser("jumuah", help="auto, off, or your mosque's time")
    jumuah.add_argument("value", type=clock_or_word)
    jumuah.set_defaults(func=cmd_jumuah)
    return parser


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
    except Exception as exc:
        # A hook must never get in the way of the user's prompt.
        if args.command != "hook":
            sys.exit(f"zikr: {exc}")


if __name__ == "__main__":
    main()
