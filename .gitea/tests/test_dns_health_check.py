"""Exercise the DNS watchdog's exit status without contacting any resolvers."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
PEER = "192.0.2.12"
LOCAL = "127.0.0.1"

DIG = """#!/bin/sh
set -eu
printf '%s\\n' "$4" >> "$PROBE_LOG"
case "$4" in
    @127.0.0.1) result=$LOCAL_REPLY ;;
    @192.0.2.12) result=$PEER_REPLY ;;
    *) exit 99 ;;
esac
case "$result" in
    answer) printf '%s\\n' 192.0.2.200 ;;
    timeout) printf '%s\\n' 192.0.2.200; exit 9 ;;
    servfail) exit 0 ;;
    no_address) printf '%s\\n' 'alias.example.' ;;
    *) exit 99 ;;
esac
"""


class DNSHealthCheckTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.log = self.root / "probes"
        stub = self.root / "dig"
        stub.write_text(DIG)
        stub.chmod(0o700)
        template = (ROOT / "services/dnsdist/check_dnsdist.sh.j2").read_text()
        rendered = template.replace("{{ keepalived_check_domain | default('github.com') }}", "probe.example.")
        rendered = rendered.replace("{{ vrrp_unicast_peer | quote }}", PEER)
        self.assertNotIn("{{", rendered)
        self.script = self.root / "check_dnsdist.sh"
        self.script.write_text(rendered)

    def assert_check(self, local, peer, status, servers):
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                   PROBE_LOG=str(self.log), LOCAL_REPLY=local, PEER_REPLY=peer)
        process = subprocess.run(["bash", str(self.script)], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, status, process.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["@" + server for server in servers])

    def test_healthy_local_resolver_does_not_probe_the_peer(self):
        self.assert_check("answer", "timeout", 0, [LOCAL])

    def test_handoff_follows_a_successful_peer_probe(self):
        self.assert_check("timeout", "answer", 1, [LOCAL, PEER])

    def test_shared_failure_keeps_the_vip_owner_eligible(self):
        self.assert_check("servfail", "timeout", 0, [LOCAL, PEER])

    def test_a_reply_without_an_address_does_not_trigger_handoff(self):
        self.assert_check("servfail", "no_address", 0, [LOCAL, PEER])


if __name__ == "__main__":
    unittest.main()
