"""
test_tools.py — behaviour of the policy loader and the tool implementations.

Stdlib only, no SDK needed: everything that decides what gets served is plain
Python, so it can be tested and audited without installing anything.

Run: python3 tests/test_tools.py
"""
import datetime as dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

from ada_policy_service import policy as policy_mod  # noqa: E402
from ada_policy_service import tools  # noqa: E402

POLICY_DIR = os.path.join(HERE, "..", "policy")
FAILURES = []


def check(label, ok, detail=""):
    if ok:
        print("  PASS  %s" % label)
    else:
        print("  FAIL  %s%s" % (label, (" — " + detail) if detail else ""))
        FAILURES.append(label)


# --- loading + verification --------------------------------------------------
bundle = policy_mod.load(POLICY_DIR)
check("bundle loads and verifies", bundle is not None)
check("manifest reports a ruleset_version",
      bundle.manifest.get("ruleset_version") is not None)
check("connectors discovered", len(bundle.connectors()) >= 3,
      "found: %s" % bundle.connectors())

# Tampering must be detected — the digests are the reason to trust what's served.
rules_path = os.path.join(POLICY_DIR, "validations.yaml")
original = open(rules_path, "rb").read()
try:
    with open(rules_path, "ab") as f:
        f.write(b"\n# tampered\n")
    problems = policy_mod.PolicyBundle(POLICY_DIR).verify()
    check("tampered file is detected", any("digest mismatch" in p for p in problems),
          "problems: %s" % problems)
    raised = False
    try:
        policy_mod.load(POLICY_DIR)
    except policy_mod.PolicyError:
        raised = True
    check("load() refuses a tampered bundle", raised)
finally:
    with open(rules_path, "wb") as f:
        f.write(original)
check("bundle restored and verifies again", not policy_mod.PolicyBundle(POLICY_DIR).verify())

# --- tools -------------------------------------------------------------------
m = tools.get_manifest(bundle)
check("get_manifest returns a version", "policy_version" in m)

r = tools.get_ruleset(bundle)
check("get_ruleset returns rule content", "doc_types:" in r["content"])

t = tools.get_taxonomy(bundle)
check("get_taxonomy returns catalog content", "items:" in t["content"])

c = tools.get_connector(bundle, "paychex_export")
check("get_connector returns navigation", "Paychex" in c["content"])

bad = False
try:
    tools.get_connector(bundle, "nonexistent")
except policy_mod.PolicyError:
    bad = True
check("unknown connector raises rather than guesses", bad)

# Path traversal must not escape the bundle.
trav = False
try:
    tools.get_connector(bundle, "../../etc/passwd")
except policy_mod.PolicyError:
    trav = True
check("path traversal is rejected", trav)

# --- remediation: the round-trip killer --------------------------------------
rem = tools.get_remediation(bundle, "employee_masterfile", "paylocity")
check("remediation found for masterfile/paylocity", rem["found"],
      "got: %r" % rem["remediation"])
check("remediation is the real re-export fix",
      rem["remediation"] and "Hide Social Security Numbers" in rem["remediation"],
      "got: %r" % rem["remediation"])

rem2 = tools.get_remediation(bundle, "employee_masterfile", "no_such_provider")
check("unknown provider reports not-found rather than inventing a fix",
      not rem2["found"] and rem2["remediation"] is None)

# --- quarterly timing --------------------------------------------------------
q = tools.get_required_quarters(bundle, "2026-07-20")
check("2026-07-20 -> primary Q2 2026", q["primary"]["quarter"] == "Q2 2026",
      "got %s" % q["primary"]["quarter"])
check("Q2 2026 range is correct",
      q["primary"]["start"] == "2026-04-01" and q["primary"]["end"] == "2026-06-30")

# Just after a quarter closes, the prior quarter is an acceptable fallback...
q_early = tools.get_required_quarters(bundle, "2026-07-05")
check("early July offers a fallback quarter", q_early["fallback"] is not None,
      "fallback: %s" % q_early["fallback"])
# ...but well into the quarter it is not.
q_late = tools.get_required_quarters(bundle, "2026-08-20")
check("late in the window there is no fallback", q_late["fallback"] is None)

# January must roll back to Q4 of the previous year.
q_jan = tools.get_required_quarters(bundle, "2026-01-15")
check("January -> Q4 of the prior year", q_jan["primary"]["quarter"] == "Q4 2025",
      "got %s" % q_jan["primary"]["quarter"])

# Never propose a quarter that has not ended.
today = dt.date(2026, 5, 10)
q_mid = tools.required_quarters(today)
check("never proposes an unfinished quarter",
      dt.date.fromisoformat(q_mid["primary"]["end"]) < today)

badref = False
try:
    tools.get_required_quarters(bundle, "20 July 2026")
except ValueError:
    badref = True
check("malformed ref_date is rejected", badref)

# --- dispatch ----------------------------------------------------------------
out = tools.call(bundle, "get_required_quarters", {"ref_date": "2026-07-20"})
check("call() dispatches by name", out["primary"]["quarter"] == "Q2 2026")

miss = False
try:
    tools.call(bundle, "get_connector", {})
except policy_mod.PolicyError:
    miss = True
check("call() reports a missing argument", miss)

unknown = False
try:
    tools.call(bundle, "get_everything", {})
except policy_mod.PolicyError:
    unknown = True
check("call() rejects an unknown tool", unknown)

# --- procedure serving (ADR-010) ---------------------------------------------
pr = tools.get_procedure(bundle, "phase-0")
check("get_procedure returns a phase section", "Phase 0" in pr["content"])
check("get_procedure lists available sections", len(pr["available"]) >= 6,
      "got %s" % pr["available"])

# Operational detail is served...
pb = tools.get_procedure(bundle, "phase-b")
check("served phase-b carries validation detail", "VALIDATE" in pb["content"])

# ...the spine is not in the bundle at all.
allsections = "\n".join(tools.get_procedure(bundle, s)["content"]
                        for s in bundle.procedures())
check("no served section contains the rules block",
      "Non-negotiable rules" not in allsections)
check("no served section contains workspace setup",
      "Workspace & paths" not in allsections)

nosec = False
try:
    tools.call(bundle, "get_procedure", {})
except policy_mod.PolicyError:
    nosec = True
check("get_procedure requires a section argument", nosec)

print()
if FAILURES:
    print("%d check(s) FAILED" % len(FAILURES))
    sys.exit(1)
print("all tool checks passed")
