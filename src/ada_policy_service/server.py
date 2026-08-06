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
import sys

from . import policy as policy_mod
from . import tools as tools_mod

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


def _missing_schemas():
    """Registered tools with no schema — exposed without documentation."""
    return sorted(set(tools_mod.REGISTRY) - set(SCHEMAS))


def build_server(bundle):
    """Wire the registry onto an MCPServer. Registry is the single source of
    truth for what exists; nothing can be exposed without going through it."""
    from mcp.server.mcpserver import MCPServer

    missing = _missing_schemas()
    if missing:
        raise RuntimeError(
            "registered tool(s) without a schema: %s — document them in "
            "SCHEMAS before exposing them" % ", ".join(missing))

    server = MCPServer(name="ada-policy-service")

    for name in sorted(tools_mod.REGISTRY):
        desc, schema = SCHEMAS[name]
        server.add_tool(
            _make_handler(bundle, name),
            name=name,
            description=desc,
            structured_output=False,
        )
    return server


def _make_handler(bundle, name):
    """Build the async handler for one registered tool.

    Errors are returned as text rather than raised: a client asking for an
    unknown connector should get a usable message, not a broken session.
    """
    _fn, params = tools_mod.REGISTRY[name]

    async def handler(**kwargs):
        try:
            result = tools_mod.call(bundle, name, kwargs)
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


async def _amain():
    try:
        bundle = policy_mod.load()
    except policy_mod.PolicyError as e:
        # Refuse to start rather than serve unverified policy: served text
        # reaches client models as instructions.
        print("REFUSING TO START — %s" % e, file=sys.stderr)
        raise SystemExit(1)

    print("ada-policy-service: policy_version=%s ruleset_version=%s (%d files)"
          % (bundle.version, bundle.manifest.get("ruleset_version"),
             len(bundle.describe()["files"])), file=sys.stderr)

    server = build_server(bundle)
    await server.run_stdio_async()


def main():
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
