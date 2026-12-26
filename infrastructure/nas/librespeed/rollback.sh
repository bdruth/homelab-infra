#!/bin/bash

# The controller and test harness supply the paths and image IDs.
# shellcheck disable=SC2154
wait_endpoints() {
    local attempt
    for ((attempt = 0; attempt < 16; attempt++)); do
        if endpoints 2>/dev/null; then
            return 0
        fi
        sleep 2
    done
    return 1
}

resume_candidate() {
    local expected=$1
    [[ "$expected" == *" $new" ]] || return 1
    cmp -s "$compose_path" "$assets/compose.candidate.yml" || return 1
    test "$("$docker" inspect --format '{{.Id}} {{.Image}}' librespeed)" = "$expected" || return 1
    compose start librespeed > "$state/candidate-resume.log" 2>&1 || return 1
    test "$("$docker" inspect --format '{{.Id}} {{.Image}} {{.State.Running}}' librespeed)" = "$expected true" || return 1
    wait_endpoints > "$state/http.candidate-retained" || return 1
    touch "$state/candidate-retained"
}

rollback() {
    trap - ERR
    local candidate_identity
    printf '%s\n' 'Cutover failed verification. Checking rollback safety.' >&2
    if cmp -s "$compose_path" "$assets/compose.candidate.yml"; then
        candidate_identity=$("$docker" inspect --format '{{.Id}} {{.Image}}' librespeed) || exit 1
        if ! compose stop -t 12 librespeed > "$state/rollback-stop.log" 2>&1; then
            resume_candidate "$candidate_identity" || true
            exit 1
        fi
        if [ -f "$state/candidate-started" ]; then
            if ! "$python" "$rehearsal/sqlite-check.py" "$config" > "$state/sqlite.rollback-current" ||
                ! cmp -s "$state/sqlite.before" "$state/sqlite.rollback-current"; then
                printf '%s\n' 'Candidate data changed or cannot be verified. Preserving both data copies.' >&2
                if ! resume_candidate "$candidate_identity"; then
                    printf '%s\n' 'Candidate could not be confirmed healthy after recovery.' >&2
                fi
                exit 1
            fi
            mv -f "$config" "$state/candidate-failed-config" || exit 1
            if ! mv -f "$state/pre-config" "$config"; then
                mv -f "$state/candidate-failed-config" "$config" || exit 1
                resume_candidate "$candidate_identity" || true
                exit 1
            fi
        fi
        publish_compose "$assets/compose.before.yml" || exit 1
    elif ! cmp -s "$compose_path" "$assets/compose.before.yml"; then
        printf '%s\n' 'Compose changed concurrently. Retained recovery data.' >&2
        exit 1
    fi
    compose up -d --no-deps --pull never librespeed > "$state/rollback-up.log" 2>&1 || exit 1
    if test "$("$docker" inspect --format '{{.Image}}' librespeed)" = "$old" &&
        wait_endpoints > "$state/http.rolled-back"; then
        touch "$state/rolled-back"
    fi
    exit 1
}
