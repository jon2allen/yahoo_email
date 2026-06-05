#!/usr/bin/env python3
import sqlite3
import os
import sys
import argparse

DB_FILE = 'yahoo_mail.db'

def get_db_path():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(script_dir, DB_FILE)

def get_connection():
    db_path = get_db_path()
    if not os.path.exists(db_path):
        print(f"Error: Database file not found at {db_path}. Please initialize the DB first using the CLI.")
        sys.exit(1)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn

def show_stats():
    db_path = get_db_path()
    print(f"Database Path: {db_path}")
    print(f"Database Size: {os.path.getsize(db_path) / 1024:.2f} KB\n")
    
    with get_connection() as conn:
        # Folders count
        folders_cursor = conn.execute("SELECT name, uid_validity FROM folders")
        folders = folders_cursor.fetchall()
        print(f"Folders registered: {len(folders)}")
        for f in folders:
            print(f"  - {f['name']} (UIDVALIDITY: {f['uid_validity']})")
        print()
        
        # Emails breakdown
        total_emails = conn.execute("SELECT COUNT(*) FROM emails").fetchone()[0]
        seen_emails = conn.execute("SELECT COUNT(*) FROM emails WHERE seen = 1").fetchone()[0]
        unseen_emails = total_emails - seen_emails
        cached_bodies = conn.execute("SELECT COUNT(*) FROM emails WHERE body_text IS NOT NULL OR body_html IS NOT NULL").fetchone()[0]
        
        print(f"Total Cached Emails: {total_emails}")
        print(f"  - Read:            {seen_emails}")
        print(f"  - Unread:          {unseen_emails}")
        print(f"  - Cached Bodies:   {cached_bodies}")
        print()
        
        # Folder email counts and sizes
        print(f"{'Folder':<20} | {'Email Count':<12} | {'Total Size (MB)':<15}")
        print("-" * 55)
        folder_stats = conn.execute("""
            SELECT folder, COUNT(*) as count, SUM(size) as total_size 
            FROM emails 
            GROUP BY folder
        """).fetchall()
        for row in folder_stats:
            size_mb = (row['total_size'] or 0) / (1024 * 1024)
            print(f"{row['folder'] or 'Unknown':<20} | {row['count']:<12} | {size_mb:<15.3f}")

def run_query(query):
    print(f"Executing Query: {query}\n")
    with get_connection() as conn:
        try:
            cursor = conn.cursor()
            cursor.execute(query)
            
            if cursor.description:
                columns = [col[0] for col in cursor.description]
                rows = cursor.fetchall()
                
                if not rows:
                    print("No rows returned.")
                    return
                
                # Format headers and rows
                col_widths = [len(col) for col in columns]
                for row in rows:
                    for idx, val in enumerate(row):
                        val_str = str(val) if val is not None else "NULL"
                        col_widths[idx] = max(col_widths[idx], len(val_str))
                
                # Print Header
                header_line = " | ".join(f"{col:<{col_widths[i]}}" for i, col in enumerate(columns))
                print(header_line)
                print("-" * len(header_line))
                
                # Print Rows
                for row in rows:
                    row_line = " | ".join(f"{(str(val) if val is not None else 'NULL'):<{col_widths[i]}}" for i, val in enumerate(row))
                    print(row_line)
                print(f"\nTotal rows returned: {len(rows)}")
            else:
                conn.commit()
                print(f"Query completed successfully. Affected rows: {cursor.rowcount}")
        except Exception as e:
            print(f"SQL Error: {e}")

def main():
    parser = argparse.ArgumentParser(description="Yahoo Mail Database Inspector Utility")
    parser.add_argument("query", nargs="?", help="Optional SQL query to execute on the SQLite database.")
    
    args = parser.parse_args()
    
    if args.query:
        run_query(args.query)
    else:
        show_stats()

if __name__ == "__main__":
    main()
