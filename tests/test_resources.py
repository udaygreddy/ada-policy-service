"""
test_resources.py — the resource surface behaves like documents, not endpoints.

Covers what test_invariants.py deliberately does not: that reads return the
right content, that a republished bundle is picked up and reported, and that a
bundle which fails verification is refused rather than served.

Run: python3 tests/test_resources.py   (stdlib only, no SDK needed)
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ada_policy_service import policy as policy_mod   # noqa: E402
from ada_policy_service import resources as res       # noqa: E402
from ada_policy_service import server as server_mod   # noqa: E402

POLICY = os.path.join(os.path.dirname(__file__), "..", "policy")
FAILURES = []


def check(label, ok, detail=""):
    print(("  PASS  " if ok else "  FAIL  ") + label
          + (("" if ok or not detail else " — " + detail)))
    if not ok:
        FAILURES.append(label)


bundle = policy_mod.load(POLICY)

# --- reads return the document ----------------------------------------------
manifest = json.loads(res.read(bundle, "policy://manifest"))
check("manifest resource is JSON with a version",
      "policy_version" in manifest)

check("ruleset resource returns the ruleset",
      res.read(bundle, "policy://ruleset") == bundle.ruleset())

check("taxonomy resource returns the taxonomy",
      res.read(bundle, "policy://taxonomy") == bundle.taxonomy())

check("procedure resource returns one phase",
      res.read(bundle, "policy://procedure/phase-b") == bundle.procedure("phase-b"))

check("connector resource returns navigation",
      "Paychex" in res.read(bundle, "policy://connector/paychex_export"))

rem = res.read(bundle, "policy://remediation/payroll_register/paychex")
check("remediation resource returns a fix", bool(rem.strip()),
      "empty remediation would silently remove the round-trip saving")

# --- enumeration is concrete, not just a pattern -----------------------------
uris = [r["uri"] for r in res.enumerate_concrete(bundle)]
check("every procedure section is listed by name",
      all("policy://procedure/%s" % s in uris for s in bundle.procedures()))
check("every connector is listed by name",
      all("policy://connector/%s" % c in uris for c in bundle.connectors()))
check("remediation pairs are enumerated",
      any(u.startswith("policy://remediation/") for u in uris))


def _try_read(b, u):
    try:
        res.read(b, u)
        return True
    except policy_mod.PolicyError:
        return False


# Anything advertised must resolve — a listed URI that 404s is worse than an
# unlisted one, because the client planned around it.
bad = [u for u in uris if not _try_read(bundle, u)]
check("every enumerated URI actually reads", not bad, "unreadable: %s" % bad)

# --- mime types are declared -------------------------------------------------
check("every enumerated URI has a mime type",
      all(res.mime_for(u) for u in uris))

# --- reload: a republished bundle is picked up and reported ------------------
tmp = tempfile.mkdtemp()
try:
    root = os.path.join(tmp, "policy")
    shutil.copytree(POLICY, root)
    holder = policy_mod.PolicyHolder(root)
    before = holder.current.version

    changed, err = holder.refresh()
    check("unchanged bundle reports no change", not changed and not err)

    # Republish: edit a connector and re-stamp the manifest honestly.
    target = os.path.join(root, "connectors", "paychex_export.md")
    with open(target, "a", encoding="utf-8") as f:
        f.write("\n<!-- republished -->\n")
    mpath = os.path.join(root, "MANIFEST.json")
    man = json.load(open(mpath))
    man["files"]["connectors/paychex_export.md"] = policy_mod.sha256_file(target)
    man["policy_version"] = "test-2"
    json.dump(man, open(mpath, "w"), indent=2)

    changed, err = holder.refresh()
    check("republished bundle is reloaded",
          err is None and "connectors/paychex_export.md" in changed,
          "err=%s changed=%s" % (err, changed))
    check("holder now serves the new version",
          holder.current.version == "test-2" and holder.current.version != before)
    check("resource read reflects the new content",
          "republished" in res.read(holder.current,
                                    "policy://connector/paychex_export"))

    updated = server_mod.uris_for_changed_files(holder.current, changed)
    check("changed file maps to its resource URI",
          "policy://connector/paychex_export" in updated, str(updated))
    check("a republish always notifies the manifest",
          "policy://manifest" in updated)

    # Ruleset changes must also invalidate derived remediation resources.
    rules = os.path.join(root, "validations.yaml")
    derived = server_mod.uris_for_changed_files(holder.current, ["validations.yaml"])
    check("ruleset change invalidates ruleset + derived remediation",
          "policy://ruleset" in derived
          and any(u.startswith("policy://remediation/") for u in derived))

    # --- fail closed: a bundle that does not verify is refused ---------------
    with open(target, "a", encoding="utf-8") as f:
        f.write("\ntampered after stamping\n")
    man["policy_version"] = "test-3"
    json.dump(man, open(mpath, "w"), indent=2)      # moves the stamp, not the digest

    changed, err = holder.refresh()
    check("unverifiable reload is rejected", bool(err) and not changed)
    check("last known-good policy keeps serving",
          holder.current.version == "test-2",
          "a failed reload must never leave the service on unverified policy")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
if FAILURES:
    print("%d resource check(s) FAILED" % len(FAILURES))
    sys.exit(1)
print("all resource checks passed")
