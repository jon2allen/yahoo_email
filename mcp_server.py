#!/usr/bin/env python3
"""MCP server for Yahoo Email (supports stdio and HTTP/HTTPS streamable-http)."""

import argparse
import atexit
from collections import OrderedDict
import os
import signal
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
_CANCEL_EVENTS: dict[str, threading.Event] = {}
_CANCEL_LOCK = threading.Lock()


def _create_job(job_type: str, total: int) -> str:
    job_id = uuid.uuid4().hex[:8]
    with _CANCEL_LOCK:
        _CANCEL_EVENTS[job_id] = threading.Event()
    database.create_job(job_id, job_type, total, time.time(), max_jobs=MAX_JOBS)
    return job_id


def _is_cancelled(job_id: str) -> bool:
    with _CANCEL_LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
        return ev.is_set() if ev else False


def _clear_cancel_event(job_id: str) -> None:
    with _CANCEL_LOCK:
        _CANCEL_EVENTS.pop(job_id, None)


def _handle_shutdown(signum=None, frame=None) -> None:
    with _CANCEL_LOCK:
        active_ids = list(_CANCEL_EVENTS.keys())
        for ev in _CANCEL_EVENTS.values():
            ev.set()
    now = time.time()
    for jid in active_ids:
        job = database.get_job(jid)
        if job and job["status"] in ("running", "cancelling"):
            last_line = job["lines"].splitlines()[-1] if job.get("lines") else "none"
            database.update_job(
                jid,
                status="server_shutdown",
                error=f"MCP server shut down after: {last_line}",
                current_item=None,
                finished_at=now,
            )


atexit.register(_handle_shutdown)
signal.signal(signal.SIGTERM, _handle_shutdown)


@mcp.tool()
def cancel_job(job_id: str) -> str:
    """Request clean cancellation of a running background job (marks status as 'user_cancelled' in DB)."""
    database.init_db()
    job = database.get_job(job_id)
    if not job:
        return f"Job '{job_id}' not found."
    if job["status"] != "running":
        last_line = job["lines"].splitlines()[-1] if job.get("lines") else "none"
        return f"Job '{job_id}' is already '{job['status']}' (last operation: {last_line})."
    with _CANCEL_LOCK:
        ev = _CANCEL_EVENTS.get(job_id)
        if ev:
            ev.set()
    database.update_job(job_id, status="cancelling")
    return f"Cancellation requested for job '{job_id}'. Poll get_job_status(job_id='{job_id}') to see where it stopped."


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
def db_info() -> str:
    """Show local SQLite database stats (path, size, folders, read/unread/cached counts, per-folder counts and sizes)."""
    database.init_db()
    db_path = database.get_db_path()
    db_size_kb = os.path.getsize(db_path) / 1024 if os.path.exists(db_path) else 0.0
    lines = [
        f"Database Path: {db_path}",
        f"Database Size: {db_size_kb:.2f} KB",
        "",
    ]
    with database.get_connection() as conn:
        folders = conn.execute("SELECT name, uid_validity, last_synced_at FROM folders ORDER BY name").fetchall()
        lines.append(f"Folders registered: {len(folders)}")
        for f in folders:
            synced = f["last_synced_at"] or "unknown"
            lines.append(f"  - {f['name']} (UIDVALIDITY: {f['uid_validity']}, Last synced: {synced})")
        lines.append("")

        total_emails = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        seen_emails = conn.execute("SELECT COUNT(*) FROM emails WHERE seen = 1").fetchone()[0]
        unseen_emails = total_emails - seen_emails
        cached_bodies = conn.execute("SELECT COUNT(*) FROM emails WHERE body_text IS NOT NULL OR body_html IS NOT NULL").fetchone()[0]

        lines.extend([
            f"Total Cached Emails: {total_emails}",
            f"  - Read:            {seen_emails}",
            f"  - Unread:          {unseen_emails}",
            f"  - Cached Bodies:   {cached_bodies}",
            "",
            "Folder | Email Count | Total Size (MB)",
        ])
        folder_stats = conn.execute(
            "SELECT folder, COUNT(*) as count, SUM(size) as total_size FROM emails GROUP BY folder ORDER BY count DESC"
        ).fetchall()
        for row in folder_stats:
            size_mb = (row["total_size"] or 0) / (1024 * 1024)
            lines.append(f"{row['folder'] or 'Unknown'} | {row['count']} | {size_mb:.3f}")

    return "\n".join(lines)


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
        last_success = "none"
        try:
            with client.IMAPConnectionManager() as mail:
                if all_folders:
                    folders = client.list_folders(mail)
                    database.update_job(job_id, total=len(folders))
                    for f in folders:
                        if _is_cancelled(job_id):
                            database.update_job(
                                job_id,
                                status="user_cancelled",
                                error=f"Cancelled by user after: {last_success}",
                                current_item=None,
                                finished_at=time.time(),
                            )
                            return
                        database.update_job(job_id, current_item=f)
                        client.sync_folder(mail, f, days=days)
                        processed += 1
                        succeeded += 1
                        last_success = f
                        lines.append(f"{f} | synced (days={days})")
                        database.update_job(job_id, processed=processed, succeeded=succeeded, lines="\n".join(lines))
                else:
                    target = "INBOX" if folder.upper() == "INBOX" else folder
                    if _is_cancelled(job_id):
                        database.update_job(
                            job_id,
                            status="user_cancelled",
                            error=f"Cancelled by user after: {last_success}",
                            current_item=None,
                            finished_at=time.time(),
                        )
                        return
                    database.update_job(job_id, current_item=target)
                    client.sync_folder(mail, target, days=days)
                    last_success = target
                    lines.append(f"{target} | synced (days={days})")
                    database.update_job(job_id, processed=1, succeeded=1, lines="\n".join(lines))
            database.update_job(job_id, status="completed", current_item=None, finished_at=time.time())
        except Exception as e:
            database.update_job(job_id, status="failed", error=str(e), current_item=None, finished_at=time.time())
        finally:
            _clear_cancel_event(job_id)

    threading.Thread(target=_run, daemon=True).start()
    target_desc = "all folders" if all_folders else ("INBOX" if folder.upper() == "INBOX" else folder)
    return f"Started sync_emails job '{job_id}' for {target_desc} (days={days}). Poll with get_job_status(job_id='{job_id}') every ~3 minutes."


