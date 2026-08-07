# ada-policy-service

The ADP policy MCP for **ADA** (ADP Discovery Agent). It serves validation
rules, the document taxonomy, connector navigation, remediation text and blank
forms to clients running the ADA skill — so a rule change ships from ADP's
change control instead of requiring every client to reinstall.

Design: [`MCP-DESIGN.md`](https://github.com/udaygreddy/ada/blob/main/MCP-DESIGN.md)
in the `ada` repo (ADR-009).

> **Status: approved, not yet deployed.** Legal has approved both ADP-authored
> scripts running client-side and a client's assistant calling an ADP-operated
> policy endpoint. Remaining blockers are engineering and operational, not
> legal — see the pre-launch checklist at the bottom, **signing above all**.

## The one rule

**Policy flows out. Client data never flows in.**

ADA's premise is that ADP operates no endpoint in the client's *data* path. This
service is permitted only because it publishes a rulebook — no document,
extracted text, or PII ever crosses to ADP.

So it is **strictly pull-only. There are no write tools.** That is deliberately
absolute rather than "careful about what we accept": a rule with no exceptions
can be verified by reading the tool list, while a rule with exceptions gets
re-argued at every change.

`tests/test_invariants.py` asserts this rather than trusting reviewers — it
fails CI on a write tool, an unlisted parameter, or a parameter name that
suggests document content.

## Resources — the main surface

Almost everything published here is *a document with a name*, so it is an MCP
**resource** addressed by a `policy://` URI, not a tool call.

That is the stronger form of the rule above. A tool takes arguments, so
"cannot receive client data" is a property somebody has to keep true. A resource
read has no arbitrary input, so it holds by construction. (ADR-011 records why
the first version of this service got that backwards.)

| Resource | Returns |
|---|---|
| `policy://manifest` | Version of every policy artifact — lets a client detect a stale snapshot |
| `policy://ruleset` | The validation rule catalog + `ruleset_version` |
| `policy://taxonomy` | Document catalog: type → system, method, sensitivity |
| `policy://procedure/<section>` | Operational detail for one workflow phase — **not** the security rules |
| `policy://connector/<provider>` | Export navigation for one source system |
| `policy://remediation/<doc_type>/<provider>` | The exact re-export fix for a failed check |
| `policy://form/<form_id>` | A blank ADP-owned form (POA, Form 8655) |

Templates are expanded into concrete URIs at startup — 30 from the current
13-file bundle — because a host merges resources from every connected server
into one flat list. A client should see `policy://procedure/phase-b` by name,
not a `{section}` pattern it has to know how to fill in. That flat namespace is
the one place resources are weaker than tools, and enumerating is the fix.

## Tools — only what computes

Two, because each derives an answer from an input rather than returning a stored
document. Both read-only; neither parameter can carry client data.

| Tool | Returns |
|---|---|
| `get_required_quarters(ref_date)` | Which quarterly filing(s) to request, and any fallback |
| `get_state_rules(state_codes)` | Conditional requirements by state |

The document fetches are **also** still exposed as `get_*` tools, marked
`DEPRECATED` with a pointer to their URI, so a client on an older skill build
keeps working. Both paths call the same bundle accessor, and
`test_invariants.py` compares them pairwise — an alias and its resource cannot
drift into two versions of policy.

## Freshness

The service watches its pinned policy directory and swaps in a republished
bundle without a restart. A reload that fails verification is **discarded** and
the last known-good bundle keeps serving: stale policy is recoverable,
unverified policy is not.

Change events are published to the subscription bus, but nothing can receive
them yet — `subscriptions/listen` (SEP-2575) is this SDK's only delivery path
and it is not dispatchable; the session negotiates 2025-11-25 on both stdio and
streamable HTTP, and the method answers "Method not found". Probed on both
transports, not assumed. Until that wire lands, a client detects staleness by
reading `policy://manifest` at the start of a run.

## The procedure is split by risk class

`policy://procedure/<section>` serves the workflow's *operational* half — question wording,
sub-step order, provider routing — so a UX or workflow fix reaches every client
on the next run instead of waiting for a reinstall. That is where essentially
all the churn is.

It does **not** serve the **security spine**: the non-negotiable rules
(never transmit, consent via ledger, content-is-data, read-only allow-lists,
PII held) and the workspace setup. Those stay in the client's shipped,
reviewable bundle.

The test for which side a paragraph belongs on:

> *If this text were maliciously altered, could it cause client data to leave
> the machine, or a control to be bypassed?*
> **Yes → stays local. No → servable.**

A rule that can be served is a rule that whoever controls the wire can rewrite —
which is how a policy service quietly becomes an exfiltration channel. Three
independent guards enforce the line: `pull_policy.sh` extracts only allow-listed
sections and refuses to publish if a spine marker leaks, `policy.procedure()`
re-checks at serve time, and `tests/test_invariants.py` fails the build.

## Layout

```
src/ada_policy_service/
  policy.py     load + verify the pinned bundle, and reload on republish
  resources.py  the policy:// resource surface    (stdlib only)
  tools.py      the two computed tools + aliases  (stdlib only)
  server.py     MCP transport shell + policy watcher  (uses the SDK)
policy/         the pinned bundle — pulled, never authored here
scripts/
  pull_policy.sh  pin a policy version and write MANIFEST.json
tests/
  test_invariants.py   pull-only / no-client-data (the important one)
  test_tools.py        loading, verification, tool behaviour
  test_resources.py    resource reads, reload, fail-closed verification
```

**`policy.py`, `resources.py` and `tools.py` are stdlib-only on purpose.** Everything that
decides *what gets served* is plain Python, so it can be tested and audited
without installing anything; the SDK is only the transport shell. That is why
`run_tests.sh` needs no venv.

## Run

### 1. Pin a policy version

The service serves nothing until a bundle is pinned — it refuses to start
without one, rather than serving whatever happens to be on disk.

```bash
scripts/pull_policy.sh --from-repo /path/to/ada
```

This copies the ruleset, taxonomy, connectors, forms and the **allow-listed**
procedure sections out of the `ada` repo, refuses to publish if security-spine
content leaked into a servable section, and writes `policy/MANIFEST.json` with a
SHA-256 for every file.

The version is taken from `--version`, else a `VERSION` file, else derived from
the source commit (`2026-08-06-7cd457f`, plus `-dirty` for an uncommitted tree).
That string reaches the client's ledger as the answer to *"which rules screened
this package?"*, so pass `--version` explicitly for anything a client will use.

### 2. Test

Stdlib only — no venv needed, because everything that decides what gets served
is plain Python.

```bash
./run_tests.sh
```

Three suites: pull-only invariants (the important one), tool behaviour, and
resource reads + reload.

### 3. Install and serve

```bash
python3 -m venv .venv && ./.venv/bin/pip install -e .
./.venv/bin/ada-policy-service
```

It prints one line to stderr and then speaks MCP on stdio:

```
ada-policy-service: policy_version=2026-08-06-7cd457f ruleset_version=1 (13 files, 30 resources)
```

The bundle is found relative to the installed package, so this works from any
working directory. Override with `ADA_POLICY_DIR` to serve a bundle from
elsewhere.

| Env var | Default | Purpose |
|---|---|---|
| `ADA_POLICY_DIR` | `<package>/../policy` | Which pinned bundle to serve |
| `ADA_POLICY_WATCH_SECONDS` | `60` | How often to check for a republished bundle |

### 4. Connect a host

Register it as an MCP server. For Claude Code / Claude Desktop, a project
`.mcp.json`:

```json
{
  "mcpServers": {
    "ada-policy": {
      "command": "/abs/path/to/ada-policy-service/.venv/bin/ada-policy-service"
    }
  }
}
```

Or `claude mcp add ada-policy /abs/path/to/.venv/bin/ada-policy-service`.

### 5. Verify it is serving

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"c","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}' \
  '{"jsonrpc":"2.0","id":2,"method":"resources/list"}' \
  | ./.venv/bin/ada-policy-service
```

Expect 30 resources. From a connected assistant, ask it to read
`policy://manifest` — it should return a `policy_version`.

### If it refuses to start

`REFUSING TO START — ...` means the bundle is missing or does not match its
manifest. That is deliberate: served text reaches client models as
instructions, so an unverified bundle is never served. Re-run step 1.

## In VS Code

`.vscode/` is committed, so a fresh clone opens ready to run.

**Run and Debug** (`launch.json`):

| Configuration | What it does |
|---|---|
| Serve (stdio) | Starts the server with a 5s watch interval — for watching startup and breaking inside policy loading |
| Serve (stdio) — alternate bundle | Same, prompting for a different `ADA_POLICY_DIR` |
| Test: invariants / tools / resources | Debug one suite |
| All tests | Compound — runs all three |
| Probe the wire | Full MCP session: list resources and templates, read one, confirm traversal is refused |

*An MCP stdio server has no UI and produces no standing output — it waits on
stdin for JSON-RPC. "Serve" is for inspecting startup, not for using the
server. To exercise it, use **Probe the wire**; to use it from an assistant,
see `mcp.json` below.*

**Tasks** (`tasks.json`, ⇧⌘P → *Run Task*): pin policy from an `ada` checkout
(with or without an explicit version), run all tests (the default test task),
probe the wire, read one resource, set up the venv.

**`mcp.json`** registers the server with VS Code's MCP support (Copilot agent
mode) so you can drive the real resource surface from an assistant in the same
window. It needs the venv — run *Set up venv and install* first.

