#!/usr/bin/env bash
#
# LogForge CLI examples.
#
# Every command here runs against the 1.1 CLI surface:
#
#   * --interval is gone: use --rate (logs per second) or --distribution.
#   * --jitter only applies to --distribution even.
#   * an existing output file is an error: pass --force (or --append).
#   * stats, warnings and progress go to stderr; logs and --print-config go to
#     stdout, so `logforge generate ... | jq` works.
#
# Override the binary to run against a venv:  LOGFORGE=/path/to/bin/logforge ./cli_examples.sh
set -euo pipefail

LOGFORGE="${LOGFORGE:-logforge}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$HERE/output"

echo "LogForge CLI Examples"
echo "===================="
echo ""

mkdir -p "$OUT"

echo "1. Basic log generation"
echo "----------------------"
"$LOGFORGE" generate --count 1000 --format standard --output "$OUT/basic.log" --force
echo ""

echo "2. JSON logs with custom fields"
echo "------------------------------"
"$LOGFORGE" generate \
  --count 5000 \
  --format json \
  --output "$OUT/json_logs.json" \
  --force \
  --custom-fields '{"app": "example", "version": "1.0", "env": "dev"}'
echo ""

echo "3. Apache access logs at a fixed rate"
echo "------------------------------------"
# Two of {--count, --duration, --rate} pin the window; the third is derived.
"$LOGFORGE" generate \
  --count 10000 \
  --format apache_combined \
  --output "$OUT/access.log" \
  --force \
  --duration 1h
echo ""

echo "4. Compressed syslog"
echo "-------------------"
# Compression needs a real file: a compressed stream to stdout is refused.
"$LOGFORGE" generate \
  --count 25000 \
  --format syslog \
  --output "$OUT/system.log.gz" \
  --force \
  --compression gzip
echo ""

echo "5. High-performance generation"
echo "-----------------------------"
"$LOGFORGE" generate \
  --count 100000 \
  --format json \
  --output "$OUT/high_perf.json" \
  --force \
  --workers 4 \
  --batch-size 10000
echo ""

echo "6. Custom log level distribution"
echo "-------------------------------"
# Weights, not probabilities: they are normalized, and you are told when they
# did not already sum to 1.
"$LOGFORGE" generate \
  --count 5000 \
  --format json \
  --output "$OUT/custom_dist.json" \
  --force \
  --level-dist '{"INFO": 0.8, "WARNING": 0.15, "ERROR": 0.05}'
echo ""

echo "7. CSV with chosen columns"
echo "-------------------------"
# --format-option picks the columns and the header row.
"$LOGFORGE" generate \
  --count 10000 \
  --format csv \
  --output "$OUT/analysis.csv" \
  --force \
  --format-option 'fields=["timestamp", "level", "component", "message"]' \
  --custom-fields '{"component": "api-gateway"}'
echo ""

echo "8. Nginx logs, bursty arrival"
echo "----------------------------"
"$LOGFORGE" generate \
  --count 20000 \
  --format nginx \
  --output "$OUT/nginx.log" \
  --force \
  --duration 6h \
  --distribution exponential
echo ""

echo "9. Even distribution with jitter"
echo "-------------------------------"
"$LOGFORGE" generate \
  --count 20000 \
  --format nginx \
  --output "$OUT/nginx_jitter.log" \
  --force \
  --duration 6h \
  --distribution even \
  --jitter 0.3
echo ""

echo "10. Multiple compression codecs"
echo "------------------------------"
for compression in gzip bz2 lzma; do
  echo "  Generating with $compression compression..."
  "$LOGFORGE" generate \
    --count 5000 \
    --format json \
    --output "$OUT/compressed_${compression}.json" \
    --force \
    --compression "$compression"
done
echo ""

echo "11. Reproducible output"
echo "----------------------"
# --seed alone is not enough: the window has to be pinned too, or 'now' moves.
"$LOGFORGE" generate \
  --count 1000 \
  --format json \
  --output "$OUT/repro_a.json" \
  --force \
  --seed 20260301 \
  --end-time 2026-03-01T12:00:00+00:00 \
  --duration 1h
"$LOGFORGE" generate \
  --count 1000 \
  --format json \
  --output "$OUT/repro_b.json" \
  --force \
  --seed 20260301 \
  --end-time 2026-03-01T12:00:00+00:00 \
  --duration 1h
if cmp -s "$OUT/repro_a.json" "$OUT/repro_b.json"; then
  echo "  identical output for the same seed and window"
else
  echo "  MISMATCH: same seed and window produced different bytes" >&2
  exit 1
fi
echo ""

