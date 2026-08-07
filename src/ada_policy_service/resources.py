"""
resources.py — the MCP *resource* surface: policy as addressable documents.

Most of what this service publishes is a document with a name: the ruleset, the
taxonomy, one procedure phase, one provider's export navigation, one blank form,
one remediation step. Those are resources, not tools. The distinction is not
cosmetic.

A tool takes arguments, so "this endpoint cannot receive client data" is a
property somebody has to keep true — which is why tests/test_invariants.py
polices every tool name and parameter. A resource read is a URI lookup with no
arbitrary input, so the same property holds by construction. Where both would
work, the primitive that cannot carry data is the correct one (ADR-011).

Two things stay tools, in tools.py, because they compute an answer from an input
rather than hand back a stored document: get_required_quarters(ref_date) and
get_state_rules(state_codes).

Discoverability is the tradeoff resources lose: a host lists resources from every
connected server in one flat namespace, where a tool advertises itself by name
and description. That is why enumerate_concrete() expands every template into the
URIs the bundle actually holds — a client sees `policy://procedure/phase-b` in
the list, not a `{section}` pattern it has to know how to fill in.

Stdlib only; no SDK import. server.py binds these to MCP.
"""
import json
import re

from .policy import PolicyError

SCHEME = "policy://"

# ---- static resources --------------------------------------------------------
# name -> (accessor, mime, title, description)

STATIC = {
    "manifest": (
        lambda b: json.dumps(b.describe(), indent=2, sort_keys=True),
        "application/json",
        "Policy manifest",
        "Version of every published policy artifact. Read this first to tell "
        "whether a locally bundled snapshot is stale."),
    "ruleset": (
        lambda b: b.ruleset(),
        "application/yaml",
        "Validation ruleset",
        "The acceptance checks a document is judged against, per document type."),
    "taxonomy": (
        lambda b: b.taxonomy(),
        "application/yaml",
        "Document taxonomy",
        "The document catalog: each type mapped to its source system, "
        "collection method and sensitivity."),
}

# ---- templated resources -----------------------------------------------------
# prefix -> spec. `read(tail)` resolves one document; `list()` returns every
# tail the bundle actually holds, so templates expand into concrete URIs.
#
# Tails are path fragments, not typed parameters, so a two-identifier address
# (remediation/<doc_type>/<provider>) uses the same machinery as a one-identifier
# one. The bundle accessors slug what they receive and raise on anything they do
# not hold, so a crafted tail cannot escape into the filesystem.

TEMPLATES = {
    "procedure": {
        "pattern": "procedure/{section}",
        "read": lambda b, tail: b.procedure(tail),
        "list": lambda b: b.procedures(),
        "mime": "text/markdown",
        "title": "Procedure section",
        "description":
            "Operational detail for one workflow phase — question wording, "
            "sub-step order, provider routing. The security spine is never "
            "published here; follow that from the local PROCEDURE.md.",
    },
    "connector": {
        "pattern": "connector/{provider}",
        "read": lambda b, tail: b.connector(tail),
        "list": lambda b: b.connectors(),
        "mime": "text/markdown",
        "title": "Connector navigation",
        "description": "Step-by-step export navigation for one source system.",
    },
    "form": {
        "pattern": "form/{form_id}",
        "read": lambda b, tail: b.form(tail),
        "list": lambda b: b.forms(),
        "mime": "text/markdown",
        "title": "Blank form",
        "description":
            "An ADP-owned form the client completes rather than exports.",
    },
    "remediation": {
        "pattern": "remediation/{doc_type}/{provider}",
        "read": lambda b, tail: _remediation(b, tail),
        "list": lambda b: _remediation_pairs(b),
        "mime": "text/markdown",
        "title": "Remediation step",
        "description":
            "The exact re-export fix for one failed check on one provider. "
            "Read it the moment a check fails — showing the client the fix "
            "immediately is what removes a round trip with ADP.",
    },
}

