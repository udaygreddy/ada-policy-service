"""
policy.py — load and verify the pinned ADA policy bundle.

The policy content (validation rules, document taxonomy, connector navigation,
remediation, forms) is authored and tested in the `ada` repo and published as a
signed, versioned artifact. This service does not author policy; it pins a
version, verifies it, and serves it.

That direction matters: the artifact the skill vendors as its offline snapshot
and the artifact this service serves are the *same bytes*, so live policy and
offline fallback cannot semantically diverge.

Stdlib only — deliberately. The MCP SDK is the transport shell; everything that
decides what gets served is plain Python so it can be tested and audited without
installing anything.
"""
import hashlib
import json
import os

# Files that make up a policy bundle. Anything not listed here is not served.
BUNDLE_FILES = {
    "validations.yaml": "ruleset",
    "taxonomy.yaml": "taxonomy",
}
BUNDLE_DIRS = {
    "connectors": "connector",
    "forms": "form",
    "procedure": "procedure",
}

# Markers that identify the procedure's security spine. These must never appear
# in a servable section: the non-negotiable rules and workspace setup stay in
# the client's reviewable bundle, because a rule that can be served is a rule
# that can be rewritten by whoever controls the wire. See ADR-010.
SPINE_MARKERS = (
    "Non-negotiable rules",
    "You never send data anywhere",
    "Workspace & paths",
)


