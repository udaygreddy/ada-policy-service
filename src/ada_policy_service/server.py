"""
server.py — MCP transport shell.

Deliberately thin. Everything that decides *what* gets served lives in
policy.py and tools.py, which are stdlib-only and testable without the SDK.
This module only exposes them over MCP.

The tool list is generated from tools.REGISTRY, so there is exactly one place
where "what tools exist" is defined — the same place the invariant test reads.
Adding a tool here without going through the registry is not possible.

Run:  python -m ada_policy_service.server        (stdio transport)
Env:  ADA_POLICY_DIR   path to the pinned policy bundle (default: ./policy)
"""
import asyncio
import json
import os
import re
import sys

from . import policy as policy_mod
from . import resources as resources_mod
from . import tools as tools_mod

# How often to notice that ADP republished the pinned policy. Cheap: one hash of
# MANIFEST.json, and only a changed hash triggers a reload. Overridable so the
# wire test does not have to wait a minute to observe a notification.
WATCH_INTERVAL_SECONDS = float(os.environ.get("ADA_POLICY_WATCH_SECONDS", "60"))

# Human-readable descriptions + JSON Schema for each registered tool. Kept
# beside the registry rather than inside it so tools.py stays dependency-free
# and readable as plain logic.
SCHEMAS = {
    "get_manifest": (
        "Current version of every policy artifact. Call this first to detect a "
        "stale local policy snapshot.",
        {"type": "object", "properties": {}, "required": []}),
    "get_ruleset": (
        "The validation rule catalog (validations.yaml) to judge documents "
        "against, plus its ruleset_version.",
        {"type": "object", "properties": {}, "required": []}),
    "get_taxonomy": (
        "The document catalog: doc types mapped to source system, collection "
        "method and sensitivity.",
        {"type": "object", "properties": {}, "required": []}),
    "get_connector": (
        "Export navigation for one source system.",
        {"type": "object",
         "properties": {"provider": {
             "type": "string",
             "description": "e.g. paychex_export, paylocity_export, intuit"}},
         "required": ["provider"]}),
    "get_remediation": (
        "The exact re-export fix for a failed check, for this provider. Show "
        "it to the client immediately on a validation failure.",
        {"type": "object",
         "properties": {
             "doc_type": {"type": "string",
                          "description": "taxonomy doc_type, e.g. employee_masterfile"},
             "provider": {"type": "string",
                          "description": "paychex | paylocity | qbo"}},
         "required": ["doc_type", "provider"]}),
    "get_required_quarters": (
        "Which quarterly filing(s) to request for a given date, and whether a "
        "fallback quarter is acceptable. Never guess quarters; ask here.",
        {"type": "object",
         "properties": {"ref_date": {"type": "string",
                                     "description": "YYYY-MM-DD"}},
         "required": ["ref_date"]}),
    "get_state_rules": (
        "Conditional requirements triggered by the states a client operates in "
        "(e.g. IA BEN, OR BIN, DC/OK POA).",
        {"type": "object",
         "properties": {"state_codes": {
             "type": "array", "items": {"type": "string"},
             "description": "two-letter state codes, e.g. [\"IL\",\"IA\"]"}},
         "required": ["state_codes"]}),
    "get_form": (
        "A blank ADP-owned form the client must complete (POA, Form 8655).",
        {"type": "object",
         "properties": {"form_id": {"type": "string"}},
         "required": ["form_id"]}),
    "get_procedure": (
        "Operational detail for one workflow phase (question wording, sub-step "
        "order, provider routing). The security rules and workspace setup are "
        "NOT served — follow those from your local PROCEDURE.md.",
        {"type": "object",
         "properties": {"section": {
             "type": "string",
             "description": "phase-0 | phase-a | phase-b | phase-b5 | phase-c "
                            "| troubleshooting"}},
         "required": ["section"]}),
}


# Deprecated aliases carry the pointer to their resource in the description
# itself — that is the only text a model reliably sees when choosing.
_ALIAS_RESOURCE = {
    "get_manifest":    "policy://manifest",
    "get_ruleset":     "policy://ruleset",
    "get_taxonomy":    "policy://taxonomy",
    "get_connector":   "policy://connector/<provider>",
    "get_remediation": "policy://remediation/<doc_type>/<provider>",
    "get_form":        "policy://form/<form_id>",
    "get_procedure":   "policy://procedure/<section>",
}


