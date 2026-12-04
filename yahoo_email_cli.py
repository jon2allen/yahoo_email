#!/usr/bin/env python3
import argparse
import logging
import os
import database
import client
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
                        client.sync_folder(mail, f, days=days)
                else:
                    print(f"Syncing folder '{target_folder}' (days={days})...")
                    client.sync_folder(mail, target_folder, days=days)
            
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

def export_mbox_cmd(output_path, folder=None, sql=None, batch_size=25, delete_after=False):
    database.init_db()
    if not folder and not sql:
        print("Error: Provide either --folder or --sql.")
        return

    uids_by_folder = {}
    with database.get_connection() as conn:
        if sql:
            cols, rows, _, _ = database.run_readonly_sql(sql, limit=1_000_000)
            if "uid" not in cols:
                print("Error: SQL query must select the 'uid' column.")
                return
            uid_idx = cols.index("uid")
            uids = [int(r[uid_idx]) for r in rows]
            for i in range(0, len(uids), 999):
                chunk = uids[i:i+999]
                placeholders = ",".join("?" for _ in chunk)
                for row in conn.execute(f"SELECT uid, folder FROM emails WHERE uid IN ({placeholders})", chunk):
                    uids_by_folder.setdefault(row["folder"], []).append(row["uid"])
        else:
            target = "INBOX" if folder.upper() == "INBOX" else folder
            rows = conn.execute("SELECT uid FROM emails WHERE folder = ? ORDER BY uid ASC", (target,)).fetchall()
            if rows:
                uids_by_folder[target] = [r["uid"] for r in rows]

    total = sum(len(v) for v in uids_by_folder.values())
    if total == 0:
        print("No matching emails found in local cache.")
        return

    print(f"Exporting {total:,} emails to '{output_path}' (delete_after={delete_after})...")
    max_retries = 30
    for attempt in range(1, max_retries + 1):
        try:
            with client.IMAPConnectionManager() as mail:
                exported, skipped = client.export_to_mbox(
                    mail, uids_by_folder, output_path, batch_size=batch_size, delete_after=delete_after
                )
            print(f"Export complete: {exported:,} exported, {skipped:,} skipped (already in mbox).")
            return
        except (imaplib.IMAP4.abort, imaplib.IMAP4.error, ConnectionError, OSError, ssl.SSLError) as e:
            print(f"Connection dropped (attempt {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(5)
            else:
                print("Max retries reached. Export failed.")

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
    parser = argparse.ArgumentParser(description="Yahoo Mail CLI Client")
    subparsers = parser.add_subparsers(dest="command", help="Available commands")
    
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

    export_parser = subparsers.add_parser("export-mbox", help="Export emails to a standard mbox file")
    export_parser.add_argument("--output", "-o", required=True, help="Output .mbox file path")
    export_parser.add_argument("--folder", "-f", help="Folder to export")
    export_parser.add_argument("--sql", help="Read-only SQL query returning 'uid' column to export")
    export_parser.add_argument("--batch-size", type=int, default=25, help="IMAP fetch batch size (default: 25)")
    export_parser.add_argument("--delete-after", action="store_true", help="Move exported emails to Trash after saving")

    import_parser = subparsers.add_parser("import-mbox", help="Import an mbox file back into a Yahoo Mail folder")
    import_parser.add_argument("--input", "-i", required=True, help="Input .mbox file path")
    import_parser.add_argument("--folder", "-f", required=True, help="Target Yahoo folder name")

    create_folder_parser = subparsers.add_parser("create-folder", help="Create a new folder on the Yahoo Mail server")
    create_folder_parser.add_argument("name", help="Name of the folder to create")
    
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
        export_mbox_cmd(args.output, folder=args.folder, sql=args.sql, batch_size=args.batch_size, delete_after=args.delete_after)
    elif args.command == "import-mbox":
        import_mbox_cmd(args.input, args.folder)
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
