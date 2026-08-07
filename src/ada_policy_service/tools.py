"""
tools.py — the MCP tool surface. Pull-only, by construction.

Every tool is `get_*` and returns policy. There is no tool that writes, uploads,
accepts document content, or takes a parameter that could carry PII. That is not
a convention to be careful about — it is the property the whole design rests on
(ARCHITECTURE invariant §3.8), so it is asserted in tests/test_invariants.py
rather than left to reviewer discipline.

Parameters are limited to non-sensitive scalars: provider, doc_type, state code,
reference date, form id, ADP case id.

The tool functions are plain Python and take a PolicyBundle. server.py wires
them to MCP; nothing here imports the SDK, so the logic is testable and
auditable without installing anything.
"""
import datetime as dt
import re

from .policy import PolicyError

# ---- quarterly timing policy -------------------------------------------------
# ADP's rule for which quarterly filings to request, by month. Serving this
# centrally is the point: the policy changes without touching any client.


def _quarter_range(year, q):
    start = dt.date(year, 3 * (q - 1) + 1, 1)
    end = (dt.date(year + 1, 1, 1) if q == 4
           else dt.date(year, 3 * q + 1, 1)) - dt.timedelta(days=1)
    return start, end


def required_quarters(ref_date):
    """Which quarter(s) to request, and which is an acceptable fallback.

    Mirrors ADP's Quarterly Documentation Timing: never request a quarter that
    has not ended, and allow the prior quarter as fallback inside a transition
    window (the weeks after a quarter closes but before filings are issued).
    """
    ref = _as_date(ref_date)
    q = (ref.month - 1) // 3 + 1
    year = ref.year
    # The most recently *ended* quarter.
    if q == 1:
        primary_q, primary_y = 4, year - 1
    else:
        primary_q, primary_y = q - 1, year
    # Fallback: the quarter before that, while filings for the primary may not
    # yet exist. Transition window = first ~3 weeks after the quarter closed.
    p_start, p_end = _quarter_range(primary_y, primary_q)
    in_transition = (ref - p_end).days <= 21
    if primary_q == 1:
        fb_q, fb_y = 4, primary_y - 1
    else:
        fb_q, fb_y = primary_q - 1, primary_y
    f_start, f_end = _quarter_range(fb_y, fb_q)
    return {
        "reference_date": ref.isoformat(),
        "primary": {"quarter": "Q%d %d" % (primary_q, primary_y),
                    "start": p_start.isoformat(), "end": p_end.isoformat()},
        "fallback": ({"quarter": "Q%d %d" % (fb_q, fb_y),
                      "start": f_start.isoformat(), "end": f_end.isoformat()}
                     if in_transition else None),
        "note": ("Never accept a filing for a quarter that has not ended. "
                 "The fallback is offered only inside the transition window "
                 "just after a quarter closes."),
    }


def _as_date(value):
    if isinstance(value, dt.date):
        return value
    s = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise ValueError("ref_date must be YYYY-MM-DD, got %r" % value)
    return dt.date.fromisoformat(s)


# ---- tool implementations ----------------------------------------------------

def get_manifest(bundle):
    """Current version of every policy artifact — lets a client detect staleness."""
    return bundle.describe()


def get_ruleset(bundle):
    """The validation rule catalog the model judges against."""
    return {"policy_version": bundle.version,
            "ruleset_version": bundle.manifest.get("ruleset_version"),
            "content": bundle.ruleset()}


def get_taxonomy(bundle):
    """The document catalog: doc types, source system, method, sensitivity."""
    return {"policy_version": bundle.version, "content": bundle.taxonomy()}


def get_connector(bundle, provider):
    """Export navigation for one source system (paychex, paylocity, intuit, ...)."""
    return {"policy_version": bundle.version, "provider": provider,
            "content": bundle.connector(provider)}


def get_remediation(bundle, doc_type, provider):
    """The exact re-export fix for a failed check — the round-trip killer.

    Extracted from the ruleset so a client gets the fix immediately on a
    failure, rather than after an ADP rejection email.
    """
    text = bundle.ruleset()
    block = _yaml_block(text, doc_type)
    fix = _remediation_for(block, provider) if block else None
    return {"policy_version": bundle.version, "doc_type": doc_type,
            "provider": provider, "remediation": fix,
            "found": fix is not None}


def get_required_quarters(bundle, ref_date):
    """ADP's quarterly-timing policy for a given reference date."""
    out = required_quarters(ref_date)
    out["policy_version"] = bundle.version
    return out


