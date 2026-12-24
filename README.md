# zikr

Quiet prayer-time and dhikr cues for Muslim developers and builders, inside Claude Code, Codex, Gemini CLI, Antigravity and OpenCode.

An AI cannot worship or make dhikr for you. zikr is only a tap on the shoulder: a line or two at the end of a reply, then back to work.

```
...all 42 tests pass.

---
Asr ends in 14 minutes, then Maghrib at 19:10. Hayya 'alas-solah; want me to run the slower checks while you're away?
```

## What you get

- **Before each prayer** (within 20 minutes): which prayer is ending, which comes next and when, and an offer to run something while you step away.
- **Dhuha**, once each morning, from 20 minutes after sunrise.
- **Jumu'ah** on Fridays, up to 1 hour ahead.
- **Last third of the night**, **end of Fajr**, and an occasional reminder of **Bismillah, Alhamdulillah or salawat** (at most every 3 hours).

Cues arrive when you send a message. zikr is not an alarm or an adhan app: if you aren't typing, it says nothing, so keep your usual alarms.

## Install

Needs Python 3.8+.

### Claude Code

On Windows you also need [Git for Windows](https://git-scm.com/download/win). Type these inside Claude Code in a terminal:

```
/plugin marketplace add kthfactorial/zikr
/plugin install zikr@zikr
```

Restart Claude Code and send any message. zikr finds your city from your IP address, tells you which one it picked and sets itself up. If it can't, it asks you (approve the permission prompt if one appears). To set or change it yourself:

```
zikr setup London, United Kingdom
```

Copying just `skills/zikr/` into `~/.claude/skills/` gives you the commands but **not** the automatic cues, which come from the plugin's hook.

### Claude Code cloud sessions

A plugin installed on your computer does not reach [cloud sessions](https://claude.ai/code). Use **one** of these, or you may get each cue twice:

- **All your repositories:** at [claude.ai/customize/plugins](https://claude.ai/customize/plugins), add the marketplace `kthfactorial/zikr` and install zikr. The docs do not say whether a plugin's hooks run in cloud sessions, so check that cues appear.
- **One repository:** run this from your zikr clone, then commit and push the `.claude` folder it writes. The docs say a repository's hooks run in cloud sessions started with that one repository. The hook does nothing outside the cloud. It needs a bash shell, so on Windows a teammate without Git for Windows may see a hook error.

  ```
  python install.py cloud --project path/to/your/repo
  ```

Then, in the cloud environment's settings:

1. **Required:** set network access to Limited and add `api.aladhan.com` to the allowed domains, keeping package managers checked.
2. **Recommended:** add the variables `ZIKR_CITY=Singapore` and `ZIKR_COUNTRY=Singapore` (with your own). zikr then sets itself up without asking.

Without those variables, the agent uses a city it already knows from your instructions or memory, or asks. zikr never guesses from the IP address in the cloud, because that is the server's. Each new session starts fresh, so commands such as `zikr off` last only for that session.

### Codex, Gemini CLI, Antigravity, OpenCode

```
git clone https://github.com/kthfactorial/zikr
cd zikr
python install.py codex
```

Name any of `codex`, `gemini`, `antigravity`, `opencode`, and use `python3` if that is what your system calls it. The installer copies the skill to `~/.agents/skills/zikr`, adds one hook to each tool you name, backs up any settings file it changes, and asks for your city to run setup. Press Enter to skip, and zikr detects it on your first message. Add `--uninstall` to remove it.

- **Codex:** run `/hooks` and trust the zikr hook, or nothing happens.
- **Gemini CLI or Antigravity:** since June 2026, free and Google AI Pro/Ultra accounts use Antigravity.
- **OpenCode:** version 2 or later.

With a model such as DeepSeek, install for whichever tool you run it in.

### What has been tried

The script and installer have automated tests, run on GitHub for Linux, macOS and Windows. The hook has run inside Claude Code. **Codex, Gemini CLI, Antigravity and OpenCode support was written from their documentation and source and has not been run inside those tools.** Cloud support has been tested by simulation, not inside a real cloud session.

## Commands

| Say | Effect |
|---|---|
| `zikr setup <city>, <country>` | Set your location and show today's times |
| `zikr status` | Today's times |
| `zikr snooze 2` | Quiet for 2 hours |
| `zikr off` / `zikr on` | All cues |
| `zikr prayers off` / `on` | Prayer cues only; the rest stay |
| `zikr dhikr off` / `on` | Bismillah, Alhamdulillah and salawat cues only |
| `zikr jumuah 13:30` / `off` / `auto` | Your mosque's Friday time, or no Friday cue |

If zikr can't detect your city, it asks. If you decline, prayer cues turn off and zikr stops asking. If you don't answer, it asks again a day later.

## Token cost

Rough estimates, at about 4 characters per token:

| When | Added to context |
|---|---|
| Every session (the skill's description) | about 80 tokens |
| A message with no cue due (most of them) | 0 |
| A message with a cue | about 80 to 110 tokens, plus Claude's short reply |
| The city message: once when detected, or the question (at most once a day) | about 170 tokens |
| Using a `zikr` command | about 700 tokens (the skill's instructions) |

Where cues stay in the conversation history, a long day adds up to roughly 1,000 tokens. `zikr off` stops the cues.

## Prayer times

Times come from the [AlAdhan API](https://aladhan.com/prayer-times-api), which picks a calculation authority near your city (for example MUIS in Singapore, JAKIM in Malaysia, ISNA in Toronto). You can override it at setup with `--method N` ([list](https://api.aladhan.com/v1/methods)) and choose Hanafi Asr with `--hanafi`.

Calculated times can differ by a few minutes from your local timetable. Check them once against your mosque. At very high latitudes, where the calculations break down, prayer cues pause.

## Privacy

- Outside cloud sessions, if no city is set, zikr asks [GeoJS](https://www.geojs.io/) (`get.geojs.io`) which city your IP address is in, at most once a day until it has one. To prevent this, set the environment variable `ZIKR_NO_LOCATE=1`, or set `ZIKR_CITY` and `ZIKR_COUNTRY`. Telling your agent `zikr setup` or `zikr prayers off` is itself a message, so the lookup has already happened by then. A VPN can give the wrong city.
- Your city and country are sent to `api.aladhan.com` to fetch times, about once a day. Nothing else is sent by zikr.
- Settings and cached times stay in `~/.zikr.json`, shared by all the tools. Delete that file to reset.
- zikr does not send your prompts or code anywhere.

## How it works

A hook runs [`zikr.py`](skills/zikr/scripts/zikr.py) when you send a message (in Antigravity, before each model call). The script decides whether anything is due; almost always it adds nothing. When it does, your agent words it as a line or two. Timing lives in code because a language model cannot reliably tell the time.

## Words used here

**Zikr / dhikr**: remembrance of God. **Salawat / selawat**: blessings on the Prophet ﷺ. **Jumu'ah**: the Friday congregational prayer. **Tahajjud**: voluntary night prayer.

## Development

Run the tests with:

```
python -m unittest discover -s tests
```

## License

[MIT](LICENSE)
