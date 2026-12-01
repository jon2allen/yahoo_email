#!/usr/bin/env python3
"""MCP server for Yahoo Email (supports stdio and HTTP/HTTPS streamable-http)."""

import argparse
from collections import OrderedDict
import os
import threading
import time
import uuid
from typing import Optional

from mcp.server.fastmcp import FastMCP
import uvicorn

import client
import database

mcp = FastMCP("yahoo_email")
ALLOW_PERMANENT_DELETE = False
TRASH_NAMES = {"trash", "deleted", "deleted items", "bin"}

MAX_JOBS = 100


def _create_job(job_type: str, total: int) -> str:
    job_id = uuid.uuid4().hex[:8]
    database.create_job(job_id, job_type, total, time.time(), max_jobs=MAX_JOBS)
    return job_id


@mcp.tool()
def list_jobs(limit: int = 20) -> str:
    """List recent background jobs (persisted in SQLite, up to 100 kept)."""
    database.init_db()
    jobs = database.list_jobs(limit=limit)
    if not jobs:
        return "No jobs found."
    lines = []
    for j in jobs:
        elapsed = round((j["finished_at"] or time.time()) - j["started_at"], 1)
        lines.append(
            f"{j['id']} | {j['type']} | {j['status']} | "
            f"{j['processed']}/{j['total']} ({j['succeeded']} ok, {j['skipped']} skip, {j['failed']} fail) | {elapsed}s"
        )
    return "\n".join(lines)


@mcp.tool()
def get_job_status(job_id: str) -> str:
    """Check the status and progress of a background job. Poll every ~30s for bulk delete/move (longer for large batches) or ~3m for sync_emails."""
    database.init_db()
    job = database.get_job(job_id)
    if not job:
        return f"Job '{job_id}' not found."
    elapsed = round((job["finished_at"] or time.time()) - job["started_at"], 1)
    eta_str = ""
    if job["status"] == "running" and job["processed"] > 0 and job["total"] > job["processed"]:
        rate = elapsed / job["processed"]
        eta_sec = round(rate * (job["total"] - job["processed"]), 1)
        eta_str = f" | ETA: ~{eta_sec}s"
    current_str = f" | current: {job['current_item']}" if job.get("current_item") and job["status"] == "running" else ""
    header = (
        f"Job {job['id']} ({job['type']}): {job['status']} | "
        f"{job['processed']}/{job['total']} processed | "
        f"{job['succeeded']} succeeded, {job['skipped']} skipped, {job['failed']} failed | "
        f"{elapsed}s{eta_str}{current_str}"
    )
    if job["error"]:
        header += f"\nError: {job['error']}"
    if job["status"] == "running":
        return header
    return "\n".join([header] + (job["lines"].splitlines() if job["lines"] else []))


@mcp.tool()
def list_folders() -> list[str]:
    """List all folders on the Yahoo Mail server."""
    with client.IMAPConnectionManager() as mail:
        return client.list_folders(mail)


@mcp.tool()
def sync_emails(
    folder: str = "INBOX",
    all_folders: bool = False,
    days: Optional[int] = None,
) -> str:
    """Start a background job to sync local SQLite DB with Yahoo Mail.
    Defaults to a single folder (INBOX, all_folders=False). Set days=N for fast incremental sync of the last N days.
    Poll progress with get_job_status(job_id)."""
    database.init_db()
    job_id = _create_job("sync_emails", 1)

    def _run() -> None:
        lines = []
        processed = succeeded = 0
        try:
            with client.IMAPConnectionManager() as mail:
                if all_folders:
                    folders = client.list_folders(mail)
                    database.update_job(job_id, total=len(folders))
                    for f in folders:
                        database.update_job(job_id, current_item=f)
                        client.sync_folder(mail, f, days=days)
                        processed += 1
                        succeeded += 1
                        lines.append(f"{f} | synced (days={days})")
                        database.update_job(job_id, processed=processed, succeeded=succeeded, lines="\n".join(lines))
                else:
                    target = "INBOX" if folder.upper() == "INBOX" else folder
                    database.update_job(job_id, current_item=target)
                    client.sync_folder(mail, target, days=days)
                    lines.append(f"{target} | synced (days={days})")
                    database.update_job(job_id, processed=1, succeeded=1, lines="\n".join(lines))
            database.update_job(job_id, status="completed", current_item=None, finished_at=time.time())
        except Exception as e:
            database.update_job(job_id, status="failed", error=str(e), current_item=None, finished_at=time.time())

    threading.Thread(target=_run, daemon=True).start()
    target_desc = "all folders" if all_folders else ("INBOX" if folder.upper() == "INBOX" else folder)
    return f"Started sync_emails job '{job_id}' for {target_desc} (days={days}). Poll with get_job_status(job_id='{job_id}') every ~3 minutes."


