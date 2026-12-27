#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")/.."

invalid_bundle() {
    printf 'Ansible collections bundle: %s\n' "$1" >&2
    exit 1
}

read -r requirements_sha bundle_commit manifest_sha extra < .gitea/ansible-collections.lock
if [[ ! $requirements_sha =~ ^[0-9a-f]{64}$ || ! $bundle_commit =~ ^[0-9a-f]{40}$ ||
    ! $manifest_sha =~ ^[0-9a-f]{64}$ || -n $extra ]]; then
    invalid_bundle 'invalid lock file'
fi
if [[ $(sha256sum requirements.yml | cut -d ' ' -f 1) != "$requirements_sha" ]]; then
    invalid_bundle 'requirements.yml changed without updating the bundle lock'
fi

git fetch --no-tags origin "refs/ansible-collections/$manifest_sha"
if [[ $(git rev-parse --verify 'FETCH_HEAD^{commit}') != "$bundle_commit" ]]; then
    invalid_bundle 'the fetched bundle does not point to the locked commit'
fi

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
git archive "$bundle_commit" collections | tar -xf - -C "$scratch"
cd "$scratch/collections"
if [[ $(sha256sum SHA256SUMS | cut -d ' ' -f 1) != "$manifest_sha" ]]; then
    invalid_bundle 'unexpected artifact manifest'
fi
archives=()
while read -r digest filename extra; do
    if [[ ! $digest =~ ^[0-9a-f]{64}$ || ! $filename =~ ^\./[A-Za-z0-9_.-]+\.tar\.gz$ || -n $extra ]]; then
        invalid_bundle 'invalid artifact manifest entry'
    fi
    archives+=("$filename")
done < SHA256SUMS
if (( ${#archives[@]} == 0 )); then
    invalid_bundle 'artifact manifest is empty'
fi
sha256sum -c SHA256SUMS
ansible-galaxy collection install --offline --force "${archives[@]}"
