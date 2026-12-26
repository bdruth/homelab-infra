#!/bin/bash
set -euo pipefail

here=$(cd -- "$(dirname -- "$0")" && pwd -P)
# shellcheck source=infrastructure/nas/librespeed/rollback.sh
source "$here/rollback.sh"
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT

old='old-image'
new='new-image'
docker=fake_docker
python=fake_sqlite

fake_docker() {
    local image id running
    read -r id image running < "$state/container"
    case "$3" in
        '{{.Id}} {{.Image}}') printf '%s %s\n' "$id" "$image";;
        '{{.Id}} {{.Image}} {{.State.Running}}') printf '%s %s %s\n' "$id" "$image" "$running";;
        '{{.Image}}') printf '%s\n' "$image";;
        *) return 2;;
    esac
}

fake_sqlite() {
    test "$scenario" != unreadable || return 1
    cat "$2/telemetry"
}

compose() {
    printf '%s\n' "$*" >> "$state/compose-actions"
    case "$1" in
        stop) printf 'candidate %s false\n' "$new" > "$state/container";;
        start)
            test "$scenario" != start-fails || return 1
            printf 'candidate %s true\n' "$new" > "$state/container"
            ;;
        up) printf 'incumbent %s true\n' "$old" > "$state/container";;
        *) return 2;;
    esac
}

endpoints() {
    grep -Fq ' true' "$state/container"
}

publish_compose() {
    cp -f "$1" "$compose_path"
}

fixture() {
    scenario=$1
    state="$scratch/$scenario"
    assets="$state/assets"
    rehearsal=$assets
    config="$state/live"
    compose_path="$state/compose.yml"
    mkdir -p "$assets" "$config" "$state/pre-config"
    printf '%s\n' old-compose > "$assets/compose.before.yml"
    printf '%s\n' new-compose > "$assets/compose.candidate.yml"
    cp -f "$assets/compose.candidate.yml" "$compose_path"
    printf 'candidate %s true\n' "$new" > "$state/container"
    printf '%s\n' before > "$state/pre-config/telemetry"
    cp -f "$state/pre-config/telemetry" "$state/sqlite.before"
    cp -f "$state/sqlite.before" "$config/telemetry"
    touch "$state/candidate-started"
}

expect_failed_cutover() {
    local result=0
    (rollback) > "$state/stdout" 2> "$state/stderr" || result=$?
    test "$result" -eq 1
}

for case_name in changed unreadable unchanged foreign-compose start-fails; do
    fixture "$case_name"
    if [[ "$case_name" != unchanged ]]; then
        printf '%s\n' accepted-write > "$config/telemetry"
    fi
    if [[ "$case_name" == foreign-compose ]]; then
        printf '%s\n' foreign > "$compose_path"
    fi
    expect_failed_cutover
    case "$case_name" in
        changed|unreadable)
            cmp "$compose_path" "$assets/compose.candidate.yml"
            grep -Fxq accepted-write "$config/telemetry"
            grep -Fxq before "$state/pre-config/telemetry"
            grep -Fxq "candidate $new true" "$state/container"
            test -f "$state/candidate-retained"
            test ! -e "$state/rolled-back"
            ;;
        unchanged)
            cmp "$compose_path" "$assets/compose.before.yml"
            grep -Fxq before "$config/telemetry"
            grep -Fxq "incumbent $old true" "$state/container"
            test -f "$state/rolled-back"
            test ! -e "$state/candidate-retained"
            ;;
        foreign-compose)
            grep -Fxq foreign "$compose_path"
            grep -Fxq "candidate $new true" "$state/container"
            test ! -e "$state/compose-actions"
            ;;
        start-fails)
            cmp "$compose_path" "$assets/compose.candidate.yml"
            grep -Fxq accepted-write "$config/telemetry"
            grep -Fxq before "$state/pre-config/telemetry"
            grep -Fxq 'start librespeed' "$state/compose-actions"
            test ! -e "$state/rolled-back"
            test ! -e "$state/candidate-retained"
            ;;
    esac
    printf '%s\n' "PASS $case_name"
done
