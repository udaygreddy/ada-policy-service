#!/usr/bin/env python3
"""
probe.py — drive the server over a real MCP session, with no host involved.

Answers "is this thing actually serving?" without wiring it into an assistant
first. Starts the server on stdio, does the handshake, lists and reads the
resource surface, lists tools, and checks that a traversal URI is refused.

The client half is stdlib only — it is a debugging aid, not part of the served
surface. The *server* it launches needs the MCP SDK, so this picks up
`.venv/bin/python` automatically when it exists (`--python` to override).

Usage:
  python3 scripts/probe.py                    # use the repo's pinned bundle
  python3 scripts/probe.py --policy-dir DIR   # probe some other bundle
  python3 scripts/probe.py --read policy://ruleset
"""
import argparse
import json
import os
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_python():
    """The repo venv if it exists, else whatever is running this.

    The server needs the MCP SDK even though this client does not, and the
    common case is running `python3 scripts/probe.py` from a shell that has no
    venv active. Finding it here beats an import traceback from a subprocess.
    """
    venv = os.path.join(REPO, ".venv", "bin", "python")
    return venv if os.path.exists(venv) else sys.executable


class Session:
    """A minimal MCP stdio client: write a request, read until its id comes back."""

    def __init__(self, policy_dir=None, python=None):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "HOME": os.environ.get("HOME", "/tmp"),
               "PYTHONPATH": os.path.join(REPO, "src")}
        if policy_dir:
            env["ADA_POLICY_DIR"] = os.path.abspath(policy_dir)
        # Never inherit a watch interval from the shell: a probe should not
        # depend on ambient configuration to be reproducible.
        env["ADA_POLICY_WATCH_SECONDS"] = "3600"
        self.proc = subprocess.Popen(
            [python or default_python(), "-m", "ada_policy_service.server"],
            cwd=REPO, env=env, text=True, bufsize=1,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._id = 0

    def call(self, method, params=None):
        self._id += 1
        msg = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)
        while True:
            line = self.proc.stdout.readline()
            if not line:
                sys.exit(self._death_message())
            frame = json.loads(line)
            if frame.get("id") == self._id:
                return frame

    def _death_message(self):
        """Say what to do, not just that it died."""
        err = self.proc.stderr.read()
        # Missing SDK and unloadable SDK look different but need the same fix:
        # use an interpreter that has a working install. On Apple silicon an
        # x86_64 system `cryptography` produces the second kind.
        if "ModuleNotFoundError" in err or "ImportError" in err:
            return ("The server could not start — that interpreter cannot load "
                    "the MCP SDK.\n"
                    "  Run:  python3 -m venv .venv && ./.venv/bin/pip install -e .\n"
                    "  Then: python3 scripts/probe.py   (it finds .venv itself)\n\n"
                    + err.strip().splitlines()[-1][:300])
        if "REFUSING TO START" in err:
            return ("The server refused to start — the pinned bundle is missing "
                    "or fails verification.\n"
                    "  Run:  scripts/pull_policy.sh --from-repo /path/to/ada\n\n"
                    + err.strip())
        return "server exited without responding:\n" + err

    def notify(self, method, params=None):
        self._write({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def _write(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def handshake(self):
        r = self.call("initialize", {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "probe", "version": "0"}})
        if "error" in r:
            sys.exit("initialize failed: %s" % r["error"])
        self.notify("notifications/initialized")
        return r["result"]

    def close(self):
        self.proc.terminate()
        try:
            return self.proc.stderr.read()
        except ValueError:
            return ""


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--policy-dir", help="bundle to serve (default: the pinned one)")
    p.add_argument("--read", metavar="URI", action="append", default=[],
                   help="read this resource and print it in full; repeatable")
    p.add_argument("--python", help="interpreter to run the server with")
    a = p.parse_args()

    s = Session(a.policy_dir, a.python)
    info = s.handshake()
    print("server:      %s" % info["serverInfo"].get("name"))
    print("protocol:    %s" % info.get("protocolVersion"))

    if a.read:
        for uri in a.read:
            r = s.call("resources/read", {"uri": uri})
            if "error" in r:
                print("\n%s -> ERROR %s" % (uri, r["error"].get("message")))
                continue
            c = r["result"]["contents"][0]
            print("\n=== %s (%s) ===" % (uri, c.get("mimeType")))
            print(c.get("text", ""))
        s.close()
        return

    resources = s.call("resources/list")["result"]["resources"]
    print("resources:   %d" % len(resources))
    for r in resources:
        print("   %-48s %s" % (r["uri"], r.get("mimeType", "")))

    templates = s.call("resources/templates/list")["result"]["resourceTemplates"]
    print("\ntemplates:   %d" % len(templates))
    for t in templates:
        print("   %s" % t["uriTemplate"])

    tools = s.call("tools/list")["result"]["tools"]
    print("\ntools:       %d" % len(tools))
    for t in tools:
        mark = "  (deprecated)" if t["description"].startswith("DEPRECATED") else ""
        print("   %s%s" % (t["name"], mark))

    # Sample one read so the output proves content is reachable, not just listed.
    if resources:
        uri = next((r["uri"] for r in resources if r["uri"].endswith("manifest")),
                   resources[0]["uri"])
        c = s.call("resources/read", {"uri": uri})["result"]["contents"][0]
        text = c.get("text", "")
        print("\nsample read: %s -> %d chars" % (uri, len(text)))
        print("   %s" % " ".join(text.split())[:110])

    # A refusal is part of the contract, so probe it rather than assume it.
    bad = s.call("resources/read", {"uri": "policy://procedure/../validations"})
    refused = "error" in bad
    print("\ntraversal refused: %s%s"
          % (refused, "" if refused else "  <-- THIS IS A BUG"))

    err = s.close()
    if err.strip():
        print("\nserver stderr:")
        for line in err.strip().splitlines():
            print("   %s" % line)


if __name__ == "__main__":
    main()
