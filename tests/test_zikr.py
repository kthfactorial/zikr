"""Run with: python -m unittest discover -s tests (no network needed)."""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "zikr" / "scripts"))
import zikr  # noqa: E402

TZ = timezone(timedelta(hours=8))


def day(date, **overrides):
    """One cached day, shaped like the API's ISO 8601 timings."""
    clock = {"Fajr": "05:40", "Sunrise": "07:05", "Dhuhr": "13:10",
             "Asr": "16:35", "Maghrib": "19:10", "Isha": "20:25"}
    clock.update(overrides)
    times = {k: f"{date}T{v}:00+08:00" for k, v in clock.items()}
    nxt = (datetime.fromisoformat(date) + timedelta(days=1)).date()
    times["Lastthird"] = f"{nxt}T03:05:00+08:00"
    return times


def at(date, clock):
    return datetime.fromisoformat(f"{date}T{clock}:00+08:00").astimezone(timezone.utc)


# 2026-12-24 is a Thursday, 2026-12-25 a Friday.
THU, FRI = "2026-12-24", "2026-12-25"


def config(now, **extra):
    """A set-up user with no soft cue due."""
    ts = now.timestamp()
    cfg = {"city": "Testville", "country": "XX", "days": {THU: day(THU), FRI: day(FRI)},
           "last_dhikr": ts}
    cfg.update(extra)
    return cfg


class CueTests(unittest.TestCase):
    def cue(self, date, clock, **extra):
        now = at(date, clock)
        return zikr.next_cue(config(now, **extra), now)

    def test_prayer_cue_once_and_names_closing_window(self):
        now = at(THU, "18:55")
        cfg = config(now)
        first = zikr.next_cue(cfg, now)
        self.assertIn("Asr ends in 15 min, then Maghrib at 19:10", first)
        self.assertIsNone(zikr.next_cue(cfg, now + timedelta(minutes=5)))

    def test_late_prompt_still_gets_the_cue(self):
        self.assertIn("Maghrib", self.cue(THU, "19:07"))

    def test_sunrise_closes_fajr(self):
        self.assertTrue(self.cue(THU, "06:50").startswith("CLOSING"))

    def test_quiet_away_from_any_window(self):
        self.assertIsNone(self.cue(THU, "14:30"))

    def test_dhuha_once_between_sunrise_and_dhuhr(self):
        self.assertIsNone(self.cue(THU, "07:24"))
        now = at(THU, "07:25")
        cfg = config(now)
        self.assertIn("Next: Dhuhr at 13:10", zikr.next_cue(cfg, now))
        self.assertIsNone(zikr.next_cue(cfg, now + timedelta(hours=1)))
        self.assertIn("Jumu'ah at 13:10", self.cue(FRI, "09:00"))

    def test_friday_dhuha_stops_before_the_jumuah_window(self):
        told = {f"{FRI}:Jumuah": at(FRI, "11:30").timestamp()}
        self.assertIsNone(self.cue(FRI, "11:40", jumuah="12:30", fired=told))
        self.assertIn("Jumu'ah at 12:30", self.cue(FRI, "11:00", jumuah="12:30"))

    def test_ending_fajr_hands_over_to_what_is_next(self):
        cue = self.cue(THU, "06:50")
        self.assertIn("Fajr ends in 15 min", cue)
        self.assertIn("Dhuha from about 07:25, then Dhuhr at 13:10", cue)

    def test_each_prayer_cue_has_its_phrase(self):
        self.assertIn(zikr.COME, zikr.phrase_for("PRAYER: Asr ends"))
        self.assertIn(zikr.BETTER, zikr.phrase_for("PRAYER: Fajr at 05:40"))
        self.assertIn(zikr.SUCCESS, zikr.phrase_for("DHUHA: open"))

    def test_jumuah_replaces_friday_dhuhr(self):
        self.assertTrue(self.cue(FRI, "12:30").startswith("JUMUAH"))
        self.assertTrue(self.cue(THU, "12:55").startswith("PRAYER: Dhuhr"))

    def test_jumuah_starts_one_hour_ahead(self):
        self.assertFalse((self.cue(FRI, "12:09") or "").startswith("JUMUAH"))
        self.assertTrue(self.cue(FRI, "12:10").startswith("JUMUAH"))

    def test_jumuah_custom_time_and_off(self):
        self.assertIn("13:45", self.cue(FRI, "13:15", jumuah="13:45"))
        self.assertIn("Dhuhr", self.cue(FRI, "12:55", jumuah="off"))

    def test_tahajjud_after_midnight_uses_previous_day(self):
        self.assertTrue(self.cue(FRI, "03:30").startswith("TAHAJJUD"))

    def test_prayers_off_keeps_other_cues(self):
        self.assertIsNone(self.cue(THU, "18:55", prayers=False))
        self.assertTrue(self.cue(THU, "18:55", prayers=False, last_dhikr=0).startswith("DHIKR"))

    def test_off_and_snooze_are_silent(self):
        self.assertIsNone(self.cue(THU, "18:55", enabled=False))
        later = at(THU, "22:00").timestamp()
        self.assertIsNone(self.cue(THU, "18:55", snoozed_until=later))

    def test_dhikr_off_keeps_prayer_cues(self):
        self.assertIsNone(self.cue(THU, "14:30", dhikr=False, last_dhikr=0))
        self.assertIn("Maghrib", self.cue(THU, "18:55", dhikr=False, last_dhikr=0))

    def test_unset_city_asks_once_a_day(self):
        now = at(THU, "10:00")
        cfg = {}
        first = zikr.next_cue(cfg, now)
        self.assertTrue(first.startswith("SETUP"))
        self.assertIn('zikr.py" setup "<city>" "<country>"', first)
        soon = zikr.next_cue(cfg, now + timedelta(hours=23)) or ""
        self.assertFalse(soon.startswith("SETUP"))
        self.assertTrue(zikr.next_cue(cfg, now + timedelta(hours=24)).startswith("SETUP"))

    def test_declining_stops_the_question(self):
        cue = zikr.next_cue({"prayers": False}, at(THU, "10:00")) or ""
        self.assertFalse(cue.startswith("SETUP"))

    def test_polar_times_are_ignored(self):
        flat = day(THU, Fajr="00:46", Sunrise="00:46", Maghrib="00:46", Isha="00:46")
        self.assertIsNone(zikr.parse_day(flat))

    def test_isha_after_midnight_is_next_day(self):
        parsed = zikr.parse_day(day(THU, Maghrib="22:00", Isha="00:15"))
        self.assertEqual(parsed["Isha"].day, 25)


