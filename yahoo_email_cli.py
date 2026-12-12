#!/usr/bin/env python3
import argparse
import json
import logging
import os
import database
import client
import workflows
import sys
import time
import imaplib
import ssl

def print_email_list(emails):
    if not emails:
        print("No emails found.")
        return
    
    # Print header
    print(f"{'UID':<10} | {'Seen':<4} | {'Sender':<30} | {'Subject':<50} | {'Date':<20} | {'Size':<10}")
    print("-" * 135)
    for e in emails:
        seen_str = "yes" if e['seen'] else "no"
        sender = (e['sender'] or "")[:30]
        subject = (e['subject'] or "")[:50]
        date = (e['date'] or "")[:20]
        size = f"{e['size']} B" if e['size'] is not None else "N/A"
        print(f"{e['uid']:<10} | {seen_str:<4} | {sender:<30} | {subject:<50} | {date:<20} | {size:<10}")

def sync_cmd(folder=None, all_folders=False, days=None):
    database.init_db()
    target_folder = folder or "INBOX"
    if target_folder.upper() == 'INBOX':
        target_folder = 'INBOX'
        
    max_retries = 30
    retry_delay = 5
    
    for attempt in range(1, max_retries + 1):
        try:
            print(f"Connecting to Yahoo Mail (attempt {attempt}/{max_retries})...")
            with client.IMAPConnectionManager() as mail:
                if all_folders:
                    folders = client.list_folders(mail)
                    print(f"Syncing all folders: {folders}")
                    for f in folders:
                        print(f"Syncing '{f}' (days={days})...")
                        if not client.sync_folder(mail, f, days=days):
                            print(f"Warning: Sync failed for folder '{f}'.")
                else:
                    print(f"Syncing folder '{target_folder}' (days={days})...")
                    if not client.sync_folder(mail, target_folder, days=days):
                        print(f"Sync failed for folder '{target_folder}'.")
                        return
            
            print("Sync completed successfully.")
            return
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, ConnectionError, OSError, ssl.SSLError) as e:
            print(f"Sync connection dropped: {e}")
            if attempt < max_retries:
                print(f"Waiting {retry_delay} seconds before reconnecting and resuming...")
                time.sleep(retry_delay)
            else:
                print("Max retries reached. Sync failed.")
        except Exception as e:
            print(f"Unexpected sync error: {e}")
            return

def view_email_cmd(uid, force_remote=False):
    database.init_db()
    email_data = database.get_email(uid)
    
    if not email_data:
        print(f"Email with UID {uid} not found locally. Please run sync first.")
        return
        
    body_text = email_data.get('body_text')
    body_html = email_data.get('body_html')
    
    if not body_text or force_remote:
        folder_name = email_data['folder']
        print(f"Fetching full email content for UID {uid} from server folder '{folder_name}'...")
        try:
            with client.IMAPConnectionManager() as mail:
                res = client.fetch_full_email(mail, folder_name, uid)
                if res:
                    body_text, body_html = res
                else:
                    print("Failed to retrieve email content from server.")
                    return
        except Exception as e:
            print(f"Error connecting to server: {e}")
            return
            
    print("\n" + "=" * 80)
    print(f"UID:         {email_data['uid']}")
    print(f"Sender:      {email_data['sender']}")
    print(f"Subject:     {email_data['subject']}")
    print(f"Date:        {email_data['date']}")
    print(f"Size:        {email_data['size']} bytes")
    print(f"Folder:      {email_data['folder']}")
    print("=" * 80 + "\n")
    
    if body_text:
        print(body_text)
    elif body_html:
        print("[No plain text content. Showing HTML body]")
        print(body_html)
    else:
        print("[Email body is empty]")

