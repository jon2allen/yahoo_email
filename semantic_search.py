import os
import tomllib
import database

# Ensure database tables and columns are initialized
database.init_db()

_CONFIG_CACHE = None
_CHROMA_COLLECTION = None

def load_config(config_path=None):
    global _CONFIG_CACHE
    if config_path is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        config_path = os.path.join(script_dir, "config.toml")
        
    if not os.path.exists(config_path):
        return {
            "general": {"db_file": "yahoo_mail.db"},
            "semantic_search": {
                "enabled": True,
                "model_name": "all-MiniLM-L6-v2",
                "chroma_path": "./chroma_db",
                "auto_index_on_sync": True,
                "top_k_results": 20
            }
        }
    with open(config_path, "rb") as f:
        _CONFIG_CACHE = tomllib.load(f)
    return _CONFIG_CACHE

def is_semantic_search_enabled(config_path=None):
    config = load_config(config_path)
    return config.get("semantic_search", {}).get("enabled", True)

def get_chroma_collection(config_path=None):
    global _CHROMA_COLLECTION
    if _CHROMA_COLLECTION is not None:
        return _CHROMA_COLLECTION
        
    config = load_config(config_path)
    sem_cfg = config.get("semantic_search", {})
    chroma_path = sem_cfg.get("chroma_path", "./chroma_db")
    model_name = sem_cfg.get("model_name", "all-MiniLM-L6-v2")
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    if not os.path.isabs(chroma_path):
        chroma_path = os.path.join(script_dir, chroma_path)
        
    import chromadb
    from chromadb.utils import embedding_functions
    
    # Use smaller model if available for memory efficiency
    ef = embedding_functions.SentenceTransformerEmbeddingFunction(model_name=model_name)
    
    # Configure ChromaDB for better memory management
    client = chromadb.PersistentClient(path=chroma_path)
    collection = client.get_or_create_collection(
        name="emails_vector_index",
        embedding_function=ef,
        metadata={"hnsw:space": "cosine"}
    )
    _CHROMA_COLLECTION = collection
    return _CHROMA_COLLECTION


def clear_chroma_cache():
    """Clear ChromaDB and embedding model from memory"""
    global _CHROMA_COLLECTION
    if _CHROMA_COLLECTION is not None:
        # Force cleanup of resources
        _CHROMA_COLLECTION = None
        import gc
        gc.collect()
        return True
    return False

def index_unvectorized_emails(config_path=None, batch_size=100, max_total=None, progress_callback=None):
    if not is_semantic_search_enabled(config_path):
        return 0, "Semantic search is disabled in config.toml"
        
    collection = get_chroma_collection(config_path)
    total_indexed = 0
    
    # Reduce batch size for better memory management
    effective_batch_size = min(batch_size, 100)
    
    while True:
        limit = effective_batch_size
        if max_total is not None:
            remaining = max_total - total_indexed
            if remaining <= 0:
                break
            limit = min(effective_batch_size, remaining)
            
        unindexed = database.get_unvectorized_emails(limit=limit)
        if not unindexed:
            break
            
        ids = []
        documents = []
        metadatas = []
        uids_to_mark = []
        
        for email in unindexed:
            uid = str(email['uid'])
            subject = email['subject'] or ""
            sender = email['sender'] or ""
            date_str = email['date'] or ""
            folder = email['folder'] or ""
            body = (email['body_text'] or "")[:1500] # Reduce body length cap
            
            # More compact document format
            doc_text = f"{subject} {sender} {date_str} {body}"
            
            ids.append(uid)
            documents.append(doc_text)
            metadatas.append({
                "uid": email['uid'],
                "folder": folder,
                "sender": sender,
                "subject": subject,
                "date": date_str
            })
            uids_to_mark.append(email['uid'])
            
            # Process in smaller chunks to control memory
            if len(ids) >= 50:
                collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
                database.mark_emails_vector_indexed(uids_to_mark)
                total_indexed += len(uids_to_mark)
                ids = []
                documents = []
                metadatas = []
                uids_to_mark = []
        
        # Process remaining items in current batch
        if ids:
            collection.upsert(ids=ids, documents=documents, metadatas=metadatas)
            database.mark_emails_vector_indexed(uids_to_mark)
            total_indexed += len(uids_to_mark)
        
        if progress_callback:
            progress_callback(total_indexed, len(unindexed))
        
        # If we asked for max batch_size and got less, no more unindexed left
        if len(unindexed) < limit or max_total is not None and total_indexed >= max_total:
            break
            
    if total_indexed == 0:
        return 0, "All emails are already vector indexed"
    return total_indexed, f"Successfully indexed {total_indexed} email(s)"

def semantic_search_emails(query_text, folder=None, top_k=None, config_path=None):
    config = load_config(config_path)
    if not is_semantic_search_enabled(config_path):
        return False, "Semantic search is disabled in config.toml", []
        
    if top_k is None:
        top_k = config.get("semantic_search", {}).get("top_k_results", 20)
    top_k = max(1, int(top_k))
        
    collection = get_chroma_collection(config_path)
    
    where_clause = None
    if folder:
        where_clause = {"folder": folder}
        
    results = collection.query(
        query_texts=[query_text],
        n_results=top_k,
        where=where_clause
    )
    
    if not results or not results.get("ids") or not results["ids"][0]:
        return True, "No matches found", []
        
    matched_uids = results["ids"][0]
    distances = results["distances"][0] if "distances" in results and results["distances"] else [0.0]*len(matched_uids)
    metadatas = results["metadatas"][0] if "metadatas" in results and results["metadatas"] else [{}]*len(matched_uids)
    documents = results["documents"][0] if "documents" in results and results["documents"] else [""]*len(matched_uids)
    
    hits = []
    for uid_str, dist, meta, doc in zip(matched_uids, distances, metadatas, documents):
        similarity_score = round(1.0 - dist, 4) # Cosine similarity = 1 - cosine distance
        hits.append({
            "uid": int(uid_str),
            "score": similarity_score,
            "distance": round(dist, 4),
            "subject": meta.get("subject", ""),
            "sender": meta.get("sender", ""),
            "date": meta.get("date", ""),
            "folder": meta.get("folder", ""),
            "document": doc
        })
        
    return True, f"Found {len(hits)} semantic match(es)", hits
