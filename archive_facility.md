# Archive Facility - Design Discussion

## Origin

Started as a code review for performance issues across `client.py`, `database.py`,
`yahoo_email_cli.py`, and `mcp_server.py`. One medium-severity finding - the mbox
export resume scan - led to a discussion about incremental exports, which led to a
proposed "archive facility": named, reusable export definitions stored in SQLite.

## Performance review findings

### High impact
1. **No full-text index** - `database.py:294` (`search_emails`) runs
   `sender/subject/body_text LIKE '%word%'` per query word: full table scan over up
   to 100k rows, worse with large bodies. Recommendation: FTS5 virtual table over
   (sender, subject, body_text).
2. **N+1 connection pattern** - every `database.*` helper opens a fresh connection.
   `search_cmd` remote mode (`yahoo_email_cli.py:104-110`) and MCP background jobs
   (`mcp_server.py:427,469,568,599`) call `database.get_email(uid)` per UID - up to
   9,000 connections per bulk job. Recommendation: batch `get_emails(uids, folder)`
   helper with one connection and chunked `IN (...)`.
3. **`delete_email` does an IMAP `LIST` per delete** (`client.py:625`) just to find
   Trash. Recommendation: cache the Trash folder name per session.

### Medium
4. **Bug: `database.py:452`** - `query_emails_where` references undefined `DB_PATH`;
   should be `get_db_path()`. Breaks `bulk-move` at runtime.
5. **`export_to_mbox` full-mbox scan** (`client.py:703-710`) - rebuilds the
   Message-ID set by parsing the entire existing mbox on every run, O(total messages)
   each time. Slow for recurring incremental exports; fine for one-off exports.
6. **`ORDER BY (date = 'N/A') ASC, date DESC, uid DESC`** - expression on `date`
   blocks index use; normalize dates or add a sort column.

### Low / notes
- WAL + `synchronous=NORMAL` + busy timeout already set - good.
- `bulk_move_emails` DB update uses `uid IN (...)` without folder scoping - should
  be `WHERE folder = ? AND uid IN (...)` to match the `(folder, uid)` PK.
- `move_email` uses `UPDATE OR REPLACE` on the composite PK - can silently delete a
  conflicting row; plain `UPDATE` (as in `move_emails_batch`) is safer.

## The incremental-export problem

`export_to_mbox` supports resume via Message-ID dedup, but pays a full mbox parse
every run. Caching exported IDs in the DB was rejected for ad hoc exports: one-off
exports to fresh paths would waste DB space and go stale. Constraint accepted:
**only cache when we know an export is recurring.**

## Options for defining "recurring" (discussed)

1. **Same output path seen N times** - run count per path in a state table; 2nd+ run
   triggers ID caching. Simple, but accidental repeats count.
2. **Explicit flag** - `--incremental` on `export-mbox`; caller opts in. Predictable,
   requires cron to set it.
3. **Time-based** - same path re-exported within a window (e.g. 7 days) is recurring.
   Fits cron, arbitrary threshold.
4. **Sidecar presence** - `<output>.msgids` next to the mbox, validated against the
   mbox's size/mtime. Self-describing, no DB state, delete to opt out.

## Decision: DB-backed export definitions (archive facility)

Ad hoc `export-mbox` stays untouched. Recurring exports become named definitions in
SQLite with full CRUD + a `run` command - a hierarchical archive by naming convention.

### Schema (proposed)
```sql
CREATE TABLE export_defs (
    name TEXT PRIMARY KEY,          -- e.g. "archive-2023", "archive/2023/q1"
    output_path TEXT NOT NULL,      -- .mbox target
    folder TEXT,                    -- selector: folder name...
    sql TEXT,                       -- ...or read-only SQL returning 'uid'
    batch_size INTEGER DEFAULT 25,
    delete_after INTEGER DEFAULT 0,
    run_count INTEGER DEFAULT 0,    -- recurrence detection (option 1)
    last_run_at TEXT,
    msgid_cache TEXT                -- cached Message-ID set once run_count >= 2
);
```

### CLI (proposed)
```
export-def add <name> -o <path.mbox> (--folder F | --sql "SELECT uid ...") [--batch-size N] [--delete-after]
export-def list
export-def show <name>
export-def edit <name> [--folder F | --sql ...] [--batch-size N] [--delete-after]
export-def delete <name>
export-def run <name>             -- executes, bumps run_count; builds/reuses msgid cache from 2nd run
```

## Open items

- Implement `export_defs` schema + the six commands; wire `run` into `export_to_mbox`
  with cache validation (mbox size/mtime vs. recorded values).
- Fix `DB_PATH` bug in `query_emails_where`.
- FTS5 for `search_emails`; batch `get_emails` to kill N+1 loops.