def search_cmd(query, folder=None, limit=50, offset=0, remote=False):
    database.init_db()
    target_folder = folder or "INBOX"
    if target_folder.upper() == 'INBOX':
        target_folder = 'INBOX'
        
    if remote:
        print(f"Executing remote search for '{query}' in folder '{target_folder}'...")
        try:
            with client.IMAPConnectionManager() as mail:
                status, _ = mail.select(target_folder)
                if status != 'OK':
                    print(f"Failed to select folder {target_folder}")
                    return
                    
                status, search_data = mail.uid('search', None, 'TEXT', f'"{query}"')
                if status == 'OK' and search_data[0]:
                    uids = [int(u) for u in search_data[0].split()]
                    print(f"Found {len(uids)} matching emails on server.")
                    if uids:
                        emails = []
                        local_uids = database.get_local_uids(target_folder)
                        uids_to_fetch_meta = []
                        
                        for uid in uids:
                            if uid in local_uids:
                                emails.append(database.get_email(uid))
                            else:
                                uids_to_fetch_meta.append(uid)
                                
                        if uids_to_fetch_meta:
                            print(f"Fetching metadata for {len(uids_to_fetch_meta)} new search results...")
                            client.fetch_and_save_metadata(mail, target_folder, uids_to_fetch_meta)
                            for uid in uids_to_fetch_meta:
                                email_data = database.get_email(uid)
                                if email_data:
                                    emails.append(email_data)
                                    
                        emails.sort(key=lambda x: x['uid'], reverse=True)
                        print_email_list(emails[:limit])
                else:
                    print("No matching emails found on server.")
        except Exception as e:
            print(f"Remote search error: {e}")
    else:
        print(f"Executing local search for '{query}'...")
        emails = database.search_emails(query, folder_name=target_folder, limit=limit, offset=offset)
        print_email_list(emails)

def mark_cmd(uid, status_val):
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        print(f"Email with UID {uid} not found locally.")
        return
    folder_name = email_data['folder']
    seen_val = True if status_val == 'read' else False
    print(f"Marking email UID {uid} as {status_val} on Yahoo...")
    try:
        with client.IMAPConnectionManager() as mail:
            if client.mark_email_seen(mail, folder_name, uid, seen_val):
                print("Successfully updated status.")
            else:
                print("Failed to mark email on server.")
    except Exception as e:
        print(f"Error: {e}")

def move_cmd(uid, destination_folder):
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        print(f"Email with UID {uid} not found locally.")
        return
    source_folder = email_data['folder']
    if destination_folder.upper() == 'INBOX':
        destination_folder = 'INBOX'
        
    print(f"Moving email UID {uid} from '{source_folder}' to '{destination_folder}'...")
    try:
        with client.IMAPConnectionManager() as mail:
            if client.move_email(mail, source_folder, uid, destination_folder):
                print("Successfully moved email.")
            else:
                print("Failed to move email on server.")
    except Exception as e:
        print(f"Error: {e}")

def delete_cmd(uid):
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        print(f"Email with UID {uid} not found locally.")
        return
    folder_name = email_data['folder']
    print(f"Deleting email UID {uid} from '{folder_name}'...")
    try:
        with client.IMAPConnectionManager() as mail:
            if client.delete_email(mail, folder_name, uid):
                print("Successfully deleted email.")
            else:
                print("Failed to delete email on server.")
    except Exception as e:
        print(f"Error: {e}")

def folders_cmd():
    try:
        with client.IMAPConnectionManager() as mail:
            folders = client.list_folders(mail)
            print("Folders on Yahoo Mail server:")
            for f in folders:
                print(f" - {f}")
    except Exception as e:
        print(f"Error: {e}")

