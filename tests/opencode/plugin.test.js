import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { mkdtemp, rm, writeFile, chmod } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import plugin from "../../opencode/index.js";
import { invoke } from "../../opencode/bridge.js";

let directory, saved, dispose;
beforeEach(async () => {
  directory = await mkdtemp(join(tmpdir(), "boyscout-adapter-"));
  saved = { ...process.env };
  delete process.env.CI;
  process.env.CLAUDE_PLUGIN_DATA = join(directory, "data");
});
afterEach(async () => {
  await dispose?.();
  dispose = undefined;
  process.env = saved;
  await rm(directory, { recursive: true, force: true });
});

async function harness({ child = false, broken = false } = {}) {
  const hooks = new Map();
  let skill, stopped = 0;
  const ctx = {
    location: { directory },
    skill: { transform: async (fn) => {
      fn({ add: (s) => { skill = s; } });
      return { dispose: async () => { stopped++; } };
    } },
    session: {
      get: async () => {
        if (broken === "hang") return new Promise(() => {});
        if (broken) throw Error("unavailable");
        return { location: { directory }, parentID: child ? "parent" : undefined };
      },
      hook: async (name, fn) => {
        hooks.set(name, fn);
        return { dispose: async () => { stopped++; } };
      },
    },
  };
  dispose = await plugin.setup(ctx);
  return {
    hooks, skill, stopped: () => stopped,
    context: async (sessionID = "root") => {
      const event = { sessionID, system: [], messages: [], tools: {}, options: {} };
      await hooks.get("context")(event);
      return event.system.map((p) => p.text).join("\n");
    },
  };
}

test("registers the shared skill and injects context on resumed requests", async () => {
  const h = await harness();
  assert.equal(h.skill.id, "boyscout-rule");
  assert.match(h.skill.content, /Never push to the default branch/);
  const first = await h.context();
  assert.match(first, /boyscout-rule is active/);
  assert.match(first, /Session id for branch names: [a-f0-9]{10}/);
  assert.equal(await h.context(), first);
  await dispose();
  assert.equal(h.stopped(), 2);
  dispose = undefined;
});

test("skips children and fails open when session lookup fails", async () => {
  for (const options of [{ child: true }, { broken: true }, { broken: "hang" }]) {
    const h = await harness(options);
    assert.equal(await h.context(), "");
    await dispose();
    dispose = undefined;
  }
});

test("CI disables all registrations even when CI=false", async () => {
  process.env.CI = "false";
  const h = await harness();
  assert.equal(h.hooks.size, 0);
  assert.equal(h.skill, undefined);
  assert.equal(await invoke("SessionStart", { session_id: "root" }), "");
});

test("bridge survives a missing Python and kills a hung process", async () => {
  assert.equal(await invoke("SessionStart", {}, { python: join(directory, "missing") }), "");
  const slow = join(directory, "slow-python");
  await writeFile(slow, "#!/bin/sh\nexec sleep 30\n");
  await chmod(slow, 0o700);
  const start = performance.now();
  assert.equal(await invoke("SessionStart", {}, { python: slow, timeout: 25 }), "");
  assert.ok(performance.now() - start < 300);
});
