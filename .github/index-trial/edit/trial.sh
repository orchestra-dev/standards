#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 3 ]]; then
    echo "Usage: $0 SOURCE_CHECKOUT CHILD_COMMIT NEW_RESULTS_DIRECTORY" >&2
    exit 2
fi
source_repo=$(realpath "$1")
child=$(git -C "$source_repo" rev-parse --verify --end-of-options "$2^{commit}")
results=$(realpath -m "$3")
tools=$(cd -- "$(dirname -- "$0")" && pwd)
mkdir "$results"
cd "$results"
git init -q checkout
cd checkout
git fetch -q --depth=3 --no-tags "$source_repo" "$child"
git checkout -q --detach "$child^"
for ref in refs/notes/librarian-{runs,outcomes}; do
    git fetch -q --depth=1 --no-tags "$source_repo" "$ref:$ref"
    git rev-parse "$ref" >> "$results/notes"
done
uv sync -q --frozen --all-packages --project checks
python=$PWD/.venv/bin/python
verify() {
    local label=$1
    shift
    export TRIAL_TIMINGS="$results/$label/phases"
    mkdir -p "$TRIAL_TIMINGS"
    local status=0
    "$python" -I "$@" > "$results/$label/verify.log" 2> "$results/$label/stderr" || status=$?
    if [[ ! -s "$TRIAL_TIMINGS/total.json" || $status -gt 1 ]]; then
        tail -c 3000 "$results/$label/stderr" >&2
        exit 2
    fi
    echo "$status" > "$results/$label/status"
}

unset LIBRARIAN_SCIP LIBRARIAN_DB
verify parent "$tools/../verify.py"
[[ $(cat "$results/parent/status") == 0 ]]
parent_index=$PWD/.git/librarian
git checkout -q --detach "$child"
changed=$(git diff --name-only HEAD^ HEAD)
candidate_start=$SECONDS
"$python" -I "$tools/index.py" "$parent_index" "$results/candidate" | tee "$results/index.log"
export LIBRARIAN_DB="$results/candidate/librarian.db"
export LIBRARIAN_SCIP="$results/candidate/index.scip"
cp "$parent_index/librarian.db" "$LIBRARIAN_DB"
verify candidate "$tools/plan.py" "$changed"
echo "$((SECONDS - candidate_start))" > "$results/candidate/elapsed"
unset LIBRARIAN_SCIP LIBRARIAN_DB
mkdir "$results/parent-index"
cp "$parent_index"/index.scip{,.json,.deps.json} "$results/parent-index"
full_start=$SECONDS
verify full "$tools/../verify.py"
echo "$((SECONDS - full_start))" > "$results/full/elapsed"
cmp "$results/candidate/status" "$results/full/status"
"$python" -B "$tools/compare.py" "$results/parent-index" "$results/candidate" "$parent_index" \
    "$results/parent/verify.log" "$results/candidate/verify.log" "$results/full/verify.log"
echo "Candidate wall time: $(cat "$results/candidate/elapsed")s"
echo "Full wall time: $(cat "$results/full/elapsed")s"
