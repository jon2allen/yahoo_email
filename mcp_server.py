#!/usr/bin/env python3
"""MCP server for Yahoo Email (supports stdio and HTTP/HTTPS streamable-http)."""

import argparse
import os
from typing import Optional

from mcp.server.fastmcp import FastMCP
import uvicorn

import client
import database

mcp = FastMCP("yahoo_email")
ALLOW_PERMANENT_DELETE = False
TRASH_NAMES = {"trash", "deleted", "deleted items", "bin"}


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
    """Synchronize local SQLite database with Yahoo Mail server."""
    database.init_db()
    with client.IMAPConnectionManager() as mail:
        if all_folders:
            folders = client.list_folders(mail)
            for f in folders:
                client.sync_folder(mail, f, days=days)
            return f"Synced {len(folders)} folders: {', '.join(folders)}"
        target = "INBOX" if folder.upper() == "INBOX" else folder
        client.sync_folder(mail, target, days=days)
        return f"Synced folder '{target}' (days={days})"


def _format_compact_emails(rows: list[dict], total: int, offset: int) -> str:
    if not rows:
        return f"Total: {total} (showing 0)"
    start = offset + 1
    end = offset + len(rows)
    lines = [f"Total: {total} (showing {start}-{end})"]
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
    return _format_compact_emails(rows, total, offset)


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
    return _format_compact_emails(rows, total, offset)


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
    """Delete multiple emails by UID (moves to Trash; permanent delete requires --allow-permanent-delete)."""
    database.init_db()
    deleted = 0
    skipped = 0
    failed = 0
    lines = []

    with client.IMAPConnectionManager() as mail:
        for uid in uids:
            email_data = database.get_email(uid)
            if not email_data:
                failed += 1
                lines.append(f"{uid} | failed | not found")
                continue
            if email_data["folder"].lower() in TRASH_NAMES and not ALLOW_PERMANENT_DELETE:
                skipped += 1
                lines.append(f"{uid} | skipped | already in '{email_data['folder']}'")
                continue
            try:
                if client.delete_email(mail, email_data["folder"], uid):
                    deleted += 1
                    lines.append(f"{uid} | deleted")
                else:
                    failed += 1
                    lines.append(f"{uid} | failed | IMAP delete returned False")
            except Exception as e:
                failed += 1
                lines.append(f"{uid} | failed | {e}")

    summary = f"Summary: {deleted} deleted, {skipped} skipped, {failed} failed"
    return "\n".join([summary] + lines)


@mcp.tool()
def bulk_move_emails(uids: list[int], target_folder: str) -> dict:
    """Move multiple emails by UID to another folder."""
    database.init_db()
    moved = []
    not_found = []
    errors = []

    with client.IMAPConnectionManager() as mail:
        for uid in uids:
            email_data = database.get_email(uid)
            if not email_data:
                not_found.append(uid)
                continue
            try:
                if client.move_email(mail, email_data["folder"], uid, target_folder):
                    moved.append(uid)
                else:
                    errors.append({"uid": uid, "error": "IMAP move returned False"})
            except Exception as e:
                errors.append({"uid": uid, "error": str(e)})

    return {
        "moved_count": len(moved),
        "target_folder": target_folder,
        "moved": moved,
        "not_found": not_found,
        "errors": errors,
    }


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