def _describe(name):
    """Tool description, with a deprecation pointer where one applies."""
    desc = SCHEMAS[name][0]
    uri = _ALIAS_RESOURCE.get(name)
    if uri:
        desc = ("DEPRECATED — read the resource %s instead; this tool is kept "
                "only for older clients and returns the same content. %s"
                % (uri, desc))
    return desc


def _missing_schemas():
    """Registered tools with no schema — exposed without documentation."""
    return sorted(set(tools_mod.REGISTRY) - set(SCHEMAS))


def build_server(holder, bus=None):
    """Wire the policy surface onto an MCPServer.

    Two primitives, chosen by what each thing is:
      - resources for published documents (resources.py) — a URI read, so it
        cannot receive client data by construction;
      - tools for the two entries that compute from an input (tools.py).

    Both registries are the single source of truth for what exists, and the
    invariant tests read them. Nothing is exposed without going through one.
    """
    from mcp.server.mcpserver import MCPServer

    missing = _missing_schemas()
    if missing:
        raise RuntimeError(
            "registered tool(s) without a schema: %s — document them in "
            "SCHEMAS before exposing them" % ", ".join(missing))

    server = MCPServer(name="ada-policy-service", subscriptions=bus)

    for name in sorted(tools_mod.REGISTRY):
        server.add_tool(
            _make_handler(holder, name),
            name=name,
            description=_describe(name),
            structured_output=False,
        )

    _register_resources(server, holder)
    return server


def _register_resources(server, holder):
    """Publish each policy document at its own URI.

    Concrete URIs, not just templates: a host lists resources from every
    connected server into one flat namespace, so `policy://procedure/phase-b`
    being visible by name is what keeps this findable next to a dozen unrelated
    entries. Templates are registered too, for anything added after startup.
    """
    from mcp.server.mcpserver.resources import FunctionResource

    for spec in resources_mod.enumerate_concrete(holder.current):
        uri = spec["uri"]
        server.add_resource(FunctionResource(
            uri=uri,
            name=spec["name"],
            title=spec["title"],
            description=spec["description"],
            mime_type=spec["mime_type"],
            # Read through the holder, not the bundle captured at startup, so a
            # refreshed policy serves immediately.
            fn=_make_reader(holder, uri),
        ))

    for prefix, spec in sorted(resources_mod.TEMPLATES.items()):
        server.resource(
            resources_mod.SCHEME + spec["pattern"],
            name=prefix,
            title=spec["title"],
            description=spec["description"],
            mime_type=spec["mime"],
        )(_make_template_reader(holder, prefix, spec["pattern"]))


def _make_reader(holder, uri):
    def read():
        return resources_mod.read(holder.current, uri)
    read.__name__ = "read_" + re.sub(r"[^a-z0-9]+", "_",
                                     uri[len(resources_mod.SCHEME):].lower())
    return read


def _make_template_reader(holder, prefix, pattern):
    """Build a reader whose signature matches the template's placeholders."""
    import inspect
    params = re.findall(r"\{(\w+)\}", pattern)
    unknown = [p for p in params if p not in resources_mod.ALLOWED_IDENTIFIERS]
    if unknown:
        raise RuntimeError(
            "resource template %r uses non-allow-listed identifier(s): %s"
            % (pattern, ", ".join(unknown)))

    def read(**kwargs):
        tail = "/".join(str(kwargs[p]) for p in params)
        return resources_mod.read(
            holder.current, "%s%s/%s" % (resources_mod.SCHEME, prefix, tail))

    read.__name__ = "read_" + prefix
    read.__signature__ = inspect.Signature([
        inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY, annotation=str)
        for p in params])
    read.__annotations__ = {p: str for p in params}
    return read


def _make_handler(holder, name):
    """Build the async handler for one registered tool.

    Errors are returned as text rather than raised: a client asking for an
    unknown connector should get a usable message, not a broken session.
    """
    _fn, params = tools_mod.REGISTRY[name]

    async def handler(**kwargs):
        try:
            result = tools_mod.call(holder.current, name, kwargs)
        except (policy_mod.PolicyError, ValueError) as e:
            return "error: %s" % e
        return (result if isinstance(result, str)
                else json.dumps(result, indent=2, sort_keys=True))

    handler.__name__ = name
    # MCPServer derives the input schema from the signature, so declare the
    # registered parameters explicitly rather than leaving **kwargs.
    handler.__signature__ = _signature_for(params)
    handler.__annotations__ = {p: _ANNOT.get(p, str) for p in params}
    return handler