def export_mbox_cmd(output_path, folder=None, where_clause=None, sql=None, batch_size=25, delete_after=False, dry_run=False):
    database.init_db()
    try:
        res = database.resolve_archive_targets(folder=folder, where_clause=where_clause, sql_query=sql)
    except (ValueError, LookupError) as e:
        print(f"Error: {e}")
        sys.exit(1)

    total = res["matched_total"]
    uids_by_folder = res["uids_by_folder"]
    target_folder = res["folder"]

    if dry_run:
        print(f"[Dry Run] Matched {total:,} email(s) across {len(uids_by_folder)} folder(s) -> '{output_path}'")
        for fname, fuids in uids_by_folder.items():
            print(f"  - {fname}: {len(fuids):,} email(s)")
        if res["oldest"] and res["newest"]:
            print(f"  Oldest: {res['oldest']['date']} | {res['oldest']['sender']} | {res['oldest']['subject']}")
            print(f"  Newest: {res['newest']['date']} | {res['newest']['sender']} | {res['newest']['subject']}")
        return

    if total == 0 and res["is_criteria_based"] and not target_folder:
        print("No matching emails found for criteria (0 exported).")
        return

    print(f"Exporting {total:,} email(s) to '{output_path}' (delete_after={delete_after})...")
    max_retries = 30
    for attempt in range(1, max_retries + 1):
        try:
            with client.IMAPConnectionManager() as mail:
                exported, skipped, updated_ids = client.export_to_mbox(
                    mail,
                    uids_by_folder,
                    output_path,
                    batch_size=batch_size,
                    delete_after=delete_after,
                    verify_folder=target_folder,
                    return_ids=True,
                )
            print(f"Export complete: {exported:,} exported, {skipped:,} skipped (already in mbox), {len(updated_ids):,} total in mbox.")
            return
        except LookupError as e:
            print(f"Error: {e}")
            sys.exit(1)
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, ConnectionError, OSError, ssl.SSLError) as e:
            print(f"Connection dropped (attempt {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(5)
            else:
                print("Max retries reached. Export failed.")
                sys.exit(1)


def _format_selector_summary(d):
    parts = []
    if d.get("folder"):
        parts.append(f"folder={d['folder']}")
    if d.get("where_clause"):
        parts.append(f"where=({d['where_clause']})")
    if d.get("sql_query"):
        parts.append(f"sql=({d['sql_query']})")
    return " ".join(parts) if parts else "<none>"


def _scan_mbox_ids_local(output_path):
    return client.scan_mbox_message_ids(output_path)


def run_archive_def_once(name, dry_run=False):
    """Execute one named archive definition. Raises LookupError/ValueError/RuntimeError on failure."""
    def_row = database.get_export_def(name, include_cache=True)
    if not def_row:
        raise LookupError(f"Archive definition '{name}' not found.")

    output_path = def_row["output_path"]
    known_ids, cache_hit = database.load_validated_msgid_cache(def_row)
    res = database.resolve_archive_targets(
        folder=def_row["folder"],
        where_clause=def_row["where_clause"],
        sql_query=def_row["sql_query"],
        known_msg_ids=known_ids if cache_hit else None,
    )

    matched_total = res["matched_total"]
    to_fetch = res["to_fetch_total"]
    pre_skipped = res["pre_skipped"]
    verify_folder = res["folder"]

    if dry_run:
        cache_state = "valid" if cache_hit else "rebuild needed"
        print(
            f"[Dry Run] Archive '{name}' -> '{output_path}': "
            f"{matched_total:,} matched, {pre_skipped:,} pre-skipped via cache ({cache_state}), "
            f"{to_fetch:,} to fetch."
        )
        if res["oldest"] and res["newest"]:
            print(f"  Oldest: {res['oldest']['date']} | {res['oldest']['sender']} | {res['oldest']['subject']}")
            print(f"  Newest: {res['newest']['date']} | {res['newest']['sender']} | {res['newest']['subject']}")
        return 0, pre_skipped

    # Fast path for criteria-only archives with 0 unexported matches and no server folder check required
    if to_fetch == 0 and not verify_folder:
        final_ids = known_ids if cache_hit else _scan_mbox_ids_local(output_path)
        database.record_export_def_run(name, 0, output_path, msgid_set=final_ids)
        print(
            f"Archive '{name}' up to date: 0 exported, {pre_skipped:,} already archived "
            f"(cache={'hit' if cache_hit else 'initialized'})."
        )
        return 0, pre_skipped

    print(
        f"Running archive '{name}' -> '{output_path}' "
        f"({to_fetch:,} candidate(s) to fetch, {pre_skipped:,} pre-skipped, cache={'hit' if cache_hit else 'miss'})..."
    )
    max_retries = 30
    for attempt in range(1, max_retries + 1):
        try:
            with client.IMAPConnectionManager() as mail:
                exported, imap_skipped, updated_ids = client.export_to_mbox(
                    mail,
                    res["uids_by_folder"],
                    output_path,
                    batch_size=def_row["batch_size"],
                    delete_after=bool(def_row["delete_after"]),
                    known_msg_ids=known_ids if cache_hit else None,
                    archive_label=name,
                    verify_folder=verify_folder,
                    return_ids=True,
                )
            total_skipped = pre_skipped + imap_skipped
            database.record_export_def_run(name, exported, output_path, msgid_set=updated_ids)
            print(
                f"Archive '{name}' complete: {exported:,} exported, "
                f"{total_skipped:,} skipped ({pre_skipped:,} DB cache + {imap_skipped:,} mbox), "
                f"{len(updated_ids):,} total in mbox."
            )
            return exported, total_skipped
        except LookupError:
            raise
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, ConnectionError, OSError, ssl.SSLError) as e:
            print(f"Connection dropped on '{name}' (attempt {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(5)
            else:
                raise RuntimeError(f"Max retries reached while running archive '{name}': {e}") from e


def archive_cmd(args):
    database.init_db()
    sub = args.archive_action
    if sub == "add":
        try:
            created = database.create_export_def(
                name=args.name,
                output_path=args.output,
                folder=args.folder,
                where_clause=args.where,
                sql_query=args.sql,
                batch_size=args.batch_size,
                delete_after=args.delete_after,
                enabled=not args.disabled,
            )
            print(f"Created archive definition '{created['name']}' -> {created['output_path']}")
        except Exception as e:
            print(f"Error: {e}")
            sys.exit(1)
    elif sub == "list":
        defs = database.list_export_defs()
        if not defs:
            print("No archive definitions configured.")
            return
        print(
            f"{'Name':<24} | {'Enabled':<7} | {'Runs':<5} | {'Last Run':<19} | "
            f"{'DelAfter':<8} | {'Cache':<5} | {'Selector'} -> {'Output'}"
        )
        print("-" * 135)
        for d in defs:
            en = "yes" if d["enabled"] else "no"
            da = "yes" if d["delete_after"] else "no"
            ca = "yes" if d["has_cache"] else "no"
            lr = d["last_run_at"] or "never"
            sel = _format_selector_summary(d)
            print(
                f"{d['name']:<24} | {en:<7} | {d['run_count']:<5} | {lr:<19} | "
                f"{da:<8} | {ca:<5} | {sel} -> {d['output_path']}"
            )
    elif sub == "show":
        d = database.get_export_def(args.name, include_cache=True)
        if not d:
            print(f"Error: Archive definition '{args.name}' not found.")
            sys.exit(1)
        known_ids, cache_hit = database.load_validated_msgid_cache(d)
        disk_exists = os.path.exists(d["output_path"])
        disk_size = os.path.getsize(d["output_path"]) if disk_exists else 0
        cached_count = len(d["msgid_cache"].splitlines()) if d.get("msgid_cache") else 0
        print(f"Name:             {d['name']}")
        print(f"Output path:      {d['output_path']} ({'exists' if disk_exists else 'not created yet'}, {disk_size:,} bytes)")
        print(f"Enabled:          {'yes' if d['enabled'] else 'no'}")
        print(f"Folder:           {d['folder'] or '<any>'}")
        print(f"Where clause:     {d['where_clause'] or '<none>'}")
        print(f"SQL query:        {d['sql_query'] or '<none>'}")
        print(f"Batch size:       {d['batch_size']}")
        print(f"Delete after:     {'yes' if d['delete_after'] else 'no'}")
        print(f"Run count:        {d['run_count']}")
        print(f"Last run at:      {d['last_run_at'] or 'never'} (last exported: {d['last_exported_count']})")
        print(f"MsgID cache:      {cached_count:,} ID(s) ({'valid' if cache_hit and d.get('msgid_cache') is not None else 'unpopulated/stale'})")
    elif sub == "edit":
        fields = {}
        if args.output is not None:
            fields["output_path"] = args.output
        if args.clear_folder:
            fields["folder"] = None
        elif args.folder is not None:
            fields["folder"] = args.folder
        if args.clear_where:
            fields["where_clause"] = None
        elif args.where is not None:
            fields["where_clause"] = args.where
        if args.clear_sql:
            fields["sql_query"] = None
        elif args.sql is not None:
            fields["sql_query"] = args.sql
        if args.batch_size is not None:
            fields["batch_size"] = args.batch_size
        if args.delete_after is not None:
            fields["delete_after"] = args.delete_after
        if args.enabled is not None:
            fields["enabled"] = args.enabled
        if not fields:
            print("Error: Provide at least one field to update.")
            sys.exit(1)
        try:
            updated = database.update_export_def(args.name, **fields)
            print(f"Updated archive definition '{updated['name']}'.")
        except (LookupError, ValueError) as e:
            print(f"Error: {e}")
            sys.exit(1)
    elif sub == "delete":
        if database.delete_export_def(args.name):
            print(f"Deleted archive definition '{args.name}' (any existing .mbox file on disk was left untouched).")
        else:
            print(f"Error: Archive definition '{args.name}' not found.")
            sys.exit(1)
    elif sub == "run":
        if not args.name and not args.all:
            print("Error: Specify an archive definition <name> or pass --all.")
            sys.exit(1)
        if args.name and args.all:
            print("Error: Specify either <name> or --all, not both.")
            sys.exit(1)

        targets = [args.name] if args.name else [d["name"] for d in database.list_export_defs(only_enabled=True)]
        if not targets:
            print("No enabled archive definitions to run.")
            return

        failures = 0
        for t_name in targets:
            try:
                run_archive_def_once(t_name, dry_run=args.dry_run)
            except Exception as e:
                failures += 1
                print(f"Error running archive '{t_name}': {e}")
        if failures:
            sys.exit(1)
    else:
        print("Error: Specify an archive action (add, list, show, edit, delete, run).")
        sys.exit(1)

def import_mbox_cmd(input_path, target_folder):
    if not os.path.exists(input_path):
        print(f"Error: File not found: {input_path}")
        return
    if target_folder.upper() == "INBOX":
        target_folder = "INBOX"
    print(f"Importing '{input_path}' into Yahoo folder '{target_folder}'...")
    try:
        with client.IMAPConnectionManager() as mail:
            count = client.import_from_mbox(mail, input_path, target_folder)
        print(f"Import complete: {count:,} messages uploaded to '{target_folder}'.")
    except Exception as e:
        print(f"Import error: {e}")

def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Yahoo Mail CLI Client")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
    try:
        from importlib.metadata import version as _pkg_version
        _ver = _pkg_version("yahoo-email")
    except Exception:
        _ver = "0.6.1"
    _banner = (
        "****************************************\n"
        f"*  Yahoo Mail CLI Client v{_ver:<13}*\n"
        "*  Copyright Jon Allen 2026            *\n"
        "*  MIT License                         *\n"
        "****************************************"
    )
    class _VersionAction(argparse.Action):
        def __init__(self, option_strings, dest=argparse.SUPPRESS, default=argparse.SUPPRESS, version=None, **kwargs):
            super().__init__(option_strings=option_strings, dest=dest, default=default, nargs=0, **kwargs)
            self.version = version

        def __call__(self, parser, namespace, values, option_string=None):
            print(self.version)
            parser.exit()

    parser.add_argument("--version", "-V", action=_VersionAction, version=_banner, help="Show program's version number and exit")

    subparsers.add_parser("init", help="Initialize the local SQLite database")
    
    sync_parser = subparsers.add_parser("sync", help="Synchronize local database with Yahoo mail server")
    sync_parser.add_argument("--folder", "-f", default="INBOX", help="Folder to sync (default: INBOX)")
    sync_parser.add_argument("--all", "-a", action="store_true", help="Sync all folders on the server")
    sync_parser.add_argument("--days", "-d", type=int, help="Limit sync to emails received in the last N days (for fast incremental updates)")
    
    list_parser = subparsers.add_parser("list", help="List cached emails in the database")
    list_parser.add_argument("--folder", "-f", default="INBOX", help="Folder to list (default: INBOX)")
    list_parser.add_argument("--limit", "-l", type=int, default=50, help="Number of emails to show (default: 50)")
    list_parser.add_argument("--offset", "-o", type=int, default=0, help="Offset for pagination (default: 0)")
    
    search_parser = subparsers.add_parser("search", help="Search emails")
    search_parser.add_argument("query", help="Text to search for")
    search_parser.add_argument("--folder", "-f", help="Restrict search to specific folder")
    search_parser.add_argument("--remote", "-r", action="store_true", help="Perform search on-demand on the IMAP server")
    search_parser.add_argument("--limit", "-l", type=int, default=50, help="Number of emails to show (default: 50)")
    search_parser.add_argument("--offset", "-o", type=int, default=0, help="Offset for pagination (default: 0)")
    
    view_parser = subparsers.add_parser("view", help="View full details and body of an email")
    view_parser.add_argument("uid", type=int, help="UID of the email")
    view_parser.add_argument("--force", action="store_true", help="Force refetching from the server")
    
    mark_parser = subparsers.add_parser("mark", help="Mark email as read or unread")
    mark_parser.add_argument("uid", type=int, help="UID of the email")
    mark_parser.add_argument("status", choices=["read", "unread"], help="Status to set")
    
    move_parser = subparsers.add_parser("move", help="Move email to another folder")
    move_parser.add_argument("uid", type=int, help="UID of the email")
    move_parser.add_argument("destination", help="Name of the target folder")

    bulk_move_parser = subparsers.add_parser("bulk-move", help="Bulk move emails matching a SQL WHERE clause")
    bulk_move_parser.add_argument("--folder", "-f", default="INBOX", help="Source folder (default: INBOX)")
    bulk_move_parser.add_argument("--to", dest="destination", required=True, help="Destination folder")
    bulk_move_parser.add_argument("--where", required=True, help="SQL WHERE clause (e.g. \"date < '2023-01-01'\")")
    bulk_move_parser.add_argument("--dry-run", action="store_true", help="Preview matching count and sample without moving")
    bulk_move_parser.add_argument("--batch", action="store_true", help="Process all matches in chunks of 9,000 instead of capping at 9,000")
    bulk_move_parser.add_argument("--batch-delay", type=int, default=5, help="Seconds to pause between 9,000-email batches (default: 5)")
    bulk_move_parser.add_argument("--yes", "-y", action="store_true", help="Skip confirmation prompt")
    
    delete_parser = subparsers.add_parser("delete", help="Delete email")
    delete_parser.add_argument("uid", type=int, help="UID of the email")
    
    subparsers.add_parser("folders", help="List all folders on the Yahoo Mail server")

    export_parser = subparsers.add_parser("export-mbox", help="Export emails (ad hoc) to a standard mbox file")
    export_parser.add_argument("--output", "-o", required=True, help="Output .mbox file path")
    export_parser.add_argument("--folder", "-f", help="Folder to export")
    export_parser.add_argument("--where", help="SQL WHERE clause against emails table (e.g. \"date < '2023-01-01'\")")
    export_parser.add_argument("--sql", help="Read-only SQL query returning (folder, uid) columns to export")
    export_parser.add_argument("--batch-size", type=int, default=25, help="IMAP fetch batch size (default: 25)")
    export_parser.add_argument("--delete-after", action="store_true", help="Move exported emails to Trash after saving")
    export_parser.add_argument("--dry-run", action="store_true", help="Preview matching count and date range without exporting")

    archive_parser = subparsers.add_parser(
        "archive",
        aliases=["export-def"],
        help="Manage and run named recurring archive definitions",
    )
    archive_sub = archive_parser.add_subparsers(dest="archive_action", help="Archive subcommands")

    arch_add = archive_sub.add_parser("add", help="Create a named recurring archive definition")
    arch_add.add_argument("name", help="Unique archive definition name (e.g. '2020-inbox' or 'receipts/amazon')")
    arch_add.add_argument("--output", "-o", required=True, help="Target .mbox file path")
    arch_add.add_argument("--folder", "-f", help="Source folder filter")
    arch_add.add_argument("--where", help="SQL WHERE filter (e.g. \"sender LIKE '%%@amazon.com%%'\")")
    arch_add.add_argument("--sql", help="Read-only SQL query returning (folder, uid)")
    arch_add.add_argument("--batch-size", type=int, default=25, help="IMAP fetch batch size (default: 25)")
    arch_add.add_argument("--delete-after", action="store_true", help="Move archived emails to Trash on Yahoo and preserve catalog under @archive/<name>")
    arch_add.add_argument("--disabled", action="store_true", help="Create in disabled state (skipped by 'archive run --all')")

    archive_sub.add_parser("list", help="List all saved archive definitions")

    arch_show = archive_sub.add_parser("show", help="Show details of a saved archive definition")
    arch_show.add_argument("name", help="Archive definition name")

    arch_edit = archive_sub.add_parser("edit", help="Modify an existing archive definition")
    arch_edit.add_argument("name", help="Archive definition name")
    arch_edit.add_argument("--output", "-o", help="New target .mbox file path")
    arch_edit.add_argument("--folder", "-f", help="New source folder filter")
    arch_edit.add_argument("--clear-folder", action="store_true", help="Clear folder filter")
    arch_edit.add_argument("--where", help="New SQL WHERE filter")
    arch_edit.add_argument("--clear-where", action="store_true", help="Clear WHERE filter")
    arch_edit.add_argument("--sql", help="New read-only SQL query")
    arch_edit.add_argument("--clear-sql", action="store_true", help="Clear SQL query")
    arch_edit.add_argument("--batch-size", type=int, help="New IMAP fetch batch size")
    del_grp = arch_edit.add_mutually_exclusive_group()
    del_grp.add_argument("--delete-after", dest="delete_after", action="store_true", default=None, help="Enable delete-after")
    del_grp.add_argument("--no-delete-after", dest="delete_after", action="store_false", help="Disable delete-after")
    en_grp = arch_edit.add_mutually_exclusive_group()
    en_grp.add_argument("--enable", dest="enabled", action="store_true", default=None, help="Enable definition")
    en_grp.add_argument("--disable", dest="enabled", action="store_false", help="Disable definition")

    arch_del = archive_sub.add_parser("delete", help="Explicitly delete a saved archive definition")
    arch_del.add_argument("name", help="Archive definition name")

    arch_run = archive_sub.add_parser("run", help="Execute a named archive definition (or --all enabled)")
    arch_run.add_argument("name", nargs="?", help="Archive definition name")
    arch_run.add_argument("--all", "-a", action="store_true", help="Run all enabled archive definitions")
    arch_run.add_argument("--dry-run", action="store_true", help="Preview matches and cache status without exporting")

    import_parser = subparsers.add_parser("import-mbox", help="Import an mbox file back into a Yahoo Mail folder")
    import_parser.add_argument("--input", "-i", required=True, help="Input .mbox file path")
    import_parser.add_argument("--folder", "-f", required=True, help="Target Yahoo folder name")

    create_folder_parser = subparsers.add_parser("create-folder", help="Create a new folder on the Yahoo Mail server")
    create_folder_parser.add_argument("name", help="Name of the folder to create")

    wf_parser = subparsers.add_parser("workflow", help="Define, list, delete, or run JSON-based workflows")
    wf_sub = wf_parser.add_subparsers(dest="wf_action", help="Workflow actions")

    wf_def = wf_sub.add_parser("define", help="Save or update a named workflow from JSON steps")
    wf_def.add_argument("name", help="Workflow name")
    wf_def.add_argument("--steps", help="JSON array of step objects")
    wf_def.add_argument("--file", dest="steps_file", help="Path to JSON file containing steps array")
    wf_def.add_argument("--description", default="", help="Optional workflow description")

    wf_sub.add_parser("list", help="List saved workflows")

    wf_show = wf_sub.add_parser("show", help="Show raw JSON steps for a saved workflow")
    wf_show.add_argument("name", help="Workflow name")

    wf_del = wf_sub.add_parser("delete", help="Delete a saved workflow")
    wf_del.add_argument("name", help="Workflow name")

    wf_run = wf_sub.add_parser("run", help="Run a saved workflow by name or ad-hoc JSON steps (dry-run by default)")
    wf_run.add_argument("name", nargs="?", help="Saved workflow name")
    wf_run.add_argument("--steps", help="Ad-hoc JSON array of step objects")
    wf_run.add_argument("--file", dest="steps_file", help="Path to JSON file containing steps array")
    wf_run.add_argument("--execute", action="store_true", help="Actually execute (default is dry-run preview)")
    
    args = parser.parse_args()
    
    # Normalize folder name inputs
    if hasattr(args, 'folder') and args.folder and args.folder.upper() == 'INBOX':
        args.folder = 'INBOX'
    if hasattr(args, 'destination') and args.destination and args.destination.upper() == 'INBOX':
        args.destination = 'INBOX'
        
    logging.basicConfig(
        level=logging.WARNING,
        format='%(asctime)s - %(levelname)s - %(message)s'
    )
    
    if args.command == "init":
        database.init_db()
        print("Database initialized successfully.")
    elif args.command == "sync":
        sync_cmd(folder=args.folder, all_folders=args.all, days=args.days)
    elif args.command == "list":
        database.init_db()
        emails = database.list_emails(folder_name=args.folder, limit=args.limit, offset=args.offset)
        print(f"Cached emails in folder '{args.folder}':")
        print_email_list(emails)
    elif args.command == "search":
        search_cmd(args.query, folder=args.folder, limit=args.limit, offset=args.offset, remote=args.remote)
    elif args.command == "view":
        view_email_cmd(args.uid, force_remote=args.force)
    elif args.command == "mark":
        mark_cmd(args.uid, args.status)
    elif args.command == "move":
        move_cmd(args.uid, args.destination)
    elif args.command == "bulk-move":
        database.init_db()
        try:
            matches = database.query_emails_where(args.folder, args.where)
        except Exception as e:
            print(f"Query error: {e}")
            sys.exit(1)
        print(f"Matched {len(matches):,} email(s) in '{args.folder}' -> '{args.destination}'.")
        if not matches:
            sys.exit(0)
        cap = 9000
        if len(matches) > cap and not args.batch:
            print(f"Capping to {cap:,} email(s) for this run (use --batch to process all {len(matches):,} in {cap:,}-email chunks).")
            matches = matches[:cap]
        print(f"  Oldest: {matches[0]['date']} | {matches[0]['sender']} | {matches[0]['subject']}")
        print(f"  Newest: {matches[-1]['date']} | {matches[-1]['sender']} | {matches[-1]['subject']}")
        if args.dry_run:
            sys.exit(0)
        if not args.yes:
            confirm = input(f"Move {len(matches):,} email(s) to '{args.destination}'? [y/N] ").strip().lower()
            if confirm != "y":
                print("Aborted.")
                sys.exit(0)
        total_moved = 0
        total_chunks = (len(matches) + cap - 1) // cap
        with client.IMAPConnectionManager() as mail:
            for idx in range(0, len(matches), cap):
                chunk = matches[idx:idx + cap]
                chunk_num = idx // cap + 1
                if total_chunks > 1:
                    print(f"Batch {chunk_num}/{total_chunks}: moving {len(chunk):,} email(s)...")
                total_moved += client.bulk_move_emails(mail, args.folder, [m["uid"] for m in chunk], args.destination)
                if chunk_num < total_chunks and args.batch_delay > 0:
                    print(f"Pausing {args.batch_delay}s before next batch...")
                    time.sleep(args.batch_delay)
        print(f"Done. Moved {total_moved:,} email(s) to '{args.destination}'.")
    elif args.command == "delete":
        delete_cmd(args.uid)
    elif args.command == "folders":
        folders_cmd()
    elif args.command == "create-folder":
        with client.IMAPConnectionManager() as mail:
            ok, msg = client.create_folder(mail, args.name)
            print(msg)
            if not ok:
                sys.exit(1)
    elif args.command == "export-mbox":
        export_mbox_cmd(
            args.output,
            folder=args.folder,
            where_clause=args.where,
            sql=args.sql,
            batch_size=args.batch_size,
            delete_after=args.delete_after,
            dry_run=args.dry_run,
        )
    elif args.command in ("archive", "export-def"):
        archive_cmd(args)
    elif args.command == "import-mbox":
        import_mbox_cmd(args.input, args.folder)
    elif args.command == "workflow":
        database.init_db()
        action = args.wf_action
        if action == "define":
            raw = args.steps
            if args.steps_file:
                with open(args.steps_file, "r", encoding="utf-8") as f:
                    raw = f.read()
            if not raw:
                print("Error: provide --steps '<json>' or --file <path>.")
                sys.exit(1)
            steps = json.loads(raw)
            errs = workflows.validate_steps(steps)
            if errs:
                print("Invalid workflow:\n" + "\n".join(f"  - {e}" for e in errs))
                sys.exit(1)
            database.upsert_workflow(args.name, json.dumps(steps), description=args.description)
            print(f"Saved workflow '{args.name}' with {len(steps)} step(s).")
        elif action == "list":
            wfs = database.list_workflows()
            if not wfs:
                print("No workflows defined.")
            else:
                print("name | steps | runs | last_status | last_run_at | description")
                for w in wfs:
                    step_types = " -> ".join(s.get("type", "?") for s in json.loads(w["steps_json"]))
                    print(f"{w['name']} | {step_types} | {w['run_count']} | {w['last_status'] or 'never'} | {w['last_run_at'] or 'never'} | {w['description'] or ''}")
        elif action == "show":
            w = database.get_workflow(args.name)
            if not w:
                print(f"Workflow '{args.name}' not found.")
                sys.exit(1)
            try:
                print(json.dumps(json.loads(w["steps_json"]), indent=2))
            except Exception:
                print(w["steps_json"])
        elif action == "delete":
            if database.delete_workflow(args.name):
                print(f"Deleted workflow '{args.name}'.")
            else:
                print(f"Workflow '{args.name}' not found.")
        elif action == "run":
            resolved_steps = None
            if args.name:
                w = database.get_workflow(args.name)
                if not w:
                    print(f"Workflow '{args.name}' not found.")
                    sys.exit(1)
                resolved_steps = json.loads(w["steps_json"])
            elif args.steps or args.steps_file:
                raw = open(args.steps_file, "r", encoding="utf-8").read() if args.steps_file else args.steps
                resolved_steps = json.loads(raw)
            else:
                print("Error: provide a workflow name, --steps '<json>', or --file <path>.")
                sys.exit(1)
            runner = workflows.WorkflowRunner(resolved_steps, workflow_name=args.name)
            if not args.execute:
                print(runner.preview())
            else:
                print(runner.execute())
        else:
            wf_parser.print_help()
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
