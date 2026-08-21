#!/usr/bin/env bash
# Re-measure the throughput figures quoted in docs/_includes/perf.md.
#
# This script only *prints* measurements. Paste them into
# docs/_includes/perf.md by hand (including the machine/OS/Python rows), then
# run `python scripts/gen_docs_samples.py` to copy the block into README.md.
#
# Nothing here is allowed to guess: if you cannot run it, do not update the
# numbers.
set -euo pipefail

COUNT="${COUNT:-1000000}"
BATCH="${BATCH:-100000}"
FORMATS="${FORMATS:-standard json apache_combined}"
PYTHON="${PYTHON:-python}"

DEVNULL="$("$PYTHON" -c 'import os; print(os.devnull)')"
START="2026-03-01T00:00:00+00:00"
END="2026-03-02T00:00:00+00:00"

echo "# Provenance ---------------------------------------------------------"
echo "Measured: $(date -u +%Y-%m-%d)"
echo "LogForge: $("$PYTHON" -m logforge.cli --version)"
if [ "$(uname -s)" = "Darwin" ]; then
    echo "Machine:  $(sysctl -n machdep.cpu.brand_string), $(sysctl -n hw.ncpu) cores, $(( $(sysctl -n hw.memsize) / 1024 / 1024 / 1024 )) GiB RAM"
    echo "OS:       macOS $(sw_vers -productVersion) (build $(sw_vers -buildVersion))"
else
    echo "Machine:  $(grep -m1 'model name' /proc/cpuinfo | cut -d: -f2- | xargs), $(nproc) cores, $(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) / 1024 / 1024 )) GiB RAM"
    echo "OS:       $(. /etc/os-release && echo "$PRETTY_NAME")"
fi
echo "Python:   $("$PYTHON" -c 'import platform; print(platform.python_version(), platform.python_compiler())')"
echo

# run <format> <workers|auto> <seeded|unseeded>
run() {
    local fmt="$1" workers="$2" seeding="$3"
    local -a extra=()
    [ "$workers" = "auto" ] || extra+=(--workers "$workers")
    [ "$seeding" = "unseeded" ] || extra+=(--seed 1)
    printf '## %s, workers=%s, %s\n' "$fmt" "$workers" "$seeding"
    "$PYTHON" -m logforge.cli generate \
        -c "$COUNT" -f "$fmt" \
        --start-time "$START" --end-time "$END" \
        -o "$DEVNULL" --batch-size "$BATCH" \
        "${extra[@]}" \
        --stats-json - --quiet --force
    echo
}

echo "# Sequential ---------------------------------------------------------"
for fmt in $FORMATS; do
    run "$fmt" 1 seeded
    run "$fmt" 1 unseeded
done

echo "# Parallel (workers auto = min(cpu_count, 8)) -------------------------"
run standard auto seeded
run standard auto unseeded
