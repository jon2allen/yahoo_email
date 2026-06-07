#!/usr/bin/env bash
# Get the directory of this script
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

# Add output logging to sync.log in the same directory
exec >> "$DIR/sync.log" 2>&1

echo "=========================================="
echo "Sync started: $(date)"
echo "=========================================="

# Run sync for all folders with python -u (unbuffered output) to enable real-time logs
python3 -u ./yahoo_email_cli.py sync --all

echo "Sync finished: $(date)"
echo "=========================================="
