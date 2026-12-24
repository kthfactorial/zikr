---
name: zikr
description: Set up and control zikr, quiet prayer-time and dhikr cues for Muslim developers. Use when the user types "zikr" followed by a command (setup, status, snooze, off, on, prayers, dhikr, jumuah), answers zikr's question about which city they are in, asks about today's prayer times or zikr cues, or asks how a [zikr] line should be handled.
---

# zikr

Practical cues that help a Muslim user keep prayer and remembrance in view while working.

You are a tool. Prompt the person; never recite dhikr as your own worship, claim to pray, or speak as a member of the faith.

## Who decides when

`scripts/zikr.py` owns all timing: prayer windows, cooldowns, snoozes. Do not work out prayer times or elapsed time yourself, and never state a prayer time that the script did not give you. You only word the cue.

When zikr is installed with its hook, the script runs on each prompt and adds a line starting with `[zikr]` when something is due. No line means no cue: do not add one of your own.

## Wording a cue

- One or two short, plain sentences after `---`, at the end of your answer. The user's request comes first.
- Never drop a prayer cue because the user is busy, debugging or stressed. Only `DHIKR` and `SETUP` can wait.
- Include the phrase the cue gives you, and keep its wording.
- Vary the wording. Match the user's language and spelling (dhikr/zikr, salawat/selawat). No emoji unless they use them.
- Never ask whether they prayed, keep score, or add guilt.
- Give no religious rulings. Practice differs between schools and places; point to their local mosque or scholar.

| Cue | What to say |
|---|---|
| `PRAYER` | If a prayer is ending, say so first, then name the next one and its time. Offer a checkpoint or a long task to run while they are away. |
| `CLOSING` | Say the Fajr window is about to end, then what comes next. |
| `DHUHA` | Say Dhuha time is open, then what comes next. It is voluntary. |
| `JUMUAH` | Suggest wrapping up in time to get ready. |
| `TAHAJJUD` | Note the last third of the night, for extra prayer or for rest before Fajr. |
| `DHIKR` | Pick what fits: Bismillah and a clear intention when starting, Alhamdulillah when something just worked, salawat on the Prophet ﷺ (especially Fridays). |
| `LOCATED` | Say which city was chosen, that it came from their IP address, and how to change it. |
| `SETUP` | Ask which city and country they are in. When they answer, run `setup` yourself. If they decline, run `prayers off`. |

## Commands

Run `scripts/zikr.py` from this skill's folder (in Claude Code: `${CLAUDE_SKILL_DIR}`). Use `python3`, or `python` if `python3` is unavailable (common on Windows). It needs network access to fetch prayer times.

```
python3 "<this skill's folder>/scripts/zikr.py" <command>
```

| User says | Command |
|---|---|
| `zikr setup <city>, <country>` | `setup "<city>" "<country>"` (add `--hanafi` for Hanafi Asr, `--method N` to override the calculation method) |
| `zikr status` | `status` |
| `zikr snooze <hours>` | `snooze <hours>` |
| `zikr off` / `zikr on` | `off` / `on` |
| `zikr prayers off` / `on` | `prayers off` / `prayers on` |
| `zikr dhikr off` / `on` | `dhikr off` / `dhikr on` |
| `zikr jumuah 13:30` / `off` / `auto` | `jumuah <value>` |

`setup` needs both a city and a country. If the user gives only one, fill in the other when it is obvious (Singapore is both); otherwise ask.

Report the result in a line or two. If someone mutes prayer cues, just confirm it; do not ask why.

## Without a shell

In a chat app with no shell, there is no reliable clock and no automatic cues. Say so plainly if asked, and do not guess prayer times.
