#!/usr/bin/env bash
# Pin a policy version into ./policy/ and write MANIFEST.json.
#
# Policy is authored and tested in the `ada` repo and published from there. This
# service never authors policy — it pins a version, verifies it, and serves it.
# The same artifact is vendored by the skill as its offline snapshot, so live
# policy and offline fallback cannot semantically diverge.
#
# Usage:
#   scripts/pull_policy.sh --from-repo /path/to/ada [--version v1]
#   scripts/pull_policy.sh --from-tarball policy-v1.tar.gz
set -euo pipefail

DEST="$(cd "$(dirname "$0")/.." && pwd)/policy"
SRC_REPO=""; TARBALL=""; VERSION=""

# Procedure sections that MAY be served. Fail-closed: a heading not listed here
# is never extracted, so the security spine (non-negotiable rules, workspace
# setup) cannot reach the wire even if someone reorders PROCEDURE.md.
# See MCP-DESIGN.md "Serving the procedure" / ADR-010.
SERVABLE_SECTIONS="phase-0:## Phase 0
phase-a:## Phase A
phase-b:## Phase B —
phase-b5:## Phase B.5
phase-c:## Phase C
troubleshooting:## If something is wrong"

while [ $# -gt 0 ]; do
  case "$1" in
    --from-repo)    SRC_REPO="$2"; shift 2 ;;
    --from-tarball) TARBALL="$2";  shift 2 ;;
    --version)      VERSION="$2";  shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

rm -rf "$DEST"; mkdir -p "$DEST/connectors" "$DEST/forms" "$DEST/procedure"

if [ -n "$TARBALL" ]; then
  tar xzf "$TARBALL" -C "$DEST"
  echo "unpacked $TARBALL"
elif [ -n "$SRC_REPO" ]; then
  SKILL="$SRC_REPO/ada"
  [ -d "$SKILL" ] || { echo "not an ada checkout: $SRC_REPO" >&2; exit 1; }
  cp "$SKILL/validations.yaml" "$SKILL/taxonomy.yaml" "$DEST/"
  cp "$SKILL"/connectors/*.md "$DEST/connectors/" 2>/dev/null || true
  # Forms are ADP-owned blanks (POA, 8655). None exist in the skill yet.
  [ -d "$SKILL/forms" ] && cp "$SKILL"/forms/* "$DEST/forms/" 2>/dev/null || true
  # Split PROCEDURE.md by risk class: only allow-listed sections are extracted.
  # The spine (non-negotiable rules, workspace setup) stays in the skill and is
  # never served — enforced here and re-asserted in tests/test_invariants.py.
  python3 - "$SKILL/PROCEDURE.md" "$DEST/procedure" "$SERVABLE_SECTIONS" <<'PY'
import os, sys
src, outdir, spec = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(src, encoding="utf-8").read().splitlines()
wanted = []
for entry in spec.strip().splitlines():
    slug, heading = entry.split(":", 1)
    wanted.append((slug.strip(), heading.strip()))

# Index every top-level heading so we know where each section ends.
heads = [(i, l) for i, l in enumerate(lines) if l.startswith("## ")]
written = 0
for slug, prefix in wanted:
    start = None
    for idx, (i, l) in enumerate(heads):
        if l.startswith(prefix):
            start = i
            end = heads[idx + 1][0] if idx + 1 < len(heads) else len(lines)
            break
    if start is None:
        print("  WARN: no section matching %r (slug %s)" % (prefix, slug))
        continue
    body = "\n".join(lines[start:end]).rstrip() + "\n"
    with open(os.path.join(outdir, slug + ".md"), "w", encoding="utf-8") as f:
        f.write(body)
    written += 1
print("  extracted %d servable procedure section(s)" % written)
PY

  # Fail-closed guard: refuse to publish if any spine marker leaked into a
  # servable section. A rule that can be served is a rule that can be rewritten.
  if grep -rlE "Non-negotiable rules|You never send data anywhere|Workspace & paths" \
       "$DEST/procedure" >/dev/null 2>&1; then
    echo "ERROR: a servable procedure section contains spine content." >&2
    echo "The non-negotiable rules and workspace setup must never be served." >&2
    exit 1
  fi

  if [ -z "$VERSION" ] && [ -f "$SRC_REPO/VERSION" ]; then
    VERSION="$(tr -d '[:space:]' < "$SRC_REPO/VERSION")"
  fi
  # Derive one from the source commit rather than stamping "unversioned". This
  # string lands in the client's ledger and in the delivered package as the
  # answer to "which rules screened this?" — a placeholder there is worse than
  # an empty field, because it looks like an answer.
  if [ -z "$VERSION" ] && git -C "$SRC_REPO" rev-parse --git-dir >/dev/null 2>&1; then
    _sha="$(git -C "$SRC_REPO" rev-parse --short HEAD 2>/dev/null || true)"
    _day="$(git -C "$SRC_REPO" log -1 --format=%cs HEAD 2>/dev/null || true)"
    if [ -n "$_sha" ]; then
      VERSION="${_day}-${_sha}"
      # A dirty tree means the published bytes match no commit. Say so in the
      # version itself; it is the only place a later auditor will look.
      if [ -n "$(git -C "$SRC_REPO" status --porcelain 2>/dev/null)" ]; then
        VERSION="${VERSION}-dirty"
        echo "WARNING: source repo has uncommitted changes — stamping $VERSION" >&2
      fi
    fi
  fi
  echo "copied policy from $SKILL"
else
  echo "need --from-repo or --from-tarball" >&2; exit 2
fi

# Build MANIFEST.json: digests for every served file. policy.py verifies these
# at startup and refuses to serve a bundle that does not match.
python3 - "$DEST" "${VERSION:-unversioned}" <<'PY'
import hashlib, json, os, sys, datetime
root, version = sys.argv[1], sys.argv[2]

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(65536), b""):
            h.update(c)
    return "sha256:" + h.hexdigest()

files, ruleset_version = {}, None
for dirpath, _dirs, names in os.walk(root):
    for n in sorted(names):
        if n == "MANIFEST.json" or n.startswith("."):
            continue
        full = os.path.join(dirpath, n)
        rel = os.path.relpath(full, root)
        files[rel] = sha(full)

rules = os.path.join(root, "validations.yaml")
if os.path.isfile(rules):
    for line in open(rules, encoding="utf-8"):
        if line.startswith("ruleset_version:"):
            ruleset_version = line.split(":", 1)[1].strip()
            break

manifest = {
    "policy_version": version,
    "ruleset_version": ruleset_version,
    "published_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "source": "ada repo — policy is authored and tested there, served here",
    "files": files,
}
with open(os.path.join(root, "MANIFEST.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2, sort_keys=True)
print("pinned policy_version=%s ruleset_version=%s (%d files)"
      % (version, ruleset_version, len(files)))
PY

echo
echo "NOTE: MANIFEST digests give integrity against corruption and accidental"
echo "edits. They are NOT a signature. Before this serves real clients, the"
echo "published artifact must be SIGNED and verified here — see MCP-DESIGN.md"
echo "\"Integrity\": served policy reaches client models as instructions."
