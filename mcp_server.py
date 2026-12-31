#!/usr/bin/env python3
"""MCP server for Yahoo Email (supports stdio and HTTP/HTTPS streamable-http)."""

import argparse
import atexit
from collections import OrderedDict
import logging
import os
import signal
import threading
import time
import uuid
from typing import Optional

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:
    from mcp.server.mcpserver import MCPServer as FastMCP
import uvicorn

import client
import database
import json
import workflows

try:
    from importlib.metadata import version as _pkg_version
    _MCP_VERSION = _pkg_version("yahoo-email")
except Exception:
    _MCP_VERSION = "0.6.2"

mcp = FastMCP("yahoo_email")
if hasattr(mcp, "_mcp_server"):
    mcp._mcp_server.version = _MCP_VERSION
ALLOW_PERMANENT_DELETE = False
ALLOW_SEND = False
TRASH_NAMES = {"trash", "deleted", "deleted items", "bin"}
_PENDING_SENDS: dict[str, dict] = {}
_SEND_TIMESTAMPS: list[float] = []
_SEND_LOCK = threading.Lock()
MAX_SENDS_PER_HOUR = 5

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
if hasattr(signal, "SIGBREAK"):
    signal.signal(signal.SIGBREAK, _handle_shutdown)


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
def folder(action: str = "create", name: str = "", new_name: Optional[str] = None) -> str:
    """Manage IMAP folders on the Yahoo Mail server.

    Args:
        action: Operation to perform: 'create', 'rename', or 'delete'.
        name: Target folder name (for 'create', 'rename', or 'delete').
        new_name: New folder name (required when action is 'rename').
    """
    act = (action or "").strip().lower()
    if not name:
        return "Error: 'name' is required."
    if act == "create":
        with client.IMAPConnectionManager() as mail:
            _, msg = client.create_folder(mail, name)
            return msg
    elif act == "rename":
        if not new_name:
            return "Error: 'new_name' is required when action is 'rename'."
        with client.IMAPConnectionManager() as mail:
            _, msg = client.rename_folder(mail, name, new_name)
            return msg
    elif act == "delete":
        with client.IMAPConnectionManager() as mail:
            _, msg = client.delete_folder(mail, name)
            return msg
    else:
        return f"Error: Unknown action '{action}'. Must be 'create', 'rename', or 'delete'."


@mcp.tool()
def save_draft(to: str, subject: str, body: str, cc: Optional[str] = None, body_format: str = "plain") -> str:
    """Save an email as a draft in Yahoo's Draft folder (safe, does not send).
    body_format can be 'plain', 'markdown', or 'html'."""
    with client.IMAPConnectionManager() as mail:
        _, msg = client.save_draft(mail, to, subject, body, cc=cc, body_format=body_format)
        return msg


