# Semantic Search Implementation Overview

This document summarizes the architectural changes and features added to support **Semantic Vector Search** and **Automated Vector Index Sync** in the `yahoo_email` archive.

---

## 1. Overview & Architecture

Semantic search converts email `subject`, `sender`, `date`, and `body_text` into 384-dimensional dense vector embeddings using `sentence-transformers` (`all-MiniLM-L6-v2`) stored in an embedded **ChromaDB** vector database (`./chroma_db`).

This allows querying emails by meaning and concepts (e.g. searching for *"travel flight confirmation"* or *"recipe cooking"*) rather than exact keyword substring matches.

---

## 2. Added & Modified Files

| File | Purpose / Changes |
| :--- | :--- |
| **`config.toml`** | Main configuration file. Controls feature toggle (`enabled = true`), model choice, ChromaDB path, and default result limits. |
| **`semantic_search.py`** | Core vector engine module. Handles ChromaDB persistence, batch indexing of unvectorized emails, vector search queries, and deletion of vector records. |
| **`query_emails.py`** | Standalone CLI query tool supporting `-help`, `--semantic`, `--keyword`, `--folder`, `--limit`, `--config`, and `--index-all` / `--index-sync`. |
| **`database.py`** | Added `vector_indexed` column to `emails` table. Added helper functions `get_unvectorized_emails()`, `mark_emails_vector_indexed()`, and hooked vector deletion into `delete_emails_by_uids()`. |
| **`cron_sync.sh`** | Hourly sync script. Automatically runs `python3 -u ./query_emails.py --index-sync` after IMAP fetch to incrementally index newly arrived emails. |
| **`.gitignore`** | Added `chroma_db/`, `sync.log`, and `*.log` to prevent committing vector binaries and logs. |

---

## 3. Configuration (`config.toml`)

```toml
[general]
db_file = "yahoo_mail.db"

[semantic_search]
enabled = true                  # Set to false to disable vector search & auto-indexing
model_name = "all-MiniLM-L6-v2" # SentenceTransformers model
chroma_path = "./chroma_db"     # Local vector database storage directory
auto_index_on_sync = true       # Auto-index newly fetched emails during hourly sync
top_k_results = 20              # Default number of top semantic matches to return
```

---

## 4. Usage Commands

### View Help & Options
```bash
python3.11 query_emails.py -help
```

### Natural Language Semantic Search
```bash
# General semantic query
python3.11 query_emails.py "recipe cooking"

# Semantic search filtered by folder and limit
python3.11 query_emails.py --semantic "tax documents" --folder INBOX --limit 10
```

### Traditional SQL Keyword Search (Fallback)
```bash
python3.11 query_emails.py --keyword "invoice" --folder Sent
```

### Perform Vector Indexing
```bash
# Incremental or full index sync of unvectorized emails into ChromaDB
python3.11 query_emails.py --index-all
```

---

## 5. Deletion & Incremental Sync Handling

- **Incremental Sync:** When `cron_sync.sh` runs hourly, only new emails (`vector_indexed = 0`) are embedded and upserted into ChromaDB. Emails already in ChromaDB are skipped.
- **Deletion Purge:** When emails are deleted from Yahoo server, `database.delete_emails_by_uids()` purges the vector records from ChromaDB (`collection.delete(ids=[...])`) simultaneously.
