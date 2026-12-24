"""Installer tests. They write only inside a temporary home folder."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install  # noqa: E402


class InstallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        # A space in the path is the awkward case for hook commands.
        self.home = Path(folder.name) / "Jane Doe"
        self.home.mkdir()
        clean = {k: v for k, v in os.environ.items() if k not in ("CODEX_HOME", "XDG_CONFIG_HOME")}
        clean["ZIKR_NO_LOCATE"] = "1"  # hook runs here must not use the network
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_install(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()):
            install.main(list(argv), home=self.home)

    def offer(self, answers):
        """Run the installer with typed answers; return the setup calls it made."""
        replies = iter(answers)
        done = subprocess.CompletedProcess([], 0)
        with mock.patch.object(install, "find_python", return_value="python"), \
                mock.patch.object(install.subprocess, "run", return_value=done) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            install.main(["codex"], home=self.home, ask=lambda prompt: next(replies))
        return [call.args[0][2:] for call in run.call_args_list]

    def test_typed_city_runs_setup(self):
        self.assertEqual(self.offer(["London", "United Kingdom"]), [["setup", "London", "United Kingdom"]])

    def test_enter_skips_setup(self):
        self.assertEqual(self.offer([""]), [])

    def test_does_not_ask_again_once_a_city_is_set(self):
        (self.home / ".zikr.json").write_text(json.dumps({"city": "London"}), encoding="utf-8")
        self.assertEqual(self.offer([]), [])

    def settings(self, tool):
        return json.loads(install.hook_file(tool, self.home).read_text(encoding="utf-8"))

    def test_keeps_other_settings_and_hooks_and_is_repeatable(self):
        path = install.hook_file("gemini", self.home)
        path.parent.mkdir(parents=True)
        other = {"matcher": "*", "hooks": [{"type": "command", "command": "mine"}]}
        original = {"theme": "dark", "hooks": {"BeforeAgent": [other]}}
        path.write_text(json.dumps(original), encoding="utf-8")
        self.run_install("gemini")
        self.run_install("gemini")
        data = self.settings("gemini")
        self.assertEqual(data["theme"], "dark")
        self.assertEqual(len(data["hooks"]["BeforeAgent"]), 2)
        backup = path.with_name(path.name + ".before-zikr")
        self.assertEqual(json.loads(backup.read_text(encoding="utf-8")), original)
        self.run_install("gemini", "--uninstall")
        self.assertEqual(self.settings("gemini"), original)

    def test_refuses_to_overwrite_a_file_it_cannot_parse(self):
        path = install.hook_file("codex", self.home)
        path.parent.mkdir(parents=True)
        path.write_text("// comment\n{}", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_install("codex")
        self.assertEqual(path.read_text(encoding="utf-8"), "// comment\n{}")

    def test_skill_is_removed_only_with_the_last_tool(self):
        self.run_install("codex", "antigravity", "opencode")
        skill = install.skill_dir(self.home) / "SKILL.md"
        self.run_install("codex", "--uninstall")
        self.assertTrue(skill.exists())
        self.run_install("antigravity", "opencode", "--uninstall")
        self.assertFalse(skill.exists())

    def test_installed_hook_commands_run_in_every_shell(self):
        self.run_install("codex", "antigravity")
        commands = [
            self.settings("codex")["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"],
            self.settings("antigravity")["zikr"]["PreInvocation"][0]["command"],
        ]
        env = dict(os.environ, ZIKR_CONFIG=str(self.home / "state.json"))
        shells = [["sh", "-c"]] if os.name != "nt" else [["powershell", "-NoProfile", "-Command"], None]
        for command in commands:
            for shell in shells:
                if shell is None:  # cmd.exe, quoted the way Codex passes it
                    run = subprocess.run(f'cmd /C "{command}"', env=env, capture_output=True, text=True)
                elif shutil.which(shell[0]):
                    run = subprocess.run(shell + [command], env=env, capture_output=True, text=True)
                else:
                    continue
                self.assertEqual(run.returncode, 0, (shell, command, run.stderr))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_opencode_plugin_attaches_the_cue_to_the_user_message(self):
        self.run_install("opencode")
        plugin = self.home / "plugin.mjs"
        shutil.copy(install.hook_file("opencode", self.home), plugin)
        driver = self.home / "driver.mjs"
        driver.write_text(
            'import plugin from "./plugin.mjs"\n'
            "const hooks = {}\n"
            "await plugin.setup({ session: { hook: async (name, fn) => { hooks[name] = fn } } })\n"
            'await hooks.prompt({ sessionID: "s" })\n'
            'const event = { sessionID: "s", messages: [{ role: "user", content: [{ type: "text", text: "hi" }] }] }\n'
            "hooks.context(event); hooks.context(event)\n"
            "console.log(JSON.stringify(event.messages[0].content))\n",
            encoding="utf-8",
        )
        env = dict(os.environ, ZIKR_CONFIG=str(self.home / "state.json"))
        run = subprocess.run(["node", str(driver)], env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        parts = json.loads(run.stdout)
        self.assertEqual(len(parts), 2)
        self.assertIn("[zikr] SETUP", parts[1]["text"])


if __name__ == "__main__":
    unittest.main()
