# NATS Messaging System Role

## Overview

This Ansible role deploys NATS, a lightweight and high-performance messaging system, on MicroK8s using the official NATS Helm chart. NATS provides messaging capabilities including pub/sub, request/reply, and JetStream for persistence.

## Features

- **High Performance**: Lightweight messaging with low latency
- **JetStream Support**: Optional persistent streaming and storage
- **Kubernetes Native**: Deployed using official NATS Helm charts
- **Scalable**: Configurable resource limits and clustering support
- **Integration Ready**: Compatible with Fission serverless framework

## Requirements

- MicroK8s cluster with Helm addon enabled
- Kubernetes access configured for Ansible
- `kubernetes.core` Ansible collection

## Role Variables

### Required Variables

None. All variables have sensible defaults.

### Optional Variables

The role pins both the Helm chart and the NATS server image. Override
`nats_chart_version` or `nats_server_image` when qualifying an upgrade. The
default namespace is `nats-system` and the default release name is `nats`.

A new release using the role defaults enables JetStream and requests a 10 GiB
claim from the cluster's default StorageClass. It exposes the NATS client port
through a ClusterIP Service. Monitoring is available inside the pod for chart
health checks.

An inventory definition of `nats_chart_values` replaces the role's default
values. Include the required JetStream settings when overriding those values.
For example, this inventory block requests a 20 GiB claim for a new release.

```yaml
nats_chart_values:
  config:
    jetstream:
      enabled: true
      fileStore:
        pvc:
          size: 20Gi
```

## Usage

### Deploy NATS

```bash
# Deploy NATS standalone
./services-pkgx-deploy.sh nats/main.yml

# Deploy and wait for readiness
./services-pkgx-deploy.sh nats/test-playbook.yml

# Check the running release without deploying
./services-pkgx-deploy.sh nats/check-playbook.yml
```

### Integration with Fission

To enable NATS integration with Fission:

```yaml
# In inventory or group_vars
enable_nats_integration: true
nats_url: "nats://nats.nats-system.svc.cluster.local:4222"
```

### NATS Connection Details

- NATS and JetStream clients use `nats://nats.nats-system.svc.cluster.local:4222`.
- To expose the pod's HTTP monitoring port through the Service, enable
  `service.ports.monitor.enabled` in the release values.

## Dependencies

- `microk8s` role (automatically included)
- MicroK8s Helm addon

## Testing

Both validation entry points check that the NATS StatefulSet is ready and that
its Service has a ready endpoint on the named NATS client port. The read-only
entry point uses the same Kubernetes checks without running the deployment role.

## Architecture

```text
┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐
│   Fission       │    │      NATS       │    │   Applications  │
│   Functions     │◄──►│   Messaging     │◄──►│   & Services    │
│                 │    │   (Port 4222)   │    │                 │
└─────────────────┘    └─────────────────┘    └─────────────────┘
                              │
                    ┌─────────────────┐
                    │   JetStream     │
                    │   Persistence   │
                    │   (Port 9222)   │
                    └─────────────────┘
```

## Security Considerations

- NATS runs within Kubernetes cluster networking
- ClusterIP service type provides internal access only
- JetStream data is persisted in PVCs
- No external exposure by default (configure ingress if needed)

## Recovering an externally managed JetStream volume

Restore the JetStream data and bind its existing PVC before deploying. Preserve
the release's existing volume configuration when upgrading. A StatefulSet's
claim templates cannot be changed in place. The role checks claims referenced by
`podTemplate.merge.spec.volumes` or a `podTemplate.patch` that adds a volume at
`/spec/volumes/-`. The read-only check also verifies that the StatefulSet
references those claims.

## Troubleshooting

### Check NATS pods
```bash
kubectl get pods -n nats-system
```

### View NATS logs
```bash
kubectl logs -n nats-system statefulset/nats -c nats
```

### Test NATS connectivity
```bash
kubectl run nats-test --rm -it --image=natsio/nats-box:latest -- /bin/sh
# Inside the pod:
nats pub test "hello world" --server=nats://nats.nats-system.svc.cluster.local:4222
```

## License

MIT