def _format_compact_emails(rows: list[dict], total: int, offset: int, folder: Optional[str] = None) -> str:
    last_synced = database.get_folder_last_synced(folder) or "unknown"
    if not rows:
        return f"Total: {total} (showing 0) | Last synced: {last_synced}"
    start = offset + 1
    end = offset + len(rows)
    lines = [f"Total: {total} (showing {start}-{end}) | Last synced: {last_synced}"]
    for r in rows:
        lines.append(f"{r['uid']} | {r.get('date', '')} | {r.get('sender', '')} | {r.get('subject', '')}")
    return "\n".join(lines)


@mcp.tool()
def list_emails(
    folder: str = "INBOX",
    limit: int = 20,
    offset: int = 0,
    unread_only: bool = False,
    since: Optional[str] = None,
    before: Optional[str] = None,
    from_domain: Optional[str] = None,
) -> str:
    """List cached emails from the local database (newest first, compact format)."""
    database.init_db()
    rows, total = database.list_emails(
        folder_name=folder,
        limit=limit,
        offset=offset,
        unread_only=unread_only,
        since=since,
        before=before,
        from_domain=from_domain,
        return_total=True,
    )
    return _format_compact_emails(rows, total, offset, folder=folder)


@mcp.tool()
def search_emails(
    query: str = "",
    folder: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    since: Optional[str] = None,
    before: Optional[str] = None,
    from_domain: Optional[str] = None,
) -> str:
    """Search cached emails in the local database (newest first, compact format)."""
    database.init_db()
    rows, total = database.search_emails(
        search_query=query,
        folder_name=folder,
        limit=limit,
        offset=offset,
        since=since,
        before=before,
        from_domain=from_domain,
        return_total=True,
    )
    return _format_compact_emails(rows, total, offset, folder=folder)


@mcp.tool()
def view_email(uid: str, force_remote: bool = False) -> dict:
    """View full details and body of an email by UID."""
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        return {"error": f"Email UID {uid} not found locally. Run sync_emails first."}

    if not email_data.get("body_text") or force_remote:
        with client.IMAPConnectionManager() as mail:
            res = client.fetch_full_email(mail, email_data["folder"], uid)
            if res:
                email_data["body_text"], email_data["body_html"] = res
    return email_data


@mcp.tool()
def mark_email(uid: str, read: bool = True) -> str:
    """Mark an email as read or unread."""
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        return f"Email UID {uid} not found locally."
    with client.IMAPConnectionManager() as mail:
        client.mark_email_seen(mail, email_data["folder"], uid, seen=read)
    return f"Marked UID {uid} as {'read' if read else 'unread'}."


@mcp.tool()
def move_email(uid: str, target_folder: str) -> str:
    """Move an email to another folder."""
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        return f"Email UID {uid} not found locally."
    with client.IMAPConnectionManager() as mail:
        client.move_email(mail, email_data["folder"], uid, target_folder)
    return f"Moved UID {uid} to '{target_folder}'."


@mcp.tool()
def delete_email(uid: str) -> str:
    """Delete an email by UID (moves to Trash; permanent delete requires --allow-permanent-delete)."""
    database.init_db()
    email_data = database.get_email(uid)
    if not email_data:
        return f"Email UID {uid} not found locally."
    if email_data["folder"].lower() in TRASH_NAMES and not ALLOW_PERMANENT_DELETE:
        return (
            f"Refused: UID {uid} is already in '{email_data['folder']}'. "
            "Permanent delete is disabled on this server (start with --allow-permanent-delete to enable)."
        )
    with client.IMAPConnectionManager() as mail:
        client.delete_email(mail, email_data["folder"], uid)
    return f"Deleted UID {uid}."


