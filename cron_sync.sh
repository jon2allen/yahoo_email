#!/usr/bin/env bash
# Get the directory of this script
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
cd "$DIR"

# Add output logging to sync.log in the same directory
exec >> "$DIR/sync.log" 2>&1

echo "=========================================="
echo "Sync started: $(date)"
echo "=========================================="

# Run fast rolling sync (last 2 days) for all folders to optimize speed/bandwidth.
# You can pass arguments to this script (e.g. ./cron_sync.sh) to override if needed.
DAYS_ARG="--days 2"
if [ "$#" -gt 0 ]; then
    DAYS_ARG="$@"
fi

python3 -u ./yahoo_email_cli.py sync --all $DAYS_ARG

# Index newly arrived emails into vector database if semantic search is enabled
python3 -u ./query_emails.py --index-sync

echo "Sync finished: $(date)"
echo "=========================================="