def _format_compact_emails(rows: list[dict], total: int, offset: int, folder: Optional[str] = None) -> str:
    last_synced = database.get_folder_last_synced(folder) or "unknown"
    if not rows:
        return f"Total: {total} (showing 0) | Last synced: {last_synced}"
    start = offset + 1
    end = offset + len(rows)
    att_enabled = client.is_attachment_caching_enabled()
    lines = [f"Total: {total} (showing {start}-{end}) | Last synced: {last_synced}"]
    for r in rows:
        size_str = f"{r['size']} B" if r.get('size') is not None else "N/A"
        seen_str = "read" if r.get('seen') else "unread"
        if not att_enabled:
            att_str = "attachments: N/A"
        else:
            att_cnt = r.get('attachment_count') or 0
            att_str = "1 attachment" if att_cnt == 1 else f"{att_cnt} attachments"
        lines.append(f"{r.get('folder', '')} | {r['uid']} | {r.get('date', '')} | {size_str} | {seen_str} | {att_str} | {r.get('sender', '')} | {r.get('subject', '')}")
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
    has_attachments: bool = False,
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
        has_attachments=has_attachments,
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
    has_attachments: bool = False,
    sql: Optional[str] = None,
) -> str:
    """Search cached emails in the local database (newest first, compact format).
    Use regular parameters (query, folder, from_domain, since, before, limit, offset) for basic lists.
    Optionally pass sql (read-only SELECT/WITH) for aggregations or custom queries; returns a pipe-delimited table."""
    database.init_db()
    if sql is not None:
        try:
            columns, rows, truncated, total = database.run_readonly_sql(sql, limit=limit)
        except Exception as e:
            return f"SQL error: {e}"
        if not columns:
            return "Query executed (no columns returned)."
        total_str = f" of {total}" if total is not None else ""
        header = f"Rows: {len(rows)}{total_str}{' (truncated to limit=' + str(limit) + ')' if truncated else ''}"
        lines = [header, " | ".join(columns)]
        for row in rows:
            cells = [str(v).replace("\n", " ").replace("\r", " ") if v is not None else "NULL" for v in row]
            lines.append(" | ".join(cells))
        return "\n".join(lines)

    rows, total = database.search_emails(
        search_query=query,
        folder_name=folder,
        limit=limit,
        offset=offset,
        since=since,
        before=before,
        from_domain=from_domain,
        has_attachments=has_attachments,
        return_total=True,
    )
    return _format_compact_emails(rows, total, offset, folder=folder)