@mcp.tool()
def bulk_delete_emails(uids: list[int]) -> str:
    """Start a background job to delete multiple emails by UID. Poll progress with get_job_status(job_id)."""
    database.init_db()
    job_id = _create_job("bulk_delete", len(uids))

    def _run() -> None:
        lines = []
        processed = succeeded = skipped = failed = 0
        try:
            with client.IMAPConnectionManager() as mail:
                for uid in uids:
                    database.update_job(job_id, current_item=f"UID {uid}")
                    email_data = database.get_email(uid)
                    if not email_data:
                        processed += 1
                        failed += 1
                        lines.append(f"{uid} | failed | not found")
                    elif email_data["folder"].lower() in TRASH_NAMES and not ALLOW_PERMANENT_DELETE:
                        processed += 1
                        skipped += 1
                        lines.append(f"{uid} | skipped | already in '{email_data['folder']}'")
                    else:
                        try:
                            if client.delete_email(mail, email_data["folder"], uid):
                                processed += 1
                                succeeded += 1
                                lines.append(f"{uid} | deleted")
                            else:
                                processed += 1
                                failed += 1
                                reason = client.get_last_error() or "IMAP delete returned False"
                                lines.append(f"{uid} | failed | {reason}")
                        except Exception as e:
                            processed += 1
                            failed += 1
                            lines.append(f"{uid} | failed | {e}")
                    database.update_job(
                        job_id,
                        processed=processed,
                        succeeded=succeeded,
                        skipped=skipped,
                        failed=failed,
                        lines="\n".join(lines),
                    )
            database.update_job(job_id, status="completed", current_item=None, finished_at=time.time())
        except Exception as e:
            database.update_job(job_id, status="failed", error=str(e), current_item=None, finished_at=time.time())

    threading.Thread(target=_run, daemon=True).start()
    return f"Started bulk_delete job '{job_id}' for {len(uids)} emails. Poll with get_job_status(job_id='{job_id}') every ~30 seconds (longer for large batches)."


@mcp.tool()
def bulk_move_emails(uids: list[int], target_folder: str) -> str:
    """Start a background job to move multiple emails by UID to another folder. Poll progress with get_job_status(job_id)."""
    database.init_db()
    job_id = _create_job(f"bulk_move -> {target_folder}", len(uids))

    def _run() -> None:
        lines = []
        processed = succeeded = failed = 0
        try:
            with client.IMAPConnectionManager() as mail:
                for uid in uids:
                    database.update_job(job_id, current_item=f"UID {uid}")
                    email_data = database.get_email(uid)
                    if not email_data:
                        processed += 1
                        failed += 1
                        lines.append(f"{uid} | failed | not found")
                    else:
                        try:
                            if client.move_email(mail, email_data["folder"], uid, target_folder):
                                processed += 1
                                succeeded += 1
                                lines.append(f"{uid} | moved -> {target_folder}")
                            else:
                                processed += 1
                                failed += 1
                                reason = client.get_last_error() or "IMAP move returned False"
                                lines.append(f"{uid} | failed | {reason}")
                        except Exception as e:
                            processed += 1
                            failed += 1
                            lines.append(f"{uid} | failed | {e}")
                    database.update_job(
                        job_id,
                        processed=processed,
                        succeeded=succeeded,
                        failed=failed,
                        lines="\n".join(lines),
                    )
            database.update_job(job_id, status="completed", current_item=None, finished_at=time.time())
        except Exception as e:
            database.update_job(job_id, status="failed", error=str(e), current_item=None, finished_at=time.time())

    threading.Thread(target=_run, daemon=True).start()
    return f"Started bulk_move job '{job_id}' for {len(uids)} emails -> '{target_folder}'. Poll with get_job_status(job_id='{job_id}') every ~30 seconds (longer for large batches)."


def main() -> None:
    parser = argparse.ArgumentParser(description="Yahoo Email MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http", "https"],
        default="stdio",
        help="Transport protocol (default: stdio)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for HTTP/HTTPS")
    parser.add_argument("--port", type=int, default=8000, help="Bind port for HTTP/HTTPS")
    parser.add_argument("--ssl-certfile", help="Path to SSL certificate (required for https)")
    parser.add_argument("--ssl-keyfile", help="Path to SSL private key (required for https)")
    parser.add_argument(
        "--allow-permanent-delete",
        action="store_true",
        help="Allow permanent deletion of emails already in Trash",
    )
    args = parser.parse_args()

    global ALLOW_PERMANENT_DELETE
    ALLOW_PERMANENT_DELETE = args.allow_permanent_delete

    if args.transport == "stdio":
        mcp.run(transport="stdio")
        return

    if args.transport == "https" and (not args.ssl_certfile or not args.ssl_keyfile):
        parser.error("--ssl-certfile and --ssl-keyfile are required when using --transport https")

    app = mcp.streamable_http_app()
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        ssl_certfile=args.ssl_certfile if args.transport == "https" else None,
        ssl_keyfile=args.ssl_keyfile if args.transport == "https" else None,
    )


if __name__ == "__main__":
    main()