# Identifiers a resource URI may carry. Same discipline as the tool allow-list:
# each selects a published document. None describes a client, a person, or a file.
ALLOWED_IDENTIFIERS = frozenset({"section", "provider", "form_id", "doc_type"})


# ---- remediation, addressed as a document ------------------------------------

def _remediation(bundle, tail):
    parts = [p for p in str(tail).split("/") if p]
    if len(parts) != 2:
        raise PolicyError(
            "remediation URI is policy://remediation/<doc_type>/<provider>, got %r"
            % tail)
    doc_type, provider = parts
    from . import tools as tools_mod
    block = tools_mod._yaml_block(bundle.ruleset(), doc_type)
    fix = tools_mod._remediation_for(block, provider) if block else None
    if not fix:
        raise PolicyError(
            "no published remediation for %s on %s" % (doc_type, provider))
    return fix


def _remediation_pairs(bundle):
    """Every (doc_type, provider) the ruleset actually publishes a fix for."""
    out = []
    doc_type = None
    in_rem = False
    for ln in bundle.ruleset().splitlines():
        m = re.fullmatch(r"\s{2}([a-z0-9_-]+):\s*", ln)
        if m:
            doc_type, in_rem = m.group(1), False
            continue
        if re.fullmatch(r"\s{4}remediation:\s*", ln):
            in_rem = True
            continue
        if in_rem:
            if ln.strip() and not ln.startswith("      "):
                in_rem = False
                continue
            m = re.match(r"\s{6}([a-z0-9_-]+):", ln)
            if m and doc_type:
                out.append("%s/%s" % (doc_type, m.group(1)))
    return sorted(set(out))


# ---- the surface -------------------------------------------------------------

def enumerate_concrete(bundle):
    """Every resource this bundle publishes, as concrete URIs."""
    out = []
    for name, (_fn, mime, title, desc) in sorted(STATIC.items()):
        out.append({"uri": SCHEME + name, "name": name, "title": title,
                    "description": desc, "mime_type": mime})
    for prefix, spec in sorted(TEMPLATES.items()):
        for tail in spec["list"](bundle):
            out.append({
                "uri": "%s%s/%s" % (SCHEME, prefix, tail),
                "name": "%s/%s" % (prefix, tail),
                "title": "%s — %s" % (spec["title"], tail),
                "description": spec["description"],
                "mime_type": spec["mime"],
            })
    return out


def templates():
    """The URI templates, for resources/templates/list."""
    return [{"uri_template": SCHEME + spec["pattern"], "name": prefix,
             "title": spec["title"], "description": spec["description"],
             "mime_type": spec["mime"]}
            for prefix, spec in sorted(TEMPLATES.items())]


def read(bundle, uri):
    """Resolve a policy:// URI to its text.

    This is the whole read surface, and there is no counterpart that writes.
    """
    prefix, tail = _split(uri)
    if tail is None:
        return STATIC[prefix][0](bundle)
    return TEMPLATES[prefix]["read"](bundle, tail)


def mime_for(uri):
    """MIME type for a URI. Raises PolicyError if it is not one of ours."""
    prefix, tail = _split(uri)
    return STATIC[prefix][1] if tail is None else TEMPLATES[prefix]["mime"]


def _split(uri):
    """(prefix, tail) for a known URI; tail is None for a static resource."""
    s = str(uri)
    if not s.startswith(SCHEME):
        raise PolicyError("not a policy resource URI: %r" % uri)
    suffix = s[len(SCHEME):].strip("/")
    if suffix in STATIC:
        return suffix, None
    prefix, _, tail = suffix.partition("/")
    if prefix in TEMPLATES and tail:
        return prefix, tail
    raise PolicyError(
        "unknown policy resource %r; static: %s; templated: %s"
        % (uri, ", ".join(sorted(STATIC)),
           ", ".join(SCHEME + t["uri_template"][len(SCHEME):] for t in templates())))
