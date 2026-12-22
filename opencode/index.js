import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { invoke } from "./bridge.js";

/** @type {import('@opencode/plugin').Plugin.Plugin} */
const plugin = {
  id: "boyscout-rule",
  async setup(ctx) {
    if ("CI" in process.env) return;
    /** @type {Array<{dispose: () => Promise<void>}>} */
    const registrations = [];
    const root = async (/** @type {Parameters<typeof ctx.session.get>[0]['sessionID']} */ sessionID) => {
      const controller = new AbortController();
      let timer;
      try {
        const info = await Promise.race([
          ctx.session.get({ sessionID }, { signal: controller.signal }),
          new Promise((_, reject) => {
            timer = setTimeout(() => { controller.abort(); reject(new Error("session lookup timed out")); }, 15);
          }),
        ]);
        return !info.parentID && info.location.directory === ctx.location.directory;
      } finally { clearTimeout(timer); }
    };
    const safe = (/** @type {() => Promise<void>} */ work) => work().catch(() => {});
    try {
      // Warm stdlib pages during plugin loading, outside the 80 ms per-event deadline.
      await invoke("SessionStart", { source: "resume" }, { timeout: 1000 });
      const path = fileURLToPath(new URL("../skills/boyscout-rule/SKILL.md", import.meta.url));
      const skill = await readFile(path, "utf8");
      const description = /^description: (.+)$/m.exec(skill)?.[1] ?? "Publish verified repository improvements.";
      registrations.push(await ctx.skill.transform((editor) => {
        editor.add(/** @type {import('@opencode/plugin').Skill.Info} */ ({
          id: "boyscout-rule", name: "boyscout-rule", path, description,
          content: skill.replace(/^---\n[\s\S]*?\n---\n/, ""),
        }));
      }));
      registrations.push(await ctx.session.hook("context", (event) => safe(async () => {
        if (!await root(event.sessionID)) return;
        const message = await invoke("SessionStart", { session_id: event.sessionID, source: "resume" });
        if (message) event.system.push({ type: "text", text: message });
      })));
    } catch {
      await Promise.allSettled(registrations.map((r) => r.dispose()));
      return;
    }
    return async () => {
      await Promise.allSettled(registrations.map((r) => r.dispose()));
    };
  },
};
export default plugin;
