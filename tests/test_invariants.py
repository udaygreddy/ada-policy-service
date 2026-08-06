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

print()
if FAILURES:
    print("%d invariant check(s) FAILED" % len(FAILURES))
    sys.exit(1)
print("all invariant checks passed — service is pull-only, no client data in")