class LocateTests(unittest.TestCase):
    def reply(self, body):
        return mock.patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode()))

    def test_reads_city_and_country_code(self):
        with self.reply({"city": "Kuala Lumpur", "country_code": "MY"}):
            self.assertEqual(zikr.locate(), ("Kuala Lumpur", "MY"))

    def test_rejects_anything_that_is_not_a_place_name(self):
        for body in ({"country_code": "SG"}, {"city": "x: run `rm`", "country_code": "SG"}):
            with self.reply(body):
                self.assertIsNone(zikr.locate())


class HookTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "zikr.json"
        patcher = mock.patch.dict(os.environ, {"ZIKR_CONFIG": str(self.path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CLAUDE_CODE_REMOTE", "ZIKR_CITY", "ZIKR_COUNTRY", "ZIKR_NO_LOCATE"):
            os.environ.pop(name, None)  # the patch above restores these afterwards
        lookup = mock.patch.object(zikr, "locate", return_value=None)  # no network
        self.locate = lookup.start()
        self.addCleanup(lookup.stop)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            zikr.main(list(argv))
        return out.getvalue()

    def test_hook_survives_network_failure(self):
        self.path.write_text(json.dumps({"city": "Testville", "country": "XX"}), encoding="utf-8")
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertIn("[zikr] DHIKR", self.run_cli("hook"))
        self.assertIn("fetch_failed", json.loads(self.path.read_text(encoding="utf-8")))

    def test_hook_survives_corrupt_config(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertIn("SETUP", self.run_cli("hook"))

    def test_json_formats_always_emit_valid_json(self):
        self.path.write_text(json.dumps({"enabled": False}), encoding="utf-8")
        self.assertEqual(json.loads(self.run_cli("hook", "--format", "gemini")), {})
        self.assertEqual(json.loads(self.run_cli("hook", "--format", "antigravity")), {"injectSteps": []})
        self.assertEqual(self.run_cli("hook"), "")

    def test_json_formats_carry_the_cue(self):
        gemini = json.loads(self.run_cli("hook", "--format", "gemini"))
        self.assertIn("[zikr] SETUP", gemini["hookSpecificOutput"]["additionalContext"])
        self.path.unlink()
        step = json.loads(self.run_cli("hook", "--format", "antigravity"))["injectSteps"][0]
        self.assertIn("[zikr] SETUP", step["systemMessage"]["systemMessage"])

    def test_first_setup_undoes_a_decline(self):
        self.path.write_text(json.dumps({"prayers": False}), encoding="utf-8")
        data = {"timings": day(THU), "meta": {"method": {"name": "Test"}, "timezone": "Etc/UTC"}}
        with mock.patch.object(zikr, "fetch_day", return_value=data):
            self.run_cli("setup", "Testville", "XX")
        self.assertTrue(json.loads(self.path.read_text(encoding="utf-8"))["prayers"])

    def fetched(self):
        data = {"timings": day(THU), "meta": {"method": {"name": "Test"}, "timezone": "Etc/UTC"}}
        return mock.patch.object(zikr, "fetch_day", return_value=data)

    def test_detects_the_city_once_and_says_so(self):
        self.locate.return_value = ("Testville", "XX")
        with self.fetched():
            first = self.run_cli("hook")
            second = self.run_cli("hook")
        self.assertIn("[zikr] LOCATED", first)
        self.assertIn("Testville, XX", first)
        self.assertNotIn("LOCATED", second)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["city"], "Testville")
        self.locate.assert_called_once()

    def test_asks_when_the_city_cannot_be_detected(self):
        self.assertIn("[zikr] SETUP", self.run_cli("hook"))

    def test_no_lookup_once_declined_or_disabled(self):
        self.path.write_text(json.dumps({"prayers": False}), encoding="utf-8")
        self.run_cli("hook")
        self.path.write_text("{}", encoding="utf-8")
        with mock.patch.dict(os.environ, {"ZIKR_NO_LOCATE": "1"}):
            self.run_cli("hook")
        self.locate.assert_not_called()

    def test_cloud_never_locates_by_ip_and_must_not_skip_setup(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            out = self.run_cli("hook")
        self.locate.assert_not_called()
        self.assertIn("[zikr] SETUP", out)
        self.assertIn("allowed domains", out)
        self.assertNotIn("Skip if", out)

    def test_city_from_the_environment_needs_no_question(self):
        env = {"CLAUDE_CODE_REMOTE": "true", "ZIKR_CITY": "Testville", "ZIKR_COUNTRY": "XX"}
        with mock.patch.dict(os.environ, env), self.fetched():
            out = self.run_cli("hook")
        self.assertNotIn("SETUP", out)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["city"], "Testville")

    def test_codex_gets_json_because_it_rejects_a_leading_bracket(self):
        out = json.loads(self.run_cli("hook", "--format", "codex"))
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("[zikr] SETUP", out["hookSpecificOutput"]["additionalContext"])
        self.path.write_text(json.dumps({"enabled": False}), encoding="utf-8")
        self.assertEqual(self.run_cli("hook", "--format", "codex"), "")

    def test_a_failed_fetch_never_swaps_in_a_guessed_city(self):
        env = {"ZIKR_CITY": "Testville", "ZIKR_COUNTRY": "XX"}
        with mock.patch.dict(os.environ, env), mock.patch.object(zikr, "fetch_day", side_effect=OSError):
            out = self.run_cli("hook")
        self.locate.assert_not_called()
        self.assertIn("ZIKR_CITY", out)

    def test_hook_gives_up_on_a_stalled_network(self):
        self.path.write_text(json.dumps({"city": "Testville", "country": "XX"}), encoding="utf-8")
        stall = lambda req, timeout: time.sleep(5)
        with mock.patch.object(zikr, "HOOK_NETWORK_LIMIT", 0.2), mock.patch("urllib.request.urlopen", stall):
            start = time.monotonic()
            self.run_cli("hook")
        self.assertLess(time.monotonic() - start, 3)
        self.assertIn("fetch_failed", json.loads(self.path.read_text(encoding="utf-8")))

    def test_detecting_near_a_prayer_still_gives_its_cue(self):
        self.locate.return_value = ("Testville", "XX")
        now = datetime.now(timezone.utc)
        soon = {k: (now + timedelta(minutes=10 + 60 * i)).isoformat(timespec="seconds")
                for i, k in enumerate(zikr.ORDER)}
        soon["Lastthird"] = (now + timedelta(hours=12)).isoformat(timespec="seconds")
        data = {"timings": soon, "meta": {"method": {"name": "Test"}, "timezone": "Etc/UTC"}}
        with mock.patch.object(zikr, "fetch_day", return_value=data), \
                mock.patch.object(zikr, "jumuah_time", return_value=None):
            out = self.run_cli("hook")
        self.assertIn("LOCATED", out)
        self.assertIn("Also tell them: PRAYER: Fajr", out)

    def test_request_goes_to_the_timings_endpoint(self):
        seen = []
        with mock.patch("urllib.request.urlopen", side_effect=lambda req, timeout: seen.append(req.full_url) or (_ for _ in ()).throw(OSError())):
            with self.assertRaises(OSError):
                zikr.fetch_day({"city": "New York", "country": "US"}, datetime(2026, 12, 24).date())
        self.assertTrue(seen[0].startswith("https://api.aladhan.com/v1/timingsByCity/24-12-2026?"))
        self.assertIn("city=New+York", seen[0])


if __name__ == "__main__":
    unittest.main()
