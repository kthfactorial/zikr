#!/usr/bin/env python3
"""Install zikr for agents other than Claude Code (which uses the plugin).

    python install.py codex gemini antigravity opencode
    python install.py codex --uninstall
    python install.py cloud --project path/to/your/repo

Copies the skill to ~/.agents/skills/zikr, which all four tools read, and adds
one hook to each tool you name. Existing settings are kept and backed up.

"cloud" instead adds zikr to one repository, so Claude Code cloud sessions on it
have the cues. Commit the .claude folder it writes.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "skills" / "zikr"
TOOLS = ("codex", "gemini", "antigravity", "opencode")
NEXT_STEP = {
    "codex": "In Codex, run /hooks and trust the zikr hook. It will not run until you do.",
    "gemini": "Restart Gemini CLI.",
    "antigravity": "Restart Antigravity.",
    "opencode": "Restart OpenCode (version 2 or later).",
}


def skill_dir(home: Path) -> Path:
    return home / ".agents" / "skills" / "zikr"


def antigravity_skill_dir(home: Path) -> Path:
    """The Antigravity IDE reads skills only from here, not from ~/.agents."""
    return home / ".gemini" / "config" / "skills" / "zikr"


def hook_file(tool: str, home: Path) -> Path:
    if tool == "codex":
        return Path(os.environ.get("CODEX_HOME") or home / ".codex") / "hooks.json"
    if tool == "gemini":
        return home / ".gemini" / "settings.json"
    if tool == "antigravity":
        return home / ".gemini" / "config" / "hooks.json"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "opencode" / "plugins" / "zikr.js"


def find_python() -> str:
    """A launcher name on PATH. A bare name works in cmd, PowerShell and sh."""
    names = ("python", "py", "python3") if os.name == "nt" else ("python3", "python")
    check = "import sys; sys.exit(sys.version_info < (3, 8))"
    for name in names:
        if shutil.which(name) and subprocess.run([name, "-c", check], capture_output=True).returncode == 0:
            return name
    sys.exit("zikr needs Python 3.8 or later on your PATH.")


def command_line(python: str, script: Path, fmt: str = "text") -> str:
    quoted = f'"{script}"' if os.name == "nt" else shlex.quote(str(script))
    return f"{python} {quoted} hook" + ("" if fmt == "text" else f" --format {fmt}")


def read_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        sys.exit(f"{path} is not plain JSON, so zikr left it alone. Add the hook by hand.")
    return data


def write_settings(path: Path, data: dict, backup_first: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.name + ".before-zikr")
    if backup_first and path.exists() and not backup.exists():
        shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def set_event_hook(data: dict, event: str, entry: dict | None) -> None:
    """Replace zikr's group under data['hooks'][event], keeping everyone else's."""
    hooks = data.setdefault("hooks", {})
    groups = []
    for group in hooks.get(event, []):
        inner = group.get("hooks") if isinstance(group, dict) else None
        if isinstance(inner, list):
            kept = [h for h in inner if "zikr.py" not in json.dumps(h)]
            if not kept and inner:
                continue
            group = dict(group, hooks=kept)
        elif "zikr.py" in json.dumps(group):
            continue
        groups.append(group)
    if entry:
        groups.append(entry)
    if groups:
        hooks[event] = groups
    else:
        hooks.pop(event, None)


def configure(tool: str, home: Path, python: str | None) -> None:
    """Add the hook for one tool, or remove it when python is None."""
    path = hook_file(tool, home)
    script = skill_dir(home) / "scripts" / "zikr.py"

    if tool == "opencode":
        if python:
            template = (SOURCE / "opencode-plugin.js").read_text(encoding="utf-8")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                template.replace('"__PYTHON__"', json.dumps(python)).replace('"__SCRIPT__"', json.dumps(str(script))),
                encoding="utf-8",
            )
        elif path.exists():
            path.unlink()
        return

    if not python and not path.exists():
        return
    data = read_settings(path)

    if tool == "antigravity":
        if python:
            hook = {"type": "command", "command": command_line(python, script, "antigravity")}
            data["zikr"] = {"PreInvocation": [hook]}
        else:
            data.pop("zikr", None)
    elif tool == "codex":
        entry = None
        if python:
            entry = {"hooks": [{"type": "command", "command": command_line(python, script, "codex"), "timeout": 15}]}
        set_event_hook(data, "UserPromptSubmit", entry)
    else:  # gemini: timeout is in milliseconds
        entry = None
        if python:
            hook = {"name": "zikr", "type": "command", "command": command_line(python, script, "gemini"), "timeout": 15000}
            entry = {"matcher": "*", "hooks": [hook]}
        set_event_hook(data, "BeforeAgent", entry)

    write_settings(path, data)


def project_command() -> str:
    """The committed hook. It does nothing outside a cloud session, where the plugin runs."""
    script = '"$CLAUDE_PROJECT_DIR/.claude/skills/zikr/scripts/zikr.py"'
    return (f'[ "$CLAUDE_CODE_REMOTE" != "true" ] || python3 {script} hook 2>/dev/null '
            f"|| python {script} hook || true")


def configure_project(project: Path, install: bool) -> None:
    """Add zikr to a repository for cloud sessions, or take it out again."""
    if not project.is_dir():
        sys.exit(f"{project} is not a folder.")
    path = project / ".claude" / "settings.json"
    skill = project / ".claude" / "skills" / "zikr"
    if not install and not path.exists():
        data = None
    else:
        data = read_settings(path)
        hook = {"type": "command", "command": project_command(), "timeout": 15}
        set_event_hook(data, "UserPromptSubmit", {"hooks": [hook]} if install else None)
    if install:
        shutil.copytree(SOURCE, skill, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    elif skill.exists():
        shutil.rmtree(skill)
    if data is not None:
        write_settings(path, data, backup_first=False)  # git keeps the history


CLOUD_STEPS = """Added zikr to {project} for cloud sessions. To finish:
  1. Commit and push the .claude folder. If git ignores it, use
     git add -f .claude/settings.json .claude/skills/zikr
  2. In the cloud environment, allow the domain api.aladhan.com.
  3. To skip the city question, set ZIKR_CITY and ZIKR_COUNTRY there too."""


def is_installed(tool: str, home: Path) -> bool:
    path = hook_file(tool, home)
    return path.exists() and "zikr.py" in path.read_text(encoding="utf-8", errors="replace")


def offer_setup(python: str, script: Path, home: Path, ask) -> None:
    """Run setup for the user, or say how it will happen later."""
    config = Path(os.environ.get("ZIKR_CONFIG") or home / ".zikr.json")
    try:
        if json.loads(config.read_text(encoding="utf-8")).get("city"):
            return
    except (OSError, ValueError, AttributeError):
        pass

    if ask:
        print("\nSet your city for prayer times. It is sent to api.aladhan.com. Press Enter to have zikr detect it from your IP address.")
        try:
            city = ask("City: ").strip()
            country = ask("Country: ").strip() if city else ""
        except (EOFError, KeyboardInterrupt):
            city = country = ""
            print()
        if city and country:
            env = dict(os.environ, ZIKR_CONFIG=str(config))
            if subprocess.run([python, str(script), "setup", city, country], env=env).returncode == 0:
                return

    print("\nNo city set yet. zikr will detect it on your next message, or ask. You can also run:")
    print(f'  {python} "{script}" setup "<city>" "<country>"')


def main(argv=None, home: Path | None = None, ask=None) -> None:
    parser = argparse.ArgumentParser(description="Install zikr for other coding agents.")
    parser.add_argument("tools", nargs="+", choices=TOOLS + ("cloud",))
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--project", type=Path, help='the repository to add zikr to, for "cloud"')
    args = parser.parse_args(argv)
    home = home or Path.home()
    target = skill_dir(home)

    if "cloud" in args.tools:
        if not args.project:
            parser.error('"cloud" needs --project path/to/your/repo')
        configure_project(args.project, not args.uninstall)
        print(f"Removed zikr from {args.project}." if args.uninstall else CLOUD_STEPS.format(project=args.project))
        args.tools = [t for t in args.tools if t != "cloud"]
        if not args.tools:
            return

    if args.uninstall:
        for tool in args.tools:
            configure(tool, home, None)
            print(f"Removed zikr from {tool}.")
        if "antigravity" in args.tools and antigravity_skill_dir(home).exists():
            shutil.rmtree(antigravity_skill_dir(home))
        if target.exists() and not any(is_installed(t, home) for t in TOOLS):
            shutil.rmtree(target)
            print(f"Removed {target}. Your settings remain in {home / '.zikr.json'}.")
        return

    python = find_python()
    folders = [target] + ([antigravity_skill_dir(home)] if "antigravity" in args.tools else [])
    for folder in folders:
        shutil.copytree(SOURCE, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    for tool in args.tools:
        configure(tool, home, python)
        print(f"Installed for {tool}. {NEXT_STEP[tool]}")
    offer_setup(python, target / "scripts" / "zikr.py", home, ask)


if __name__ == "__main__":
    main(ask=input if sys.stdin.isatty() else None)