@mcp.tool()
def view_email(uid: str, folder: Optional[str] = None, force_remote: bool = False) -> dict:
    """View full details and body of an email by UID (optionally specify folder if UID exists in multiple folders)."""
    database.init_db()
    email_data = database.get_email(uid, folder=folder)
    if not email_data:
        return {"error": f"Email UID {uid} not found locally. Run sync_emails first."}

    if not email_data.get("body_text") or force_remote:
        with client.IMAPConnectionManager() as mail:
            res = client.fetch_full_email(mail, email_data["folder"], uid)
            if res:
                email_data["body_text"], email_data["body_html"] = res
    if client.is_attachment_caching_enabled():
        email_data["attachments"] = database.get_email_attachments(uid, folder=email_data["folder"])
    else:
        email_data["attachments"] = "N/A (attachment caching disabled)"
    return email_data


@mcp.tool()
def mark_email(uid: str, read: bool = True, folder: Optional[str] = None) -> str:
    """Mark an email as read or unread (optionally specify folder if UID exists in multiple folders)."""
    database.init_db()
    email_data = database.get_email(uid, folder=folder)
    if not email_data:
        return f"Email UID {uid} not found locally."
    with client.IMAPConnectionManager() as mail:
        client.mark_email_seen(mail, email_data["folder"], uid, seen=read)
    return f"Marked UID {uid} as {'read' if read else 'unread'}."


@mcp.tool()
def move_email(uid: str, target_folder: str, folder: Optional[str] = None) -> str:
    """Move an email to another folder (optionally specify source folder if UID exists in multiple folders)."""
    database.init_db()
    email_data = database.get_email(uid, folder=folder)
    if not email_data:
        return f"Email UID {uid} not found locally."
    with client.IMAPConnectionManager() as mail:
        client.move_email(mail, email_data["folder"], uid, target_folder)
    return f"Moved UID {uid} to '{target_folder}'."


@mcp.tool()
def delete_email(uid: str, folder: Optional[str] = None) -> str:
    """Delete an email by UID (moves to Trash; permanent delete requires --allow-permanent-delete)."""
    database.init_db()
    email_data = database.get_email(uid, folder=folder)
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
def bulk_delete_emails(uids: list[int], folder: Optional[str] = None) -> str:
    """Start a background job to delete multiple emails by UID. Poll progress with get_job_status(job_id)."""
    if len(uids) > 9000:
        return f"Not allowed: cannot bulk delete more than 9000 emails in a single call (got {len(uids)})."
    database.init_db()
    job_id = _create_job("bulk_delete", len(uids))
    chunk_size = 100 if len(uids) > 1000 else 50

    def _run() -> None:
        lines = []
        processed = succeeded = skipped = failed = 0
        last_success = "none"
        try:
            with client.IMAPConnectionManager() as mail:
                if len(uids) < 10:
                    for uid in uids:
                        if _is_cancelled(job_id):
                            database.update_job(
                                job_id,
                                status="user_cancelled",
                                error=f"Cancelled by user after: {last_success}",
                                current_item=None,
                                finished_at=time.time(),
                            )
                            return
                        database.update_job(job_id, current_item=f"UID {uid}")
                        email_data = database.get_email(uid, folder=folder)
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
                                    last_success = f"UID {uid} deleted"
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
                else:
                    trash_folder = None
                    for f in client.list_folders(mail):
                        if f.lower() in TRASH_NAMES:
                            trash_folder = f
                            break

                    by_folder: dict[str, list[int]] = {}
                    for uid in uids:
                        email_data = database.get_email(uid, folder=folder)
                        if not email_data:
                            processed += 1
                            failed += 1
                            lines.append(f"{uid} | failed | not found")
                        elif email_data["folder"].lower() in TRASH_NAMES and not ALLOW_PERMANENT_DELETE:
                            processed += 1
                            skipped += 1
                            lines.append(f"{uid} | skipped | already in '{email_data['folder']}'")
                        else:
                            by_folder.setdefault(email_data["folder"], []).append(uid)

                    if lines:
                        database.update_job(
                            job_id, processed=processed, skipped=skipped, failed=failed, lines="\n".join(lines)
                        )

                    for src_folder, folder_uids in by_folder.items():
                        for i in range(0, len(folder_uids), chunk_size):
                            if _is_cancelled(job_id):
                                database.update_job(
                                    job_id,
                                    status="user_cancelled",
                                    error=f"Cancelled by user after: {last_success}",
                                    current_item=None,
                                    finished_at=time.time(),
                                )
                                return
                            chunk = folder_uids[i:i + chunk_size]
                            database.update_job(job_id, current_item=f"{src_folder} ({len(chunk)} UIDs)")
                            if trash_folder and src_folder != trash_folder:
                                ok = client.move_emails_batch(mail, src_folder, chunk, trash_folder)
                                if ok:
                                    processed += len(chunk)
                                    succeeded += len(chunk)
                                    last_success = f"{len(chunk)} UIDs from {src_folder} -> {trash_folder}"
                                    lines.extend(f"{u} | deleted" for u in chunk)
                                else:
                                    processed += len(chunk)
                                    failed += len(chunk)
                                    reason = client.get_last_error() or "IMAP batch delete failed"
                                    lines.extend(f"{u} | failed | {reason}" for u in chunk)
                            else:
                                for u in chunk:
                                    if client.delete_email(mail, src_folder, u):
                                        processed += 1
                                        succeeded += 1
                                        last_success = f"UID {u} deleted"
                                        lines.append(f"{u} | deleted")
                                    else:
                                        processed += 1
                                        failed += 1
                                        reason = client.get_last_error() or "IMAP delete returned False"
                                        lines.append(f"{u} | failed | {reason}")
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
        finally:
            _clear_cancel_event(job_id)

    threading.Thread(target=_run, daemon=True).start()
    return f"Started bulk_delete job '{job_id}' for {len(uids)} emails. Poll with get_job_status(job_id='{job_id}') every ~30 seconds (longer for large batches)."


