"""Select the infrastructure deployment scope from a verified push range."""

import re
import subprocess
import sys

PIHOLE_VARS = b"services/pihole/vars/main.yml"
PUSHOVER_FIELDS = (b"pushover_token", b"pushover_user_id")
CREDENTIAL_FILES = {
    PIHOLE_VARS: (b"", PUSHOVER_FIELDS),
    b"services/nut/defaults/main.yml": (b"", PUSHOVER_FIELDS),
    b"services/inventory.yml": (
        b"      ",
        (b"open_webui_watchdog_pushover_token", b"open_webui_watchdog_pushover_user"),
    ),
}
ENCRYPTED_HEADER = b"\x00GITCRYPT\x00"
DNS_ROOTS = (b"infrastructure/dns/", b"services/dnsdist/", b"services/pihole/")
DNS_SUPPORT_FILES = {
    b".gitea/tests/test_dns_health_check.py",
    b".gitea/tests/test_pihole_deployment.py",
    b".gitea/workflows/dns-deployment-checks.yml",
    b"deploy.sh",
    b"infrastructure/pihole-deployment-mode.py",
}
COLLECTION_FILES = {b"requirements.yml", b".gitea/ansible-collections.lock"}
AWS_COLLECTION = re.compile(
    rb'^  - name: amazon\.aws\n    version: "==[0-9]+\.[0-9]+\.[0-9]+"$',
    re.MULTILINE,
)


def git(*args, input_bytes=None):
    return subprocess.run(
        ["git", *args], input=input_bytes, capture_output=True, check=True
    ).stdout


def mask_credentials(contents, indentation, fields):
    """Keep every byte other than the two verified scalar credentials."""
    for field in fields:
        pattern = re.compile(
            rb"^(" + indentation + field + rb":[ \t]*)(['\"]?)[a-zA-Z0-9]{30}\2([ \t]*\r?)$",
            re.MULTILINE,
        )
        contents, count = pattern.subn(rb"\1\2<CREDENTIAL>\2\3", contents)
        if count != 1:
            return None
    return contents


def masked_file(commit, path):
    blob = git("show", commit + ":" + path.decode("ascii"))
    if not blob.startswith(ENCRYPTED_HEADER):
        raise ValueError("A credential source is not encrypted in Git.")
    contents = git("crypt", "smudge", input_bytes=blob)
    if contents.startswith(ENCRYPTED_HEADER):
        raise ValueError("Git-crypt is locked.")
    return mask_credentials(contents, *CREDENTIAL_FILES[path])


def only_aws_collection_changed(before, head):
    """Allow the Pi-hole collection bump when other requirements are identical."""
    try:
        old = git("show", before + ":requirements.yml")
        new = git("show", head + ":requirements.yml")
    except subprocess.CalledProcessError:
        return False
    old_masked, old_count = AWS_COLLECTION.subn(b"<AWS_COLLECTION>", old)
    new_masked, new_count = AWS_COLLECTION.subn(b"<AWS_COLLECTION>", new)
    return old != new and old_count == new_count == 1 and old_masked == new_masked


def deployment_mode(before):
    if not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", before):
        raise ValueError("The deployment base is not a commit ID.")
    head = git("rev-parse", "HEAD").decode("ascii").strip()
    if head == before:
        raise ValueError("The deployment range is empty.")
    git("merge-base", "--is-ancestor", before, head)
    changed = set(git("diff", "--no-renames", "--name-only", "-z", before, head).split(b"\0"))
    changed.discard(b"")
    if PIHOLE_VARS in changed and changed <= CREDENTIAL_FILES.keys():
        for path in sorted(changed):
            previous = masked_file(before, path)
            if previous is None or previous != masked_file(head, path):
                break
        else:
            return "pihole-backup-notification"
    dns_files = {path for path in changed if path.startswith(DNS_ROOTS)}
    support_files = changed - dns_files
    if dns_files and support_files <= (DNS_SUPPORT_FILES | COLLECTION_FILES):
        if not support_files & COLLECTION_FILES or only_aws_collection_changed(before, head):
            return "dns-only"
    return "full"


if __name__ == "__main__":
    try:
        print(deployment_mode(sys.argv[1]))
    except (subprocess.CalledProcessError, ValueError, IndexError):
        sys.exit("Could not verify the Pi-hole deployment range and encrypted credential files.")