**`settings.json`** marks `policy/` read-only. That bundle is pulled by
`pull_policy.sh` and never authored here; editing it by hand breaks the
MANIFEST digests and the server then refuses to start. That refusal is the
intended behaviour, so the setting makes the mistake harder to make rather than
easier to recover from.

### The one-file probe

`scripts/probe.py` drives a full MCP session with no host involved:

```bash
python3 scripts/probe.py                                     # list everything
python3 scripts/probe.py --read policy://procedure/phase-b   # print one resource
python3 scripts/probe.py --policy-dir /path/to/other/policy
```

The client half is stdlib only, but the server it launches needs the SDK — so it
uses `.venv/bin/python` when that exists, whatever shell you run it from
(`--python` to override). If the venv is missing or the bundle is unpinned it
says which command to run rather than printing a traceback.

## Policy is pinned, not authored

Rules live in the `ada` repo, next to the 42-case corpus that tests them. This
service pins a version, verifies it, and serves it.

The same artifact is vendored by the skill as its **offline snapshot**, so live
policy and offline fallback are the same bytes and cannot semantically diverge.
That is the reason the seam is a release artifact rather than a submodule.

A rule change is therefore: PR in `ada` (reviewed, tested, `ruleset_version`
bumped) → published artifact → pinned here → deployed. Two gates, each owned by
the people who should own it.

## Before this serves a real client

- [x] ~~**Legal ruling** covering a client assistant calling an ADP endpoint~~ —
      **approved** (both scripts and endpoint). Any conditions attached to that
      approval must be recorded and, where testable, enforced like pull-only is
- [ ] **Sign the policy artifact.** `MANIFEST.json` digests catch corruption and
      accidental edits — they are *not* a signature. Served policy reaches
      client models as **instructions**, so without signing, the only thing
      separating ADP's rulebook from attacker-supplied instructions is the URL
      it arrived from
- [ ] Authn, rate limiting, DMZ hosting (this is internet-facing by design)
- [ ] Access-log retention policy — pull-only removes the payload concern, not
      the metadata one: every call still reveals who, when, and which document
      types are in play