@mcp.tool()
def bulk_move_emails(uids: list[int], target_folder: str, folder: Optional[str] = None) -> str:
    """Start a background job to move multiple emails by UID to another folder. Poll progress with get_job_status(job_id)."""
    if len(uids) > 9000:
        return f"Not allowed: cannot bulk move more than 9000 emails in a single call (got {len(uids)})."
    database.init_db()
    job_id = _create_job(f"bulk_move -> {target_folder}", len(uids))
    chunk_size = 100 if len(uids) > 1000 else 50

    def _run() -> None:
        lines = []
        processed = succeeded = failed = 0
        last_success = "none"
        try:
            with client.IMAPConnectionManager() as mail:
                if len(uids) < 10:
                    for uid in uids:
                        if _is_cancelled(job_id):
                            database.update_job(
                                job_id,
                                status="user_cancelled",
                                error=f"Cancelled by user after: {last_success}",
                                current_item=None,
                                finished_at=time.time(),
                            )
                            return
                        database.update_job(job_id, current_item=f"UID {uid}")
                        email_data = database.get_email(uid, folder=folder)
                        if not email_data:
                            processed += 1
                            failed += 1
                            lines.append(f"{uid} | failed | not found")
                        else:
                            try:
                                if client.move_email(mail, email_data["folder"], uid, target_folder):
                                    processed += 1
                                    succeeded += 1
                                    last_success = f"UID {uid} moved -> {target_folder}"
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
                else:
                    by_folder: dict[str, list[int]] = {}
                    for uid in uids:
                        email_data = database.get_email(uid, folder=folder)
                        if not email_data:
                            processed += 1
                            failed += 1
                            lines.append(f"{uid} | failed | not found")
                        else:
                            by_folder.setdefault(email_data["folder"], []).append(uid)

                    if lines:
                        database.update_job(job_id, processed=processed, failed=failed, lines="\n".join(lines))

                    for src_folder, folder_uids in by_folder.items():
                        for i in range(0, len(folder_uids), chunk_size):
                            if _is_cancelled(job_id):
                                database.update_job(
                                    job_id,
                                    status="user_cancelled",
                                    error=f"Cancelled by user after: {last_success}",
                                    current_item=None,
                                    finished_at=time.time(),
                                )
                                return
                            chunk = folder_uids[i:i + chunk_size]
                            database.update_job(job_id, current_item=f"{src_folder} ({len(chunk)} UIDs)")
                            ok = client.move_emails_batch(mail, src_folder, chunk, target_folder)
                            if ok:
                                processed += len(chunk)
                                succeeded += len(chunk)
                                last_success = f"{len(chunk)} UIDs from {src_folder} -> {target_folder}"
                                lines.extend(f"{u} | moved -> {target_folder}" for u in chunk)
                            else:
                                processed += len(chunk)
                                failed += len(chunk)
                                reason = client.get_last_error() or "IMAP batch move failed"
                                lines.extend(f"{u} | failed | {reason}" for u in chunk)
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
        finally:
            _clear_cancel_event(job_id)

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