class PolicyError(Exception):
    """Raised when a bundle is missing, malformed, or fails verification."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


class PolicyBundle:
    """An immutable, verified view over a pinned policy directory.

    Everything the service can serve is read once at load time. There is no
    method here that writes, uploads, or accepts document content — see
    tests/test_invariants.py, which asserts that property rather than trusting it.
    """

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.manifest = self._load_manifest()
        self.version = self.manifest.get("policy_version")
        self._files = {}
        self._load_all()

    # ---------- loading ----------

    def _load_manifest(self):
        path = os.path.join(self.root, "MANIFEST.json")
        if not os.path.isfile(path):
            raise PolicyError(
                "no MANIFEST.json in %s — run scripts/pull_policy.sh to pin a "
                "published policy version" % self.root)
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except ValueError as e:
            raise PolicyError("MANIFEST.json is not valid JSON: %s" % e)

    def _read(self, rel):
        path = os.path.join(self.root, rel)
        if not os.path.isfile(path):
            raise PolicyError("bundle is missing %s" % rel)
        with open(path, "r", encoding="utf-8") as f:
            return f.read()

    def _load_all(self):
        for name in BUNDLE_FILES:
            self._files[name] = self._read(name)
        for d in BUNDLE_DIRS:
            dpath = os.path.join(self.root, d)
            if not os.path.isdir(dpath):
                continue
            for fn in sorted(os.listdir(dpath)):
                if fn.startswith("."):
                    continue
                self._files["%s/%s" % (d, fn)] = self._read(os.path.join(d, fn))

    # ---------- integrity ----------

    def verify(self):
        """Check every bundle file against the digests in MANIFEST.json.

        Returns a list of problems; empty means the bundle is intact. The
        service refuses to start on a non-empty result: serving unverified
        policy would mean the only thing separating ADP's rulebook from
        attacker-supplied instructions is the URL it arrived from.
        """
        problems = []
        digests = self.manifest.get("files") or {}
        if not digests:
            return ["MANIFEST.json lists no file digests"]
        for rel, expected in sorted(digests.items()):
            path = os.path.join(self.root, rel)
            if not os.path.isfile(path):
                problems.append("missing: %s" % rel)
                continue
            actual = sha256_file(path)
            if actual != expected:
                problems.append("digest mismatch: %s" % rel)
        extra = sorted(set(self._files) - set(digests))
        for rel in extra:
            problems.append("present but not in manifest: %s" % rel)
        return problems

    # ---------- read accessors (the only kind that exists) ----------

    def files(self):
        """Bundle-relative path -> content, for change detection. A copy: the
        loaded bundle stays immutable."""
        return dict(self._files)

    def ruleset(self):
        return self._files["validations.yaml"]

    def taxonomy(self):
        return self._files["taxonomy.yaml"]

    def connector(self, provider):
        rel = "connectors/%s.md" % _slug(provider)
        if rel not in self._files:
            raise PolicyError(
                "unknown connector %r; available: %s"
                % (provider, ", ".join(self.connectors())))
        return self._files[rel]

    def connectors(self):
        return sorted(k.split("/", 1)[1][:-3] for k in self._files
                      if k.startswith("connectors/") and k.endswith(".md"))

    def procedure(self, section):
        """One servable procedure section (operational detail only).

        The security spine is not in the bundle at all — `pull_policy.sh`
        extracts only allow-listed sections — but this re-checks at serve time
        rather than trusting the pull step, because the consequence of getting
        it wrong is an attacker-rewritable instruction set.
        """
        rel = "procedure/%s.md" % _slug(section)
        if rel not in self._files:
            raise PolicyError(
                "unknown procedure section %r; available: %s"
                % (section, ", ".join(self.procedures())))
        body = self._files[rel]
        leaked = [m for m in SPINE_MARKERS if m in body]
        if leaked:
            raise PolicyError(
                "refusing to serve %s: it contains security-spine content (%s). "
                "The spine stays in the client's reviewable bundle."
                % (rel, ", ".join(leaked)))
        return body

    def procedures(self):
        return sorted(k.split("/", 1)[1][:-3] for k in self._files
                      if k.startswith("procedure/") and k.endswith(".md"))

    def form(self, form_id):
        for ext in (".md", ".pdf", ".txt"):
            rel = "forms/%s%s" % (_slug(form_id), ext)
            if rel in self._files:
                return self._files[rel]
        raise PolicyError(
            "unknown form %r; available: %s" % (form_id, ", ".join(self.forms())))

    def forms(self):
        return sorted(os.path.splitext(k.split("/", 1)[1])[0]
                      for k in self._files if k.startswith("forms/"))

    def describe(self):
        """Manifest view: what is pinned, and at what version."""
        return {
            "policy_version": self.version,
            "published_at": self.manifest.get("published_at"),
            "source": self.manifest.get("source"),
            "ruleset_version": self.manifest.get("ruleset_version"),
            "connectors": self.connectors(),
            "forms": self.forms(),
            "procedure_sections": self.procedures(),
            "files": sorted(self._files),
        }


def _slug(value):
    """Constrain a caller-supplied identifier to a safe filename fragment.

    Callers pass provider/form identifiers. Nothing else from a request ever
    reaches the filesystem, and this prevents traversal even so.
    """
    s = str(value).strip().lower().replace(" ", "_")
    return "".join(c for c in s if c.isalnum() or c in "_-")


def default_root():
    """Where the pinned bundle lives.

    Resolved against the installed package, not the process working directory.
    A host launches this server from wherever it happens to be — the client's
    project folder, a service manager's root — and a cwd-relative default meant
    the server refused to start anywhere but its own source tree.
    """
    env = os.environ.get("ADA_POLICY_DIR")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    # src/ada_policy_service/ -> repo root
    candidate = os.path.join(os.path.dirname(os.path.dirname(here)), "policy")
    return candidate if os.path.isdir(candidate) else "policy"


def load(root=None):
    """Load and verify the pinned bundle. Raises PolicyError if unusable."""
    root = root or default_root()
    bundle = PolicyBundle(root)
    problems = bundle.verify()
    if problems:
        raise PolicyError("policy bundle failed verification:\n  - "
                          + "\n  - ".join(problems))
    return bundle


class PolicyHolder:
    """Holds the current bundle and swaps it when the published policy changes.

    Subscriptions only mean something if there is something to notice. A bundle
    is immutable once loaded, so the change source is the pinned directory
    itself: `refresh()` reloads when MANIFEST.json's digest moves.

    Fail-closed on purpose. A reload that does not verify is discarded and the
    last known-good bundle keeps serving — a client mid-run gets stale policy,
    which is recoverable, rather than unverified policy, which is not.
    """

    def __init__(self, root=None):
        self.root = os.path.abspath(root or default_root())
        self.current = load(self.root)
        self._stamp = self._manifest_stamp()

    def _manifest_stamp(self):
        path = os.path.join(self.root, "MANIFEST.json")
        try:
            return sha256_file(path)
        except OSError:
            return None

    def refresh(self):
        """Reload if the pinned policy moved.

        Returns (changed, error). `changed` lists the resource-affecting keys
        that differ; `error` is set when a reload was attempted and rejected.
        """
        stamp = self._manifest_stamp()
        if stamp is None or stamp == self._stamp:
            return [], None
        try:
            fresh = load(self.root)
        except PolicyError as e:
            # Do not advance the stamp: retry on the next tick in case the
            # publisher is mid-write rather than serving a corrupt bundle.
            return [], str(e)
        changed = _changed_files(self.current, fresh)
        self.current, self._stamp = fresh, stamp
        return changed, None


def _changed_files(old, new):
    """Bundle-relative paths that were added, removed, or edited."""
    a, b = old.files(), new.files()
    keys = set(a) | set(b)
    return sorted(k for k in keys if a.get(k) != b.get(k))
