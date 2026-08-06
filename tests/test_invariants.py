"""
test_invariants.py — asserts the property the entire design rests on.

ADA's legal premise is that ADP operates no endpoint in the client's *data*
path. This service is allowed to exist only because policy flows out and client
data never flows in (ARCHITECTURE ADR-009, invariant §3.8).

That promise is easy to erode one convenience at a time — a "report status"
tool here, a "submit for validation" tool there. These tests make the promise
executable: if someone adds a write tool or a parameter that could carry a
document, CI fails and says why.

Run: python3 tests/test_invariants.py   (stdlib only, no SDK needed)
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from ada_policy_service import tools  # noqa: E402

FAILURES = []


def check(label, ok, detail=""):
    if ok:
        print("  PASS  %s" % label)
    else:
        print("  FAIL  %s%s" % (label, (" — " + detail) if detail else ""))
        FAILURES.append(label)


# --- 1. every tool is a read ------------------------------------------------
# The names are the contract. A reviewer should be able to confirm pull-only by
# reading the tool list, without tracing implementations.
WRITE_VERBS = ("report", "submit", "upload", "post", "send", "put", "delete",
               "create", "update", "write", "set", "record", "log", "notify")

for name in sorted(tools.REGISTRY):
    check("tool is a read: %s" % name,
          name.startswith("get_"),
          "every tool must be get_*; pull-only is verified by reading names")
    check("no write verb in name: %s" % name,
          not any(name[4:].startswith(v) or ("_%s_" % v) in name
                  for v in WRITE_VERBS))

# --- 2. no parameter can carry client data ----------------------------------
# Allow-list, not deny-list: a new parameter is rejected until someone decides
# it is non-sensitive. Fails closed.
ALLOWED_PARAMS = {
    "provider",      # paychex | paylocity | intuit
    "doc_type",      # taxonomy document type
    "ref_date",      # a calendar date
    "state_codes",   # US state codes
    "form_id",       # ADP form identifier
    "case_id",       # ADP's own Salesforce case id (phase B)
    "section",       # procedure section slug — allow-listed, spine excluded
}

for name, (_fn, params) in sorted(tools.REGISTRY.items()):
    for p in params:
        check("param is non-sensitive: %s(%s)" % (name, p),
              p in ALLOWED_PARAMS,
              "not in the allow-list; if it is genuinely non-sensitive, add it "
              "there deliberately")

# --- 3. banned parameter shapes ---------------------------------------------
# Names that would indicate document content or PII crossing into ADP.
BANNED_SUBSTRINGS = ("content", "text", "file", "document", "payload", "body",
                     "ssn", "employee", "pii", "extract", "path", "upload")

for name, (_fn, params) in sorted(tools.REGISTRY.items()):
    for p in params:
        bad = [b for b in BANNED_SUBSTRINGS if b in p.lower()]
        check("param carries no client data: %s(%s)" % (name, p),
              not bad,
              "parameter name suggests client data: %s" % ", ".join(bad))

# --- 4. the module exposes no write helper ----------------------------------
public = [n for n in dir(tools) if not n.startswith("_")]
writers = [n for n in public
           if callable(getattr(tools, n, None))
           and any(n.lower().startswith(v) for v in WRITE_VERBS)]
check("module exposes no write helper", not writers,
      "found: %s" % ", ".join(writers))

# --- 5. the security spine is never servable --------------------------------
# ADR-010: operational detail may be served; the non-negotiable rules and
# workspace setup may not. A rule that can be served is a rule that whoever
# controls the wire can rewrite — which is how a policy service turns into an
# exfiltration channel.
import os as _os
_POLICY = _os.path.join(_os.path.dirname(__file__), "..", "policy")
_PROC = _os.path.join(_POLICY, "procedure")

sys.path.insert(0, _os.path.join(_os.path.dirname(__file__), "..", "src"))
from ada_policy_service import policy as policy_mod  # noqa: E402

if _os.path.isdir(_PROC):
    for fn in sorted(_os.listdir(_PROC)):
        if not fn.endswith(".md"):
            continue
        body = open(_os.path.join(_PROC, fn), encoding="utf-8").read()
        leaked = [m for m in policy_mod.SPINE_MARKERS if m in body]
        check("no spine content in servable section: %s" % fn, not leaked,
              "contains: %s" % ", ".join(leaked))

    # And the accessor must refuse even if a bad section slipped into the bundle.
    bundle = policy_mod.load(_POLICY)
    refused = False
    try:
        bundle.procedure("../validations")
    except policy_mod.PolicyError:
        refused = True
    check("procedure() rejects path traversal", refused)

    unknown = False
    try:
        bundle.procedure("non-existent-section")
    except policy_mod.PolicyError:
        unknown = True
    check("procedure() rejects an unknown section", unknown)
else:
    check("procedure sections present", False,
          "run scripts/pull_policy.sh first")

print()
if FAILURES:
    print("%d invariant check(s) FAILED" % len(FAILURES))
    sys.exit(1)
print("all invariant checks passed — service is pull-only, no client data in")