_ANNOT = {"state_codes": list}


def _signature_for(params):
    import inspect
    return inspect.Signature([
        inspect.Parameter(p, inspect.Parameter.KEYWORD_ONLY,
                          annotation=_ANNOT.get(p, str))
        for p in params
    ])


def uris_for_changed_files(bundle, changed):
    """Map changed bundle files to the resource URIs that expose them."""
    hit = set()
    for rel in changed:
        if rel == "validations.yaml":
            hit.add(resources_mod.SCHEME + "ruleset")
            # Remediation is derived from the ruleset, so it moves with it.
            hit.update(r["uri"] for r in resources_mod.enumerate_concrete(bundle)
                       if r["name"].startswith("remediation/"))
        elif rel == "taxonomy.yaml":
            hit.add(resources_mod.SCHEME + "taxonomy")
        elif "/" in rel:
            d, fn = rel.split("/", 1)
            stem = fn.rsplit(".", 1)[0]
            prefix = {"connectors": "connector", "forms": "form",
                      "procedure": "procedure"}.get(d)
            if prefix:
                hit.add("%s%s/%s" % (resources_mod.SCHEME, prefix, stem))
    # A republish always moves the manifest.
    hit.add(resources_mod.SCHEME + "manifest")
    return sorted(hit)


async def _watch(holder, bus, interval=WATCH_INTERVAL_SECONDS):
    """Pick up a republished bundle without restarting the process.

    Two halves, and only one of them currently reaches clients:

    * **Reload — works, and is the part that matters.** A republish is noticed
      within `interval`, verified, and swapped in, so every later resource read
      serves the new policy. A bundle that fails verification is logged and
      discarded; the last known-good one keeps serving (PolicyHolder.refresh).
      Stale policy is recoverable, unverified policy is not.

    * **Push — wired, not yet deliverable.** Change events go onto the
      subscription bus, but `subscriptions/listen` (SEP-2575) is the only
      delivery path in this SDK and it is not dispatchable: the session
      negotiates 2025-11-25 on both stdio and streamable HTTP, and the modern
      wire is what routes that method. Verified by probing both transports —
      the server answers "Method not found". Publishing anyway costs nothing
      and starts working the day the wire does.

    Until then a client detects staleness by reading `policy://manifest` at the
    start of a run, which is what ADA's procedure already tells it to do.
    """
    from mcp.server.subscriptions import ResourcesListChanged, ResourceUpdated

    while True:
        await asyncio.sleep(interval)
        try:
            changed, err = holder.refresh()
        except Exception as e:                      # never kill the server
            print("policy watch error: %s" % e, file=sys.stderr)
            continue
        if err:
            print("policy reload REJECTED, still serving %s — %s"
                  % (holder.current.version, err), file=sys.stderr)
            continue
        if not changed:
            continue
        print("policy reloaded: version=%s (%d file(s) changed)"
              % (holder.current.version, len(changed)), file=sys.stderr)
        for uri in uris_for_changed_files(holder.current, changed):
            await _publish(bus, ResourceUpdated(uri=uri))
        await _publish(bus, ResourcesListChanged())


async def _publish(bus, event):
    """Publish one event. The bus protocol allows a sync or async publish, so
    accept either rather than assuming the in-process default."""
    result = bus.publish(event)
    if asyncio.iscoroutine(result):
        await result


async def _amain():
    try:
        holder = policy_mod.PolicyHolder()
    except policy_mod.PolicyError as e:
        # Refuse to start rather than serve unverified policy: served text
        # reaches client models as instructions.
        print("REFUSING TO START — %s" % e, file=sys.stderr)
        raise SystemExit(1)

    bundle = holder.current
    print("ada-policy-service: policy_version=%s ruleset_version=%s "
          "(%d files, %d resources)"
          % (bundle.version, bundle.manifest.get("ruleset_version"),
             len(bundle.describe()["files"]),
             len(resources_mod.enumerate_concrete(bundle))), file=sys.stderr)

    from mcp.server.subscriptions import InMemorySubscriptionBus
    bus = InMemorySubscriptionBus()
    server = build_server(holder, bus=bus)

    watcher = asyncio.ensure_future(_watch(holder, bus))
    try:
        await server.run_stdio_async()
    finally:
        watcher.cancel()


def main():
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
