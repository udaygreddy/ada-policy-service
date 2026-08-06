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

## Tools

All read-only. No parameter can carry client data.

| Tool | Returns |
|---|---|
| `get_manifest` | Version of every policy artifact — lets a client detect a stale snapshot |
| `get_ruleset` | The validation rule catalog + `ruleset_version` |
| `get_taxonomy` | Document catalog: type → system, method, sensitivity |
| `get_connector(provider)` | Export navigation for one source system |
| `get_remediation(doc_type, provider)` | The exact re-export fix for a failed check |
| `get_required_quarters(ref_date)` | Which quarterly filing(s) to request, and any fallback |
| `get_state_rules(state_codes)` | Conditional requirements by state |
| `get_form(form_id)` | A blank ADP-owned form (POA, Form 8655) |
| `get_procedure(section)` | Operational detail for one workflow phase — **not** the security rules |

## The procedure is split by risk class

`get_procedure` serves the workflow's *operational* half — question wording,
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
  policy.py     load + verify the pinned bundle   (stdlib only)
  tools.py      the 8 tool implementations        (stdlib only)
  server.py     MCP transport shell               (uses the SDK)
policy/         the pinned bundle — pulled, never authored here
scripts/
  pull_policy.sh  pin a policy version and write MANIFEST.json
tests/
  test_invariants.py   pull-only / no-client-data (the important one)
  test_tools.py        loading, verification, tool behaviour
```

**`policy.py` and `tools.py` are stdlib-only on purpose.** Everything that
decides *what gets served* is plain Python, so it can be tested and audited
without installing anything; the SDK is only the transport shell. That is why
`run_tests.sh` needs no venv.

## Run

```sh
# pin a policy version from an ada checkout
scripts/pull_policy.sh --from-repo /path/to/ada

# tests (stdlib only)
./run_tests.sh

# serve over stdio
python3 -m venv .venv && ./.venv/bin/pip install -e .
ADA_POLICY_DIR=./policy ./.venv/bin/python -m ada_policy_service.server
```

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
