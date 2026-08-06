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

while [ $# -gt 0 ]; do
  case "$1" in
    --from-repo)    SRC_REPO="$2"; shift 2 ;;
    --from-tarball) TARBALL="$2";  shift 2 ;;
    --version)      VERSION="$2";  shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

rm -rf "$DEST"; mkdir -p "$DEST/connectors" "$DEST/forms"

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
  if [ -z "$VERSION" ] && [ -f "$SRC_REPO/VERSION" ]; then
    VERSION="$(tr -d '[:space:]' < "$SRC_REPO/VERSION")"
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