@mcp.tool()
def send_email(
    to: str,
    subject: str,
    body: str,
    cc: Optional[str] = None,
    body_format: str = "plain",
    confirm_token: Optional[str] = None,
) -> str:
    """Send an email via Yahoo SMTP (requires --allow-send or ALLOW_SEND=true).
    Allowlisted recipients (ALLOWED_RECIPIENTS in yahoo.txt) send directly (max 5/hour).
    Other recipients require a 2-step confirmation: first call saves a draft and returns confirm_token; second call with confirm_token sends."""
    settings = client.read_sync_settings()
    if not (ALLOW_SEND or settings["allow_send"]):
        return "Refused: sending is disabled (start with --allow-send or set ALLOW_SEND=true in yahoo.txt). Use save_draft instead."

    now = time.time()
    with _SEND_LOCK:
        _SEND_TIMESTAMPS[:] = [t for t in _SEND_TIMESTAMPS if now - t < 3600]
        if len(_SEND_TIMESTAMPS) >= MAX_SENDS_PER_HOUR:
            return f"Rate limit reached: max {MAX_SENDS_PER_HOUR} sends per hour."

    from email.utils import parseaddr
    raw_targets = [a.strip() for a in (to.split(",") + (cc.split(",") if cc else [])) if a.strip()]
    target_addrs = {parseaddr(a)[1].lower() or a.lower() for a in raw_targets}
    allowlist = settings["allowed_recipients"]
    is_allowlisted = bool(allowlist) and target_addrs.issubset(allowlist)

    if not is_allowlisted:
        if not confirm_token:
            with client.IMAPConnectionManager() as mail:
                _, draft_msg = client.save_draft(mail, to, subject, body, cc=cc, body_format=body_format)
            token = uuid.uuid4().hex[:8]
            with _SEND_LOCK:
                if len(_PENDING_SENDS) >= 50:
                    _PENDING_SENDS.pop(next(iter(_PENDING_SENDS)))
                _PENDING_SENDS[token] = {
                    "to": to,
                    "cc": cc,
                    "subject": subject,
                    "body": body,
                    "body_format": body_format,
                    "expires_at": now + 600,
                }
            return (
                f"Confirmation required (recipient not in ALLOWED_RECIPIENTS). {draft_msg}\n"
                f"Ask the user to confirm, then call send_email(..., confirm_token='{token}') within 10 minutes."
            )
        with _SEND_LOCK:
            pending = _PENDING_SENDS.pop(confirm_token, None)
        if not pending or pending["expires_at"] < now:
            return f"Invalid or expired confirm_token '{confirm_token}'. Call send_email without confirm_token to generate a new one."
        if (
            pending["to"] != to
            or pending["subject"] != subject
            or pending["body"] != body
            or pending["cc"] != cc
            or pending.get("body_format", "plain") != body_format
        ):
            return "Confirmation mismatch: to/cc/subject/body/body_format do not match the staged draft."

    result = client.send_smtp_email(to, subject, body, cc=cc, body_format=body_format)
    with _SEND_LOCK:
        _SEND_TIMESTAMPS.append(time.time())
    return result


