from argparse import ArgumentParser
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml


MICROK8S_MANIFEST = "2b1fa3d83f9f6acbcc40d5508702d3e4d96043644f1f07d40f08b7149919dca4"
CALICO_MANIFEST = "3368e62807b949438842e31f46c9b6df741731b4c755d0a622dd062b2cb20495"
IMAGE_DIGESTS = {
    "quay.io/calico/calico": "sha256:c8b397f3be89eb1fa802f92e45f6bad0b37875ff1a6e42354d0cb2feeb76d6cf",
    "quay.io/calico/node": "sha256:130a90a5b429eae4d9f682e6480e31a907a124d774eda7c1d0272ae897ccc56d",
    "quay.io/calico/third-party-cni-plugins": "sha256:b8e6d42ed564abc78b2546f71aacf0216fb8eb49659edf88946b87d275d9f28d",
}
NODE = ("DaemonSet", "calico-node")
CONTROLLERS = ("Deployment", "calico-kube-controllers")
CONFIG = ("ConfigMap", "calico-config")
ADMIN_NETWORK_POLICY = ("CustomResourceDefinition", "adminnetworkpolicies.policy.networking.k8s.io")


def load_manifest(path, expected_hash):
    content = path.read_bytes()
    if sha256(content).hexdigest() != expected_hash:
        raise ValueError(f"{path.name} does not match the rehearsed manifest")
    return {
        (doc["kind"], doc["metadata"]["name"]): doc
        for doc in yaml.safe_load_all(content)
        if doc
    }


def adapt_workload(key, original, candidate):
    source = original[key]["spec"]
    target = candidate[key]["spec"]
    if source["selector"] != target["selector"]:
        raise ValueError(f"{key[1]} selector changed")

    source_pod = source["template"]["spec"]
    target_pod = target["template"]["spec"]
    volumes = {volume["name"]: volume for volume in source_pod.get("volumes", [])}
    for index, volume in enumerate(target_pod.get("volumes", [])):
        if volume["name"] in volumes:
            target_pod["volumes"][index] = deepcopy(volumes[volume["name"]])

    for group in ("initContainers", "containers"):
        previous = {container["name"]: container for container in source_pod.get(group, [])}
        for container in target_pod.get(group, []):
            image, version = container["image"].rsplit(":", 1)
            if version != "v3.33.1":
                raise ValueError(f"Unexpected Calico version in {container['name']}")
            container["image"] = f"{image}@{IMAGE_DIGESTS[image]}"
            if container["name"] in previous:
                settings = previous[container["name"]]
                merged = {item["name"]: item for item in container.get("env", [])}
                merged.update((item["name"], item) for item in settings.get("env", []))
                if merged:
                    container["env"] = list(merged.values())
                if "resources" in settings:
                    container["resources"] = deepcopy(settings["resources"])

    if key == NODE:
        node = next(item for item in target_pod["containers"] if item["name"] == "calico-node")
        ipip = next(item for item in node["env"] if item["name"] == "CALICO_IPV4POOL_IPIP")
        ipip["value"] = "Never"
        for probe in ("readinessProbe", "livenessProbe"):
            command = node[probe]["exec"]["command"]
            node[probe]["exec"]["command"] = [flag for flag in command if not flag.startswith("--bird-")]


def write_manifests(output, name, manifest):
    for suffix, crds in (("crds", True), ("workloads", False)):
        objects = [doc for doc in manifest.values() if (doc["kind"] == "CustomResourceDefinition") == crds]
        (output / f"{name}-{suffix}.yaml").write_text(
            yaml.safe_dump_all(objects, sort_keys=False, explicit_start=True),
            encoding="utf-8",
        )


def main():
    parser = ArgumentParser(description="Prepare the rehearsed GTi Calico 3.33.1 upgrade and rollback manifests.")
    parser.add_argument("microk8s_manifest", type=Path)
    parser.add_argument("upstream_manifest", type=Path)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()

    try:
        original = load_manifest(args.microk8s_manifest, MICROK8S_MANIFEST)
        candidate = load_manifest(args.upstream_manifest, CALICO_MANIFEST)
        if original[CONFIG]["data"]["calico_backend"] != "vxlan":
            raise ValueError("Expected GTi to use the VXLAN backend")
        if ADMIN_NETWORK_POLICY not in original or ADMIN_NETWORK_POLICY in candidate:
            raise ValueError("Unexpected AdminNetworkPolicy CRD layout")

        candidate[CONFIG] = deepcopy(original[CONFIG])
        for key in (NODE, CONTROLLERS):
            adapt_workload(key, original, candidate)

        with TemporaryDirectory(dir=args.output_dir.parent) as temporary:
            prepared = Path(temporary) / "manifests"
            prepared.mkdir(mode=0o700)
            write_manifests(prepared, "candidate", candidate)
            write_manifests(prepared, "incumbent", original)
            args.output_dir.mkdir(mode=0o700)
            prepared.replace(args.output_dir)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
