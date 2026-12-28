# GTi MicroK8s maintenance

## Prepare the Calico 3.33.1 upgrade

Start with a private local copy of GTi's
`/var/snap/microk8s/current/args/cni-network/cni.yaml`. Use the manifest from
MicroK8s 1.36.2 revision 9092 with Calico 3.29.3.
The preparer verifies both input hashes before writing output.

```bash
curl -fLO https://raw.githubusercontent.com/projectcalico/calico/v3.33.1/manifests/calico.yaml
uv run --no-project --with PyYAML==6.0.3 \
  python infrastructure/beelink/gti-microk8s/prepare-calico-3331.py \
  microk8s-calico.yaml calico.yaml calico-prepared
```

The four generated files split candidate and rollback CRDs from workload and
supporting objects. The candidate uses immutable Calico images and preserves GTi's
VXLAN settings, host paths, and existing resource settings. Use scoped apply
operations that retain the installed AdminNetworkPolicy CRD.

Use the generated files for the coordinated Calico maintenance window. Recheck
the current live manifest, cached candidate and incumbent images, API readiness,
and server-side dry run. Take a fresh dqlite and CNI configuration checkpoint
and verify its restore with [the dqlite checker](check-dqlite-restore.sh).
Verify DNS, allowed and denied routes, ordinary pod creation, and the registry,
Fission, NATS and volume checks before accepting the rollout.

Use `check-calico-settings.py` to compare the saved and observed settings. Each
snapshot is a JSON list of Calico `IPPool` and `FelixConfiguration` objects reduced
to `kind`, `uid`, and `spec`. Use strict comparison for preflight and rollback.

During the 3.33.1 candidate check, pass `--candidate-proxy-mode` with the result
from the live kube-proxy `/proxyMode` endpoint. The checker requires iptables
mode and VXLAN-only pools, then accounts for the exact four defaults in the
candidate CRDs. Existing explicit settings and object identities must match.

After the temporary witness pod is Ready, run
`sudo ./check-calico-witness-service.sh <namespace>` on GTi before starting
its allowed and denied clients. Kubernetes can mark the pod and its
EndpointSlice ready before kube-proxy has installed the IPv4 forwarding rule.
The helper waits for the matching EndpointSlice and iptables destination.
Keep the actual HTTP checks from both clients against the pod IP, the
Service ClusterIP and the fully qualified Service name. If the helper times
out or either client gives the wrong result, stop the rollout.

[Calico 3.33.1 release](https://github.com/projectcalico/calico/releases/tag/v3.33.1) ·
[Calico upgrade documentation](https://docs.tigera.io/calico/latest/operations/upgrading/kubernetes-upgrade)