echo "12. Anomalies with an out-of-band label file"
echo "-------------------------------------------"
# The log lines stay clean; ground truth goes to a JSONL sidecar keyed by line
# number. Pass --annotate if you want the anomaly in the line itself.
"$LOGFORGE" generate \
  --count 5000 \
  --format json \
  --output "$OUT/anomalous.json" \
  --force \
  --seed 20260301 \
  --end-time 2026-03-01T12:00:00+00:00 \
  --duration 6h \
  --anomalies \
  --anomaly-rate 0.05 \
  --labels-out "$OUT/anomalous.labels.jsonl" \
  --labels-format jsonl
echo "  labels: $(wc -l < "$OUT/anomalous.labels.jsonl") lines"
echo ""

echo "13. Configuration file example"
echo "-----------------------------"
cat > "$OUT/example_config.json" << EOF
{
  "total_logs": 15000,
  "level_distribution": {
    "levels": {
      "DEBUG": 0.2,
      "INFO": 0.6,
      "WARNING": 0.15,
      "ERROR": 0.05
    }
  },
  "output": {
    "format": "json",
    "file_path": "$OUT/config_based.json.gz",
    "compression": "gzip",
    "if_exists": "overwrite"
  },
  "performance": {
    "batch_size": 5000,
    "workers": 2
  },
  "custom_fields": {
    "service": "example-service",
    "version": "2.0.0",
    "datacenter": "us-west-2"
  }
}
EOF

"$LOGFORGE" generate --config "$OUT/example_config.json"
echo ""

echo "14. Flags beat the config file"
echo "-----------------------------"
# Only flags you actually typed override the file, so this generates 250.
"$LOGFORGE" generate --config "$OUT/example_config.json" --count 250
echo ""

echo "15. Show the resolved configuration"
echo "----------------------------------"
# --print-config writes JSON to stdout and feeds straight back into --config.
"$LOGFORGE" generate --count 1000 --format json --print-config \
  > "$OUT/resolved_config.json"
"$LOGFORGE" validate-config "$OUT/resolved_config.json"
echo ""

echo "16. Validation and initialization"
echo "--------------------------------"
"$LOGFORGE" init-config \
  --output "$OUT/new_config.json" \
  --format apache_common \
  --count 50000 \
  --force
"$LOGFORGE" validate-config "$OUT/new_config.json"
echo ""

echo "17. Dry run"
echo "----------"
"$LOGFORGE" generate --count 1000000 --format gelf --duration 7d --dry-run
echo ""

echo "18. List available formats"
echo "-------------------------"
"$LOGFORGE" list-formats
echo ""

echo "19. Preview a format before committing to it"
echo "-------------------------------------------"
"$LOGFORGE" preview --format logfmt --count 3
echo ""

echo "20. Custom template"
echo "------------------"
"$LOGFORGE" generate \
  --count 1000 \
  --format custom \
  --template '[{timestamp}] {level:8} | {component} | {message}' \
  --custom-fields '{"component": "api-gateway"}' \
  --output "$OUT/custom_template.log" \
  --force
head -1 "$OUT/custom_template.log"
echo ""

echo "21. Performance benchmark"
echo "-----------------------"
# Writes to os.devnull unless you say otherwise.
"$LOGFORGE" benchmark --count 50000 --format json --iterations 3 \
  --output "$OUT/benchmark.json"
echo ""

echo "22. GELF format for Graylog"
echo "--------------------------"
"$LOGFORGE" generate \
  --count 5000 \
  --format gelf \
  --output "$OUT/graylog.json" \
  --force \
  --custom-fields '{"facility": "app", "hostname": "server01"}'
echo ""

echo "23. CEF format for security tooling"
echo "----------------------------------"
"$LOGFORGE" generate \
  --count 3000 \
  --format cef \
  --output "$OUT/security.log" \
  --force \
  --level-dist '{"WARNING": 0.6, "ERROR": 0.3, "CRITICAL": 0.1}'
echo ""

echo "24. Rotation"
echo "-----------"
rm -f "$OUT/rotated.log" "$OUT"/rotated.log.[0-9]
"$LOGFORGE" generate \
  --count 50000 \
  --format standard \
  --output "$OUT/rotated.log" \
  --force \
  --max-file-size 256KB \
  --rotation-count 3
echo ""

echo "25. Summarize what was generated"
echo "-------------------------------"
"$LOGFORGE" analyze "$OUT/json_logs.json" --lines 1000
echo ""

echo "All CLI examples completed!"
echo "Check $OUT for generated files."
echo ""
echo "File sizes:"
ls -lh "$OUT" | grep -v "^d"