@mcp.tool()
def db_info() -> str:
    """Show local SQLite database stats (path, size, folders, read/unread/cached counts, per-folder counts and sizes)."""
    database.init_db()
    db_path = database.get_db_path()
    db_size_kb = os.path.getsize(db_path) / 1024 if os.path.exists(db_path) else 0.0
    lines = [
        f"Server Version: {_MCP_VERSION}",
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
        who = (
            f"to: {r['recipient']}"
            if (r.get("folder") or "").lower() in {"sent", "sent items"} and r.get("recipient")
            else r.get("sender", "")
        )
        lines.append(f"{r.get('folder', '')} | {r['uid']} | {r.get('date', '')} | {size_str} | {seen_str} | {att_str} | {who} | {r.get('subject', '')}")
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
def view_email(
    uid: str,
    folder: Optional[str] = None,
    force_remote: bool = False,
    download_attachments: bool = False,
    attachment_dir: Optional[str] = None,
) -> dict:
    """View full details and body of an email by UID (optionally specify folder or download attachments)."""
    database.init_db()
    email_data = database.get_email(uid, folder=folder)
    if not email_data:
        return {"error": f"Email UID {uid} not found locally. Run sync_emails first."}

    if not email_data.get("body_text") or force_remote:
        with client.IMAPConnectionManager() as mail:
            res = client.fetch_full_email(mail, email_data["folder"], uid)
            if res:
                email_data["body_text"], email_data["body_html"] = res
    if download_attachments:
        with client.IMAPConnectionManager() as mail:
            email_data["downloaded_attachments"] = client.fetch_email_attachments(
                mail, email_data["folder"], uid, output_dir=attachment_dir
            )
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


def _scan_mbox_ids_for_mcp(output_path: str) -> set[str]:
    return client.scan_mbox_message_ids(output_path)


@mcp.tool()
def list_archive_defs() -> str:
    """List all saved recurring archive definitions and their run/cache status."""
    database.init_db()
    defs = database.list_export_defs()
    if not defs:
        return "No archive definitions configured."
    header = "name | enabled | runs | last_run | last_exported | delete_after | cache | folder | where | sql | output_path"
    rows = [header]
    for d in defs:
        rows.append(
            f"{d['name']} | {'yes' if d['enabled'] else 'no'} | {d['run_count']} | "
            f"{d['last_run_at'] or 'never'} | {d['last_exported_count']} | "
            f"{'yes' if d['delete_after'] else 'no'} | {'yes' if d['has_cache'] else 'no'} | "
            f"{d['folder'] or ''} | {d['where_clause'] or ''} | {d['sql_query'] or ''} | {d['output_path']}"
        )
    return "\n".join(rows)


@mcp.tool()
def save_archive_def(
    name: str,
    output_path: Optional[str] = None,
    folder: Optional[str] = None,
    where_clause: Optional[str] = None,
    sql_query: Optional[str] = None,
    batch_size: Optional[int] = None,
    delete_after: Optional[bool] = None,
    enabled: Optional[bool] = None,
) -> str:
    """Create or update a named recurring archive definition in SQLite."""
    database.init_db()
    existing = database.get_export_def(name, include_cache=False)
    try:
        if not existing:
            if not output_path:
                return "Error: output_path is required when creating a new archive definition."
            created = database.create_export_def(
                name=name,
                output_path=output_path,
                folder=folder,
                where_clause=where_clause,
                sql_query=sql_query,
                batch_size=batch_size if batch_size is not None else 25,
                delete_after=bool(delete_after),
                enabled=True if enabled is None else bool(enabled),
            )
            return f"Created archive definition '{created['name']}' -> {created['output_path']}"

        fields: dict = {}
        if output_path is not None:
            fields["output_path"] = output_path
        if folder is not None:
            fields["folder"] = folder or None
        if where_clause is not None:
            fields["where_clause"] = where_clause or None
        if sql_query is not None:
            fields["sql_query"] = sql_query or None
        if batch_size is not None:
            fields["batch_size"] = batch_size
        if delete_after is not None:
            fields["delete_after"] = delete_after
        if enabled is not None:
            fields["enabled"] = enabled
        updated = database.update_export_def(name, **fields)
        return f"Updated archive definition '{updated['name']}' -> {updated['output_path']}"
    except (ValueError, LookupError) as e:
        return f"Error: {e}"


@mcp.tool()
def delete_archive_def(name: str) -> str:
    """Explicitly delete a saved archive definition (leaves any .mbox file on disk intact)."""
    database.init_db()
    if database.delete_export_def(name):
        return f"Deleted archive definition '{name}'."
    return f"Archive definition '{name}' not found."


@mcp.tool()
def export_mbox_adhoc(
    output_path: str,
    folder: Optional[str] = None,
    where_clause: Optional[str] = None,
    sql_query: Optional[str] = None,
    batch_size: int = 25,
    delete_after: bool = False,
    dry_run: bool = False,
) -> str:
    """Export emails ad hoc to an .mbox file (background job unless dry_run=True)."""
    database.init_db()
    try:
        res = database.resolve_archive_targets(folder=folder, where_clause=where_clause, sql_query=sql_query)
    except (ValueError, LookupError) as e:
        return f"Error: {e}"

    total = res["matched_total"]
    if dry_run:
        return (
            f"[Dry Run] Matched {total} email(s) across {len(res['uids_by_folder'])} folder(s) -> '{output_path}'."
        )

    if total == 0 and res["is_criteria_based"] and not res["folder"]:
        return "No matching emails found for criteria (0 exported)."

    job_id = _create_job(f"export_mbox -> {output_path}", total)

    def _run() -> None:
        processed = exported_acc = skipped_acc = 0

        def _on_progress(processed_delta: int, exported_delta: int, skipped_delta: int, folder_name: str) -> None:
            nonlocal processed, exported_acc, skipped_acc
            processed += processed_delta
            exported_acc += exported_delta
            skipped_acc += skipped_delta
            database.update_job(
                job_id,
                processed=processed,
                succeeded=exported_acc,
                skipped=skipped_acc,
                current_item=f"{folder_name} ({processed}/{total})",
            )

        try:
            with client.IMAPConnectionManager() as mail:
                exp, skp, updated_ids = client.export_to_mbox(
                    mail,
                    res["uids_by_folder"],
                    output_path,
                    batch_size=batch_size,
                    delete_after=delete_after,
                    verify_folder=res["folder"],
                    progress_cb=_on_progress,
                    cancel_check=lambda: _is_cancelled(job_id),
                    return_ids=True,
                )
            if _is_cancelled(job_id):
                database.update_job(
                    job_id,
                    status="user_cancelled",
                    error=f"Cancelled after exporting {exp} email(s)",
                    current_item=None,
                    finished_at=time.time(),
                )
                return
            database.update_job(
                job_id,
                status="completed",
                processed=exp + skp,
                succeeded=exp,
                skipped=skp,
                lines=f"Exported {exp} email(s), skipped {skp}, total_in_mbox={len(updated_ids)} -> {output_path}",
                current_item=None,
                finished_at=time.time(),
            )
        except Exception as e:
            database.update_job(job_id, status="failed", error=str(e), current_item=None, finished_at=time.time())
        finally:
            _clear_cancel_event(job_id)

    threading.Thread(target=_run, daemon=True).start()
    return f"Started ad hoc export job '{job_id}' ({total} candidate(s)) -> '{output_path}'. Poll with get_job_status(job_id='{job_id}')."


@mcp.tool()
def run_archive(
    name: Optional[str] = None,
    run_all: bool = False,
    dry_run: bool = False,
) -> str:
    """Run a named recurring archive definition (or all enabled definitions when run_all=True)."""
    database.init_db()
    if not name and not run_all:
        return "Error: Specify either 'name' or run_all=True."
    if name and run_all:
        return "Error: Specify either 'name' or run_all=True, not both."

    target_names = [name] if name else [d["name"] for d in database.list_export_defs(only_enabled=True)]
    if not target_names:
        return "No enabled archive definitions to run."

    if dry_run:
        previews = []
        for t_name in target_names:
            d = database.get_export_def(t_name, include_cache=True)
            if not d:
                previews.append(f"{t_name}: Error - definition not found")
                continue
            try:
                known_ids, cache_hit = database.load_validated_msgid_cache(d)
                r = database.resolve_archive_targets(
                    folder=d["folder"],
                    where_clause=d["where_clause"],
                    sql_query=d["sql_query"],
                    known_msg_ids=known_ids if cache_hit else None,
                )
                previews.append(
                    f"{t_name}: matched={r['matched_total']}, pre_skipped={r['pre_skipped']}, "
                    f"to_fetch={r['to_fetch_total']}, cache={'valid' if cache_hit else 'rebuild'} -> {d['output_path']}"
                )
            except Exception as e:
                previews.append(f"{t_name}: Error - {e}")
        return "\n".join(previews)

    job_label = f"archive:{name}" if name else f"archive:all({len(target_names)})"
    job_id = _create_job(job_label, len(target_names))

    def _run() -> None:
        lines = []
        succeeded_defs = failed_defs = 0
        total_exported = total_skipped = 0
        try:
            for idx, t_name in enumerate(target_names, 1):
                if _is_cancelled(job_id):
                    database.update_job(
                        job_id,
                        status="user_cancelled",
                        error=f"Cancelled before '{t_name}'",
                        lines="\n".join(lines),
                        current_item=None,
                        finished_at=time.time(),
                    )
                    return

                database.update_job(job_id, current_item=f"{t_name} ({idx}/{len(target_names)})")
                try:
                    d = database.get_export_def(t_name, include_cache=True)
                    if not d:
                        raise LookupError(f"Archive definition '{t_name}' not found.")
                    known_ids, cache_hit = database.load_validated_msgid_cache(d)
                    r = database.resolve_archive_targets(
                        folder=d["folder"],
                        where_clause=d["where_clause"],
                        sql_query=d["sql_query"],
                        known_msg_ids=known_ids if cache_hit else None,
                    )
                    if r["to_fetch_total"] == 0 and not r["folder"]:
                        final_ids = known_ids if cache_hit else _scan_mbox_ids_for_mcp(d["output_path"])
                        database.record_export_def_run(t_name, 0, d["output_path"], msgid_set=final_ids)
                        succeeded_defs += 1
                        total_skipped += r["pre_skipped"]
                        lines.append(f"{t_name} | ok | exported=0 skipped={r['pre_skipped']} total_in_mbox={len(final_ids)}")
                    else:
                        def_exported = 0
                        def_skipped = 0
                        to_fetch = r["to_fetch_total"]

                        def _on_progress(processed_delta: int = 0, exported_delta: int = 0, skipped_delta: int = 0, folder_name: str = "", **_kw) -> None:
                            nonlocal def_exported, def_skipped
                            def_exported += exported_delta
                            def_skipped += skipped_delta
                            database.update_job(
                                job_id,
                                current_item=f"{t_name} ({idx}/{len(target_names)}): {def_exported} exported, {def_skipped} skipped / {to_fetch}",
                            )

                        try:
                            with client.IMAPConnectionManager() as mail:
                                exp, skp, updated_ids = client.export_to_mbox(
                                    mail,
                                    r["uids_by_folder"],
                                    d["output_path"],
                                    batch_size=d["batch_size"],
                                    delete_after=bool(d["delete_after"]),
                                    known_msg_ids=known_ids if cache_hit else None,
                                    archive_label=t_name,
                                    verify_folder=r["folder"],
                                    return_ids=True,
                                    progress_cb=_on_progress,
                                    cancel_check=lambda: _is_cancelled(job_id),
                                )
                        except Exception as inner_e:
                            if def_exported > 0:
                                try:
                                    partial_ids = _scan_mbox_ids_for_mcp(d["output_path"])
                                    database.record_export_def_run(
                                        t_name, def_exported, d["output_path"], msgid_set=partial_ids
                                    )
                                except Exception:
                                    pass
                            raise RuntimeError(f"{inner_e} (exported={def_exported}, skipped={def_skipped} before failure)") from inner_e
                        if _is_cancelled(job_id):
                            database.update_job(
                                job_id,
                                status="user_cancelled",
                                error=f"Cancelled during '{t_name}'",
                                lines="\n".join(lines),
                                current_item=None,
                                finished_at=time.time(),
                            )
                            return
                        database.record_export_def_run(t_name, exp, d["output_path"], msgid_set=updated_ids)
                        succeeded_defs += 1
                        total_exported += exp
                        total_skipped += r["pre_skipped"] + skp
                        lines.append(f"{t_name} | ok | exported={exp} skipped={r['pre_skipped'] + skp} total_in_mbox={len(updated_ids)}")
                except Exception as def_err:
                    failed_defs += 1
                    lines.append(f"{t_name} | failed | {def_err}")

                database.update_job(
                    job_id,
                    processed=idx,
                    succeeded=succeeded_defs,
                    skipped=total_skipped,
                    failed=failed_defs,
                    lines="\n".join(lines),
                )

            final_status = "failed" if (failed_defs and succeeded_defs == 0) else "completed"
            err_msg = f"{failed_defs} archive definition(s) failed" if failed_defs else None
            database.update_job(
                job_id,
                status=final_status,
                error=err_msg,
                lines="\n".join(lines),
                current_item=None,
                finished_at=time.time(),
            )
        except Exception as e:
            database.update_job(job_id, status="failed", error=str(e), current_item=None, finished_at=time.time())
        finally:
            _clear_cancel_event(job_id)

    threading.Thread(target=_run, daemon=True).start()
    return f"Started archive job '{job_id}' for {len(target_names)} definition(s). Poll with get_job_status(job_id='{job_id}')."


@mcp.tool()
def define_workflow(name: str, steps: list[dict], description: str = "") -> str:
    """Save or update a named multi-step workflow.
    Each item in steps is a dict with a 'type' key:
      - {"type": "select", "folder": "INBOX", "from_domain": "...", "query": "...", "since": "...", "before": "...", "where": "...", "uids": [...]}
      - {"type": "move", "target_folder": "USPS"}
      - {"type": "delete"}
      - {"type": "sync", "folders": ["INBOX", "USPS"], "days": 2}
      - {"type": "archive", "name": "USPS"}
    Run with run_workflow(name=..., dry_run=True) to preview, then dry_run=False to execute."""
    database.init_db()
    errs = workflows.validate_steps(steps)
    if errs:
        return "Invalid workflow:\n" + "\n".join(f"  - {e}" for e in errs)
    database.upsert_workflow(name, json.dumps(steps), description=description)
    return f"Saved workflow '{name}' with {len(steps)} step(s)."


@mcp.tool()
def list_workflows(name: Optional[str] = None) -> str:
    """List saved workflows, or return the raw JSON definition for a single workflow by name."""
    database.init_db()
    if name:
        w = database.get_workflow(name)
        if not w:
            return f"Workflow '{name}' not found."
        try:
            steps_pretty = json.dumps(json.loads(w["steps_json"]), indent=2)
        except Exception:
            steps_pretty = w["steps_json"]
        return steps_pretty
    wfs = database.list_workflows()
    if not wfs:
        return "No workflows defined."
    lines = ["name | steps | runs | last_status | last_run_at | description"]
    for w in wfs:
        try:
            step_types = " -> ".join(s.get("type", "?") for s in json.loads(w["steps_json"]))
        except Exception:
            step_types = "?"
        lines.append(
            f"{w['name']} | {step_types} | {w['run_count']} | {w['last_status'] or 'never'} | {w['last_run_at'] or 'never'} | {w['description'] or ''}"
        )
    return "\n".join(lines)


@mcp.tool()
def delete_workflow(name: str) -> str:
    """Delete a saved workflow definition by name."""
    database.init_db()
    if database.delete_workflow(name):
        return f"Deleted workflow '{name}'."
    return f"Workflow '{name}' not found."


@mcp.tool()
def run_workflow(
    name: Optional[str] = None,
    steps: Optional[list[dict]] = None,
    dry_run: bool = True,
) -> str:
    """Run a saved workflow by name or an ad-hoc steps list.
    Step formats: select ({type, folder, from_domain/query/since/before/where/uids}), move ({type, target_folder}),
    delete ({type}), sync ({type, folders, days}), archive ({type, name}).
    Defaults to dry_run=True for preview; set dry_run=False to execute in background and poll get_job_status(job_id)."""
    database.init_db()
    if name:
        w = database.get_workflow(name)
        if not w:
            return f"Workflow '{name}' not found."
        resolved_steps = json.loads(w["steps_json"])
    elif steps:
        resolved_steps = steps
    else:
        return "Error: provide either 'name' (saved workflow) or 'steps' (ad-hoc step list)."

    if dry_run:
        runner = workflows.WorkflowRunner(resolved_steps, workflow_name=name)
        return runner.preview()

    job_id = _create_job(f"workflow:{name or 'ad-hoc'}", len(resolved_steps))

    def _run() -> None:
        try:
            runner = workflows.WorkflowRunner(
                resolved_steps,
                workflow_name=name,
                job_id=job_id,
                cancel_check=lambda: _is_cancelled(job_id),
                allow_permanent_delete=ALLOW_PERMANENT_DELETE,
            )
            runner.execute()
        finally:
            _clear_cancel_event(job_id)

    threading.Thread(target=_run, daemon=True).start()
    return f"Started workflow job '{job_id}' ({name or 'ad-hoc'}, {len(resolved_steps)} step(s)). Poll with get_job_status(job_id='{job_id}') every ~30 seconds."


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
    parser.add_argument(
        "--allow-send",
        action="store_true",
        help="Enable send_email tool (otherwise only save_draft is allowed)",
    )
    parser.add_argument(
        "--log-file",
        help="Optional path to write MCP server logs (disabled by default)",
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Log level when --log-file is set (default: INFO)",
    )
    args = parser.parse_args()

    if args.log_file:
        logging.basicConfig(
            filename=args.log_file,
            level=getattr(logging, args.log_level),
            format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
        )
        logging.info("Starting Yahoo Email MCP server (transport=%s, log_level=%s)", args.transport, args.log_level)

    global ALLOW_PERMANENT_DELETE, ALLOW_SEND
    ALLOW_PERMANENT_DELETE = args.allow_permanent_delete
    ALLOW_SEND = args.allow_send

    database.init_db()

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
