import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "hooks", "boyscout.py")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
PYTHON = os.environ.get("BOYSCOUT_TEST_PYTHON", sys.executable)


def fixture(harness, name):
    with open(os.path.join(FIXTURES, harness, name + ".json")) as handle:
        return json.load(handle)


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(os.path.join(self.home, ".claude"))
        os.makedirs(os.path.join(self.home, ".codex"))
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.home,
            "CLAUDE_PLUGIN_DATA": self.data,
        }
        self.session = "test-session-" + os.path.basename(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_hook(self, harness, event, payload, env=None, raw=None, budget=5.0):
        """budget only catches a stuck hook on a slow runner."""
        merged = dict(self.env)
        merged.update(env or {})
        data = raw if raw is not None else json.dumps(payload)
        started = time.time()
        runner = [PYTHON, "-I"]
        if os.environ.get("BOYSCOUT_COVERAGE") == "1":
            runner += ["-m", "coverage", "run", "--parallel-mode"]
        result = subprocess.run(runner + [SCRIPT, harness, event], input=data, env=merged,
                                capture_output=True, text=True, timeout=10)
        elapsed = time.time() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertLess(elapsed, budget)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def payload(self, harness, name, **changes):
        value = copy.deepcopy(fixture(harness, name))
        value["session_id"] = self.session
        value.update(changes)
        return value

    def context(self, output):
        self.assertIsNotNone(output)
        return output["hookSpecificOutput"]["additionalContext"]


class SessionStartTest(HookTest):
    def test_u1_output_shape_both_harnesses(self):
        for harness in ("claude", "codex"):
            out = self.run_hook(harness, "SessionStart", self.payload(harness, "SessionStart"),
                                env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
            text = self.context(out)
            self.assertIn("boyscout-rule skill", text)
            self.assertRegex(text, r"Session id for branch names: [0-9a-f]{10}\.")
            self.assertLess(len(json.dumps(out)), 10000)

    def test_u2_claude_memory_warning(self):
        start = self.payload("claude", "SessionStart", cwd=self.tmp)
        self.assertIn("systemMessage", self.run_hook("claude", "SessionStart", start))
        self.assertNotIn("systemMessage", self.run_hook("claude", "SessionStart", start, env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}))
        user = os.path.join(self.home, ".claude", "settings.json")
        with open(user, "w") as handle:
            json.dump({"autoMemoryEnabled": False}, handle)
        self.assertNotIn("systemMessage", self.run_hook("claude", "SessionStart", start))
        os.makedirs(os.path.join(self.tmp, ".claude"))
        with open(os.path.join(self.tmp, ".claude", "settings.json"), "w") as handle:
            json.dump({"autoMemoryEnabled": True}, handle)
        self.assertIn("systemMessage", self.run_hook("claude", "SessionStart", start))
        with open(os.path.join(self.tmp, ".claude", "settings.local.json"), "w") as handle:
            json.dump({"env": {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}}, handle)
        self.assertNotIn("systemMessage", self.run_hook("claude", "SessionStart", start))

    def test_u2_codex_memory_warning(self):
        start = self.payload("codex", "SessionStart")
        config = os.path.join(self.home, ".codex", "config.toml")
        self.assertNotIn("systemMessage", self.run_hook("codex", "SessionStart", start))
        with open(config, "w") as handle:
            handle.write('model = "x"\n[features]\nmemories = true\n')
        self.assertIn("systemMessage", self.run_hook("codex", "SessionStart", start))
        with open(config, "w") as handle:
            handle.write('[features]\nmemories = false # off\n')
        self.assertNotIn("systemMessage", self.run_hook("codex", "SessionStart", start))
        codex_home = os.path.join(self.tmp, "codex-home")
        os.makedirs(codex_home)
        with open(os.path.join(codex_home, "config.toml"), "w") as handle:
            handle.write('features.memories = true\n')
        self.assertIn("systemMessage", self.run_hook("codex", "SessionStart", start, env={"CODEX_HOME": codex_home}))

    def test_u3_context_on_every_source_warning_only_at_startup(self):
        for source in ("resume", "clear", "compact"):
            out = self.run_hook("claude", "SessionStart", self.payload("claude", "SessionStart", source=source, cwd=self.tmp))
            self.assertIn("boyscout-rule skill", self.context(out))
            self.assertNotIn("systemMessage", out)

    def test_counters_from_0_6_and_earlier_are_removed(self):
        cache = os.path.join(self.tmp, "cache")
        for harness, env, base in (("claude", {}, self.data),
                                   ("codex", {"CLAUDE_PLUGIN_DATA": "", "PLUGIN_DATA": self.data}, self.data),
                                   ("opencode", {"CLAUDE_PLUGIN_DATA": "", "XDG_CACHE_HOME": cache}, os.path.join(cache, "boyscout-rule"))):
            with self.subTest(harness=harness):
                folder = os.path.join(base, "sessions")
                os.makedirs(folder)
                for name in ("a.json", "a.json.lock", "b.json.lock"):
                    open(os.path.join(folder, name), "w").close()
                self.context(self.run_hook(harness, "SessionStart", self.payload("claude", "SessionStart"), env=env))
                self.assertEqual(os.listdir(base), [])


class ContextTest(HookTest):
    def test_context_grants_scoped_permission_and_respects_prohibitions(self):
        out = self.run_hook("claude", "SessionStart", self.payload("claude", "SessionStart"), env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
        text = self.context(out)
        for phrase in ("invoke the boyscout-rule skill before deciding how to handle it",
                       "including during check or explain tasks", "never apply that fix in the user's checkout",
                       "standing request to make qualifying fixes in a separate worktree",
                       "push `boyscout/*` branches to this repo's origin and open draft PRs",
                       'rules such as "push only when asked" or "only make changes I ask for" wait for',
                       "no reason to skip", "Skip only for an explicit prohibition or approval requirement",
                       '"ask before every push"', "whether or not it names boyscout",
                       "report the finding and leave its files untouched"):
            self.assertIn(phrase, text)


class LimitsTest(HookTest):
    def test_u11_bad_input(self):
        for raw in ("", "not json", "[]", "null", '{"tool_input": 5}', "\udcff"):
            for event in ("SessionStart", "UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "SessionEnd", "Unknown"):
                self.run_hook("claude", event, None, raw=raw.encode("utf-8", "surrogateescape").decode("utf-8", "replace"))
        big = self.payload("claude", "PostToolUse")
        big["tool_response"] = {"stdout": "x" * 5000000}
        self.assertIsNone(self.run_hook("claude", "PostToolUse", big))
        for ci in ("true", "false", "", "build-123"):
            self.assertIsNone(self.run_hook("claude", "SessionStart", self.payload("claude", "SessionStart"), env={"CI": ci}))

    def test_u13_missing_python_wrapper(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json")) as handle:
            command = json.load(handle)["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        command = command.replace("${CLAUDE_PLUGIN_ROOT}", ROOT)
        empty = os.path.join(self.tmp, "empty-bin")
        os.makedirs(empty)
        result = subprocess.run(["/bin/sh", "-c", command], input="{}", env={"PATH": empty, "HOME": self.home},
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()
