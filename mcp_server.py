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


@mcp.tool()
def list_emails(
    folder: str = "INBOX",
    limit: int = 20,
    unread_only: bool = False,
) -> list[dict]:
    """List cached emails from the local database."""
    database.init_db()
    return database.list_emails(folder=folder, limit=limit, unread_only=unread_only)


@mcp.tool()
def search_emails(
    query: str,
    folder: Optional[str] = None,
    limit: int = 20,
) -> list[dict]:
    """Search cached emails in the local database."""
    database.init_db()
    return database.search_emails(query=query, folder=folder, limit=limit)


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
        client.mark_email(mail, email_data["folder"], uid, read=read)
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
