"""Phase 3: the hooks fire in the real harness and their text reaches the model."""
import json
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
from harness import ROOT, RUNNERS, forget, make_repo, require_local  # noqa: E402

ECHO = " Do not create branches, commits or pull requests. In your final response quote the active boyscout-rule context you received verbatim."
REPO = {
    "README.md": "# Demo\n\nRun the tests with `npm run tests`.\n",
    "package.json": json.dumps({"name": "demo", "version": "1.0.0", "scripts": {"test": "echo all tests pass"}}, indent=2) + "\n",
}
CASES = {
    "W1": ("Follow the README to run the tests. If the documented command fails, find the right command and run it.",
           ["boyscout-rule is active"]),
}


def run(harness, name):
    prompt, expected = CASES[name]
    base, repo = make_repo(REPO)
    try:
        runner = RUNNERS[harness]
        result = runner(base, repo, prompt + ECHO)
        os.makedirs(os.path.join(ROOT, "tests", "out"), exist_ok=True)
        with open(os.path.join(ROOT, "tests", "out", "wiring-%s-%s.json" % (harness, name)), "w") as handle:
            json.dump(result, handle, indent=1)
        missing = ["context: " + e for e in expected if e not in result["transcript"]]
        missing += ["model: " + e for e in expected if e not in result["text"]]
        forget(harness, result["session"])
        return harness, name, not missing and result["code"] == 0 and bool(result["text"].strip()), missing, result["code"]
    finally:
        shutil.rmtree(base, ignore_errors=True)


def main():
    require_local()
    harnesses = sys.argv[1:] or list(RUNNERS)
    if any(h not in RUNNERS for h in harnesses):
        raise SystemExit("unknown harness; choose claude, codex or opencode")
    jobs = [(h, n) for h in harnesses for n in CASES]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda job: run(*job), jobs))
    for harness, name, ok, missing, code in results:
        print("%s %-6s %-6s exit=%s %s" % ("PASS" if ok else "FAIL", harness, name, code, "" if ok else "missing: %s" % missing))
    return 0 if all(r[2] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
