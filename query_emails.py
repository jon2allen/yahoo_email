#!/usr/bin/env python3
import sys
import os
import argparse
import database
import semantic_search

class CustomHelpArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(f"Error: {message}\n\n")
        self.print_help()
        sys.exit(2)

def main():
    # Handle -help flag manually if passed
    if "-help" in sys.argv:
        sys.argv = [arg if arg != "-help" else "--help" for arg in sys.argv]

    parser = CustomHelpArgumentParser(
        description="Query Yahoo Email Archive using Semantic Vector Search or Keyword Search.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  python query_emails.py -help
  python query_emails.py "flight confirmation for summer vacation"
  python query_emails.py --semantic "tax documents" --folder INBOX --limit 10
  python query_emails.py --keyword "invoice" --folder Sent
  python query_emails.py --index-sync
"""
    )
    
    parser.add_argument("query", nargs="?", default="", help="Search query text or keywords")
    parser.add_argument("--semantic", action="store_true", help="Force natural language semantic vector search")
    parser.add_argument("--keyword", action="store_true", help="Force traditional SQL keyword search (LIKE %%word%%)")
    parser.add_argument("--folder", help="Filter search results by folder name (e.g. INBOX, Sent)")
    parser.add_argument("-n", "--limit", type=int, default=20, help="Maximum number of search results to return (default: 20)")
    parser.add_argument("--config", help="Path to custom config.toml file (default: config.toml)")
    parser.add_argument("--index-sync", "--index-all", action="store_true", help="Perform full sync: index all unvectorized emails into ChromaDB vector store")

    args = parser.parse_args()

    # Handle indexing step if requested
    config_path = args.config
    sem_enabled = semantic_search.is_semantic_search_enabled(config_path)

    if args.index_sync:
        print("Starting full vector index synchronization into ChromaDB...")
        def print_progress(total, batch_count):
            print(f" -> Indexed batch of {batch_count} emails. Total indexed so far: {total}")

        count, msg = semantic_search.index_unvectorized_emails(config_path, batch_size=200, progress_callback=print_progress)
        print(f"\nFinal status: {msg}")
        if not args.query:
            return

    if not args.query:
        parser.print_help()
        return

    # Determine search mode
    use_semantic = False
    if args.semantic:
        use_semantic = True
    elif args.keyword:
        use_semantic = False
    else:
        # Default mode based on config setting
        use_semantic = sem_enabled

    print("=" * 70)
    print(f" SEARCH MODE: {'SEMANTIC (VECTOR)' if use_semantic else 'KEYWORD (SQL LIKE)'}")
    print(f" QUERY      : \"{args.query}\"")
    if args.folder:
        print(f" FOLDER     : {args.folder}")
    print("=" * 70)

    if use_semantic:
        if not sem_enabled:
            print("\nWarning: Semantic search is disabled in config.toml. Falling back to keyword search...\n")
            use_semantic = False
        else:
            success, msg, hits = semantic_search.semantic_search_emails(
                query_text=args.query,
                folder=args.folder,
                top_k=args.limit,
                config_path=config_path
            )
            
            if not success:
                print(f"Error: {msg}")
                return
                
            if not hits:
                print("\nNo matching emails found.")
                return

            print(f"\nFound {len(hits)} matching email(s):\n")
            for idx, hit in enumerate(hits, 1):
                score_pct = int(hit['score'] * 100) if hit['score'] <= 1.0 else hit['score']
                print(f"[{idx}] Relevancy: {score_pct}% (Score: {hit['score']}) | UID: {hit['uid']}")
                print(f"    From   : {hit['sender']}")
                print(f"    Subject: {hit['subject']}")
                print(f"    Date   : {hit['date']} | Folder: {hit['folder']}")
                print("-" * 70)
            return

    # Keyword Search Fallback / Explicit Option
    results = database.search_emails(args.query, folder_name=args.folder, limit=args.limit)
    if not results:
        print("\nNo matching emails found.")
        return

    print(f"\nFound {len(results)} matching email(s):\n")
    for idx, email in enumerate(results, 1):
        print(f"[{idx}] UID: {email['uid']} | Folder: {email.get('folder', 'N/A')}")
        print(f"    From   : {email['sender']}")
        print(f"    Subject: {email['subject']}")
        print(f"    Date   : {email['date']}")
        print("-" * 70)

if __name__ == "__main__":
    main()