def get_state_rules(bundle, state_codes):
    """Conditional requirements triggered by the states a client operates in."""
    codes = [str(c).strip().upper() for c in (state_codes or []) if str(c).strip()]
    text = bundle.ruleset()
    hits = {}
    for code in codes:
        matches = [ln.strip() for ln in text.splitlines()
                   if re.search(r"\b%s\b" % re.escape(code), ln)]
        if matches:
            hits[code] = matches
    return {"policy_version": bundle.version, "states": codes,
            "rules": hits,
            "note": "Empty means no state-specific rule is currently published."}


def get_form(bundle, form_id):
    """A blank ADP-owned form the client must complete (POA, Form 8655, ...)."""
    return {"policy_version": bundle.version, "form_id": form_id,
            "content": bundle.form(form_id)}


def get_procedure(bundle, section):
    """Operational detail for one workflow phase.

    Serves the *how* — question wording, sub-step order, provider routing — so
    workflow fixes reach every client on the next run instead of waiting for a
    reinstall. It does NOT serve the security spine: the non-negotiable rules
    and workspace setup stay in the client's shipped, reviewable bundle, because
    those are the paragraphs whose alteration could move client data. ADR-010.
    """
    return {"policy_version": bundle.version, "section": section,
            "content": bundle.procedure(section),
            "available": bundle.procedures()}


# ---- minimal YAML helpers ----------------------------------------------------
# The ruleset is served verbatim as text; these only support get_remediation's
# lookup. No general YAML parser, no dependency.

def _yaml_block(text, key):
    """Return the indented block under `  <key>:` inside doc_types, or None."""
    lines = text.splitlines()
    start = None
    for i, ln in enumerate(lines):
        if re.fullmatch(r"\s{2}%s:\s*" % re.escape(str(key)), ln):
            start = i
            break
    if start is None:
        return None
    out = []
    for ln in lines[start + 1:]:
        if ln.strip() and not ln.startswith("    "):
            break
        out.append(ln)
    return "\n".join(out)


def _remediation_for(block, provider):
    """Pull one provider's remediation line out of a doc_type block."""
    want = str(provider).strip().lower()
    in_rem = False
    for ln in block.splitlines():
        if re.fullmatch(r"\s{4}remediation:\s*", ln):
            in_rem = True
            continue
        if in_rem:
            if ln.strip() and not ln.startswith("      "):
                break
            m = re.match(r'\s{6}([a-z0-9_-]+):\s*"?(.*?)"?\s*$', ln)
            if m and m.group(1).lower() == want:
                return m.group(2)
    return None


# ---- the registry the server exposes ----------------------------------------
# Name -> (callable, parameter names). server.py builds its MCP tool list from
# this, and the invariant test reads it. One source of truth for "what exists".

# These two are tools on their merits: each computes an answer from an input
# rather than handing back a stored document. Everything else is a resource
# (resources.py), where "cannot receive client data" holds by construction
# instead of by test. ADR-011.
COMPUTED = {
    "get_required_quarters": (get_required_quarters, ["ref_date"]),
    "get_state_rules":       (get_state_rules, ["state_codes"]),
}

# Document fetches that became resources, kept callable during the transition so
# a client on the previous skill build keeps working. Both paths run the same
# bundle accessor, so a tool and its resource cannot answer differently — the
# alias is a second door to one room, not a second copy of the policy.
DEPRECATED_ALIASES = {
    "get_manifest":    (get_manifest, []),
    "get_ruleset":     (get_ruleset, []),
    "get_taxonomy":    (get_taxonomy, []),
    "get_connector":   (get_connector, ["provider"]),
    "get_remediation": (get_remediation, ["doc_type", "provider"]),
    "get_form":        (get_form, ["form_id"]),
    "get_procedure":   (get_procedure, ["section"]),
}

REGISTRY = dict(COMPUTED)
REGISTRY.update(DEPRECATED_ALIASES)


def call(bundle, name, arguments=None):
    """Dispatch a tool by name. Unknown names raise rather than guess."""
    if name not in REGISTRY:
        raise PolicyError("unknown tool %r; available: %s"
                          % (name, ", ".join(sorted(REGISTRY))))
    fn, params = REGISTRY[name]
    args = arguments or {}
    missing = [p for p in params if p not in args]
    if missing:
        raise PolicyError("%s missing required argument(s): %s"
                          % (name, ", ".join(missing)))
    return fn(bundle, *[args[p] for p in params])
