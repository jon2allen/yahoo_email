import imaplib
import smtplib
import email
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime, parseaddr
import hashlib
import mailbox
import os
import tempfile
import re
import time
import logging
import database

class IMAPConnectionManager:
    def __init__(self, credentials_path=None):
        self.credentials_path = credentials_path
        self.mail = None
        self.email_address = None
        self.app_password = None
        self.imap_server = None

    def __enter__(self):
        # Read credentials
        self.email_address, self.app_password, self.imap_server = read_credentials(self.credentials_path)
        if not all([self.email_address, self.app_password, self.imap_server]):
            raise ValueError("Invalid credentials in configuration file.")
        
        IMAP_PORT = 993
        logging.info("Connecting to %s:%s...", self.imap_server, IMAP_PORT)
        self.mail = imaplib.IMAP4_SSL(self.imap_server, IMAP_PORT, timeout=60)
        
        logging.info("Logging in as %s...", self.email_address)
        self.mail.login(self.email_address, self.app_password)
        logging.info("Login successful.")
        
        return self.mail

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.mail:
            try:
                self.mail.logout()
                logging.info("Logged out from IMAP server.")
            except Exception as e:
                logging.error("Error logging out: %s", e)

def read_credentials(file_path=None):
    paths_to_try = []
    if file_path:
        paths_to_try.append(file_path)
    else:
        # 1. Current working directory
        paths_to_try.append("yahoo.txt")
        # 2. Same directory as the script
        script_dir = os.path.dirname(os.path.abspath(__file__))
        paths_to_try.append(os.path.join(script_dir, "yahoo.txt"))
        # 3. Parent directory
        paths_to_try.append(os.path.join(script_dir, "..", "yahoo.txt"))

    for path in paths_to_try:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    lines = [line.strip() for line in f.readlines() if line.strip()]
                    if len(lines) >= 3:
                        return lines[0], lines[1], lines[2]
            except Exception as e:
                logging.error("Error reading credentials at %s: %s", path, e)
    return None, None, None

def read_sync_settings(file_path=None):
    settings = {
        "cache_attachments": True,
        "batch_size": 100,
        "noop": True,
        "allow_send": False,
        "allowed_recipients": set(),
    }
    paths_to_try = []
    if file_path:
        paths_to_try.append(file_path)
    else:
        paths_to_try.append("yahoo.txt")
        script_dir = os.path.dirname(os.path.abspath(__file__))
        paths_to_try.append(os.path.join(script_dir, "yahoo.txt"))
        paths_to_try.append(os.path.join(script_dir, "..", "yahoo.txt"))

    for path in paths_to_try:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    for line in f:
                        s = line.strip()
                        if "=" not in s:
                            continue
                        key, val = s.split("=", 1)
                        key_u = key.strip().upper()
                        val_l = val.strip().lower()
                        if key_u == "CACHE_ATTACHMENTS":
                            settings["cache_attachments"] = val_l in ("1", "true", "yes", "on")
                        elif key_u == "SYNC_BATCH_SIZE":
                            try:
                                settings["batch_size"] = max(1, int(val_l))
                            except ValueError:
                                pass
                        elif key_u == "SYNC_NOOP":
                            settings["noop"] = val_l in ("1", "true", "yes", "on")
                        elif key_u == "ALLOW_SEND":
                            settings["allow_send"] = val_l in ("1", "true", "yes", "on")
                        elif key_u == "ALLOWED_RECIPIENTS":
                            addrs = {parseaddr(a.strip())[1].lower() or a.strip().lower() for a in val.split(",") if a.strip()}
                            settings["allowed_recipients"] = {a for a in addrs if a}
            except Exception:
                pass
            break
    return settings

def is_attachment_caching_enabled(file_path=None):
    return read_sync_settings(file_path)["cache_attachments"]


def _capability_set(mail):
    caps = getattr(mail, 'capabilities', None) or ()
    return {(c.decode('utf-8', errors='ignore') if isinstance(c, bytes) else str(c)).upper() for c in caps}


def get_server_message_limit(mail, default=1000):
    """Return server-advertised MESSAGELIMIT (RFC 9738), or default (1000)."""
    for cap in _capability_set(mail):
        if cap.startswith("MESSAGELIMIT="):
            try:
                return max(1, int(cap.split("=", 1)[1]))
            except ValueError:
                pass
    return default


def _uid_expunge(mail, uids_str):
    """Expunge only specific UIDs via UIDPLUS (RFC 4315), falling back to full EXPUNGE."""
    if "UIDPLUS" in _capability_set(mail):
        try:
            status, _ = mail.uid('expunge', str(uids_str))
            if status == 'OK':
                return
        except Exception:
            pass
    mail.expunge()

def list_folders(mail):
    status, folder_list = mail.list()
    folders = []
    if status == 'OK':
        for f in folder_list:
            decoded = f.decode('utf-8', errors='ignore')
            # Look for folder name at the end
            # e.g., (\HasNoChildren) "/" "Inbox" or (\HasNoChildren) "/" Trash
            match = re.search(r'\((?P<flags>.*?)\)\s+"(?P<delimiter>.*?)"\s+(?P<name>.*)', decoded)
            if match:
                name = match.group('name').strip('"')
                if name.upper() == 'INBOX':
                    name = 'INBOX'
                folders.append(name)
            else:
                match_unquoted = re.search(r'\((?P<flags>.*?)\)\s+(?P<delimiter>\S+)\s+(?P<name>.*)', decoded)
                if match_unquoted:
                    name = match_unquoted.group('name').strip('"')
                    if name.upper() == 'INBOX':
                        name = 'INBOX'
                    folders.append(name)
    return folders

def sync_folder(mail, folder_name, days=None):
    if folder_name.upper() == 'INBOX':
        folder_name = 'INBOX'
        
    logging.info("Starting sync for folder: %s (days=%s)", folder_name, days)
    
    # 1. Select folder and verify status
    status, data = mail.select(folder_name)
    if status != 'OK':
        logging.error("Failed to select folder %s: %s", folder_name, data)
        return False
        
    # Get current UIDVALIDITY from response
    uid_validity = None
    if mail.welcome:
        res, val = mail.response('UIDVALIDITY')
        if res == 'OK' and val and val[0]:
            uid_validity = int(val[0])
            
    if not uid_validity:
        try:
            status_res, status_data = mail.status(folder_name, '(UIDVALIDITY)')
            if status_res == 'OK' and status_data:
                match = re.search(r'UIDVALIDITY (\d+)', status_data[0].decode('utf-8'))
                if match:
                    uid_validity = int(match.group(1))
        except Exception as e:
            logging.warning("Could not retrieve status UIDVALIDITY: %s", e)
            
    if not uid_validity:
        uid_validity = 1
        
    # 2. Check local db UIDVALIDITY
    local_validity = database.get_folder_uid_validity(folder_name)
    if local_validity is None:
        database.upsert_folder(folder_name, uid_validity)
    elif local_validity != uid_validity:
        logging.warning("UIDVALIDITY changed from %s to %s. Invalidation required.", local_validity, uid_validity)
        database.clear_folder_emails(folder_name)
        database.upsert_folder(folder_name, uid_validity)

    # 3. Fetch server UIDs
    if days is not None:
        import datetime
        since_date = datetime.date.today() - datetime.timedelta(days=days)
        date_str = since_date.strftime("%d-%b-%Y") # e.g. "06-Jun-2026"
        status, data = mail.uid('search', None, 'SINCE', date_str)
    else:
        status, data = mail.uid('search', None, 'ALL')
        
    if status != 'OK':
        logging.error("Failed to fetch server UIDs: %s", status)
        return False
        
    server_uids = set()
    if data and data[0]:
        server_uids = {int(x) for x in data[0].split()}

    sync_settings = read_sync_settings()

    # 4. Compare with local UIDs
    if days is not None:
        if server_uids:
            min_server_uid = min(server_uids)
            local_uids = database.get_local_uids_above_uid(folder_name, min_server_uid)
        else:
            local_uids = set()
    else:
        local_uids = database.get_local_uids(folder_name)
    
    deleted_uids = local_uids - server_uids
    new_uids = sorted(list(server_uids - local_uids))

    import datetime
    folder_start = datetime.datetime.now()
    print(f"--- Folder: {folder_name} (started {folder_start.strftime('%Y-%m-%d %H:%M:%S')}) ---")
    print(f"  Server total:  {len(server_uids):,}")
    print(f"  Local cached:  {len(local_uids):,}")
    print(f"  New to fetch:  {len(new_uids):,}")
    print(f"  To remove:     {len(deleted_uids):,}")

    # Clean up deleted UIDs
    if deleted_uids:
        logging.info("Deleting %d removed emails from database", len(deleted_uids))
        database.delete_emails_by_uids(folder_name, deleted_uids)

    # Fetch new UIDs in batches
    if new_uids:
        logging.info("Fetching metadata for %d new emails", len(new_uids))
        msg_limit = get_server_message_limit(mail)
        batch_size = min(sync_settings["batch_size"], msg_limit)
        cache_atts = sync_settings["cache_attachments"]
        use_noop = sync_settings["noop"]
        for i in range(0, len(new_uids), batch_size):
            batch = new_uids[i:i + batch_size]
            fetch_and_save_metadata(mail, folder_name, batch, cache_atts=cache_atts)
            if use_noop:
                mail.noop()

    folder_end = datetime.datetime.now()
    elapsed = (folder_end - folder_start).total_seconds()
    database.update_folder_last_synced(folder_name, folder_end.strftime("%Y-%m-%d %H:%M:%S"))
    print(f"--- Folder: {folder_name} finished {folder_end.strftime('%Y-%m-%d %H:%M:%S')} ({elapsed:.1f}s) ---")
    logging.info("Sync complete for folder: %s", folder_name)
    return True

def decode_mime_header(value, default="N/A"):
    if value is None:
        return default
    try:
        decoded_parts = decode_header(value)
        parts = []
        for part, charset in decoded_parts:
            if isinstance(part, bytes):
                try:
                    parts.append(part.decode(charset or 'utf-8', errors='replace'))
                except (LookupError, UnicodeDecodeError):
                    parts.append(part.decode('utf-8', errors='replace'))
            else:
                parts.append(str(part))
        return "".join(parts).replace('\n', ' ').replace('\r', ' ')
    except Exception:
        return str(value).replace('\n', ' ').replace('\r', ' ')

def _tokenize_sexpr(s):
    tokens = []
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c in ' \t\r\n':
            i += 1
        elif c in '()':
            tokens.append(c)
            i += 1
        elif c == '"':
            j = i + 1
            buf = []
            while j < n:
                if s[j] == '\\' and j + 1 < n:
                    buf.append(s[j + 1])
                    j += 2
                elif s[j] == '"':
                    break
                else:
                    buf.append(s[j])
                    j += 1
            tokens.append(''.join(buf))
            i = j + 1
        else:
            j = i
            while j < n and s[j] not in ' \t\r\n()':
                j += 1
            tok = s[i:j]
            tokens.append(None if tok.upper() == 'NIL' else tok)
            i = j
    return tokens


def _parse_sexpr(tokens, idx=0):
    if idx >= len(tokens) or tokens[idx] != '(':
        return None, idx
    lst = []
    idx += 1
    while idx < len(tokens) and tokens[idx] != ')':
        if tokens[idx] == '(':
            sub, idx = _parse_sexpr(tokens, idx)
            lst.append(sub)
        else:
            lst.append(tokens[idx])
            idx += 1
    return lst, idx + 1


def _extract_attachments_from_bs(node, part_id="1"):
    attachments = []
    if not isinstance(node, list) or not node:
        return attachments

    # Multipart: first element is a list
    if isinstance(node[0], list):
        sub_idx = 1
        for item in node:
            if isinstance(item, list):
                child_id = f"{part_id}.{sub_idx}" if '.' in part_id or part_id != "" else str(sub_idx)
                attachments.extend(_extract_attachments_from_bs(item, child_id))
                sub_idx += 1
            else:
                break
        return attachments

    # Leaf part: [type, subtype, params, id, desc, encoding, size, ...]
    if len(node) >= 7 and isinstance(node[0], str) and isinstance(node[1], str):
        ctype = f"{node[0].lower()}/{node[1].lower()}"
        params = node[2] if isinstance(node[2], list) else []
        try:
            size = int(node[6]) if node[6] is not None else 0
        except (ValueError, TypeError):
            size = 0

        filename = None
        for k in range(0, len(params) - 1, 2):
            if isinstance(params[k], str) and params[k].lower() == 'name' and isinstance(params[k + 1], str):
                filename = params[k + 1]

        # Check disposition (usually index 8 for non-text, 9 for text)
        is_attachment = False
        for disp_idx in (8, 9):
            if disp_idx < len(node) and isinstance(node[disp_idx], list) and node[disp_idx]:
                disp_type = node[disp_idx][0]
                if isinstance(disp_type, str) and disp_type.lower() == 'attachment':
                    is_attachment = True
                if len(node[disp_idx]) > 1 and isinstance(node[disp_idx][1], list):
                    dparams = node[disp_idx][1]
                    for k in range(0, len(dparams) - 1, 2):
                        if isinstance(dparams[k], str) and dparams[k].lower() == 'filename' and isinstance(dparams[k + 1], str):
                            filename = dparams[k + 1]

        if is_attachment or (filename and ctype not in ('text/plain', 'text/html')):
            attachments.append({
                'filename': decode_mime_header(filename, default='unnamed'),
                'content_type': ctype,
                'size': size,
                'part_id': part_id,
            })
    return attachments


def parse_bodystructure(envelope_info):
    try:
        idx = envelope_info.upper().find('BODYSTRUCTURE ')
        if idx == -1:
            return []
        bs_str = envelope_info[idx + len('BODYSTRUCTURE '):]
        tokens = _tokenize_sexpr(bs_str)
        tree, _ = _parse_sexpr(tokens, 0)
        if not tree:
            return []
        if isinstance(tree[0], list):
            attachments = []
            sub_idx = 1
            for item in tree:
                if isinstance(item, list):
                    attachments.extend(_extract_attachments_from_bs(item, str(sub_idx)))
                    sub_idx += 1
                else:
                    break
            return attachments
        return _extract_attachments_from_bs(tree, "1")
    except Exception:
        return []


def _iter_fetch_messages(data):
    """Reassemble imaplib FETCH items per message so BODYSTRUCTURE literals don't split headers."""
    cur_meta_parts = []
    cur_header_bytes = b""
    for item in data:
        if isinstance(item, tuple) and len(item) >= 2:
            desc = item[0].decode('utf-8', errors='ignore')
            lit_b = item[1] if isinstance(item[1], (bytes, bytearray)) else b""
            if re.match(r'^\d+\s+\(', desc) and cur_meta_parts:
                yield "".join(cur_meta_parts), cur_header_bytes
                cur_meta_parts = []
                cur_header_bytes = b""
            if re.search(r'BODY\[HEADER\.FIELDS[^\]]*\]\s*\{\d+\}\s*$', desc, re.IGNORECASE):
                cur_meta_parts.append(desc)
                cur_header_bytes = lit_b
            else:
                stripped = re.sub(r'\{\d+\}\s*$', '', desc)
                escaped = lit_b.decode('utf-8', errors='replace').replace('\\', '\\\\').replace('"', '\\"')
                cur_meta_parts.append(f'{stripped}"{escaped}"')
        elif isinstance(item, (bytes, bytearray)) and cur_meta_parts:
            cur_meta_parts.append(item.decode('utf-8', errors='ignore'))
    if cur_meta_parts:
        yield "".join(cur_meta_parts), cur_header_bytes


def fetch_and_save_metadata(mail, folder_name, uids, cache_atts=None):
    if not uids:
        return
    if folder_name.upper() == 'INBOX':
        folder_name = 'INBOX'
        
    uids_str = ','.join(str(u) for u in uids)
    if cache_atts is None:
        cache_atts = is_attachment_caching_enabled()
    fetch_items = (
        '(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID)] RFC822.SIZE FLAGS BODYSTRUCTURE)'
        if cache_atts
        else '(BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE MESSAGE-ID)] RFC822.SIZE FLAGS)'
    )
    status, data = mail.uid('fetch', uids_str, fetch_items)
    if status != 'OK' or not data:
        logging.error("Failed fetching metadata for UIDs: %s", uids_str)
        return

    emails_to_insert = []
    attachments_to_insert = []
    
    for envelope_info, header_bytes in _iter_fetch_messages(data):
        uid_match = re.search(r'UID (\d+)', envelope_info)
        size_match = re.search(r'RFC822\.SIZE (\d+)', envelope_info)
        seen = 1 if '\\Seen' in envelope_info else 0
        
        if uid_match:
            uid = int(uid_match.group(1))
            size = int(size_match.group(1)) if size_match else 0
            
            msg = email.message_from_bytes(header_bytes)
            
            sender = decode_mime_header(msg.get("From"), default="N/A")
            recipient = decode_mime_header(msg.get("To"), default="") or None
            subject = decode_mime_header(msg.get("Subject"), default="N/A")
            
            raw_date = msg.get("Date")
            send_date = str(raw_date) if raw_date is not None else "N/A"
            try:
                dt = parsedate_to_datetime(send_date)
                send_date = dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
                
            raw_msg_id = msg.get("Message-ID")
            msg_id = str(raw_msg_id) if raw_msg_id is not None else ""

            bs_attachments = parse_bodystructure(envelope_info) if cache_atts else []
            for att in bs_attachments:
                attachments_to_insert.append({
                    'email_uid': uid,
                    'folder': folder_name,
                    'sender': sender,
                    'filename': att['filename'],
                    'content_type': att['content_type'],
                    'size': att['size'],
                    'part_id': att['part_id'],
                })

            emails_to_insert.append({
                'uid': uid,
                'message_id': msg_id,
                'folder': folder_name,
                'sender': sender,
                'recipient': recipient,
                'subject': subject,
                'date': send_date,
                'size': size,
                'seen': seen,
                'has_attachments': 1 if bs_attachments else 0,
                'attachment_count': len(bs_attachments),
            })

    database.save_sync_batch(emails_to_insert, attachments_to_insert)

def parse_body(msg):
    body_text = ""
    body_html = ""
    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            content_disposition = str(part.get("Content-Disposition"))
            if "attachment" not in content_disposition:
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or 'utf-8'
                    try:
                        decoded = payload.decode(charset, errors='replace')
                    except Exception:
                        decoded = payload.decode('utf-8', errors='replace')
                    if content_type == "text/plain":
                        body_text += decoded
                    elif content_type == "text/html":
                        body_html += decoded
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or 'utf-8'
            try:
                body_text = payload.decode(charset, errors='replace')
            except Exception:
                body_text = payload.decode('utf-8', errors='replace')
            if msg.get_content_type() == "text/html":
                body_html = body_text
    return body_text, body_html

def get_default_attachment_dir():
    """Return ~/Downloads/yahoo_attachments if writable, else a temp directory."""
    downloads = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.path.isdir(downloads) and os.access(downloads, os.W_OK):
        return os.path.join(downloads, "yahoo_attachments")
    return os.path.join(tempfile.gettempdir(), "yahoo_attachments")


def fetch_email_attachments(mail, folder_name, uid, output_dir=None):
    """Fetch an email from IMAP and save its attachments to output_dir (or default)."""
    if folder_name.upper() == 'INBOX':
        folder_name = 'INBOX'
    target_dir = os.path.expanduser(output_dir) if output_dir else get_default_attachment_dir()

    status, _ = mail.select(folder_name)
    if status != 'OK':
        return []

    status, data = mail.uid('fetch', str(uid), '(RFC822)')
    if status != 'OK' or not data:
        return []

    for response_part in data:
        if isinstance(response_part, tuple) and len(response_part) >= 2:
            msg = email.message_from_bytes(response_part[1])
            saved = extract_attachments_from_message(
                msg, uid, folder_name, msg.get("From", "unknown"), target_dir
            )
            for att in saved:
                att["filepath"] = os.path.abspath(os.path.join(target_dir, att["filepath"]))
            return saved
    return []


def fetch_full_email(mail, folder_name, uid):
    if folder_name.upper() == 'INBOX':
        folder_name = 'INBOX'
        
    status, _ = mail.select(folder_name)
    if status != 'OK':
        return None
        
    status, data = mail.uid('fetch', str(uid), '(RFC822)')
    if status != 'OK' or not data:
        return None
        
    for response_part in data:
        if isinstance(response_part, tuple) and len(response_part) >= 2:
            raw_msg = response_part[1]
            msg = email.message_from_bytes(raw_msg)
            body_text, body_html = parse_body(msg)
            
            # Cache locally
            database.update_email_body(uid, body_text, body_html, folder=folder_name)
            return body_text, body_html
    return None

def mark_email_seen(mail, folder_name, uid, seen=True):
    if folder_name.upper() == 'INBOX':
        folder_name = 'INBOX'
        
    status, _ = mail.select(folder_name)
    if status != 'OK':
        return False
        
    flag_action = '+FLAGS' if seen else '-FLAGS'
    status, data = mail.uid('store', str(uid), flag_action, '\\Seen')
    if status == 'OK':
        database.update_email_seen(uid, seen, folder=folder_name)
        return True
    _set_last_error(f"store flags failed: {status} {data}")
    return False

_last_error_local = None

def _set_last_error(msg):
    global _last_error_local
    _last_error_local = msg

def get_last_error():
    return _last_error_local

def move_email(mail, source_folder, uid, destination_folder):
    if source_folder.upper() == 'INBOX':
        source_folder = 'INBOX'
    if destination_folder.upper() == 'INBOX':
        destination_folder = 'INBOX'
        
    _set_last_error(None)
    status, data = mail.select(source_folder)
    if status != 'OK':
        _set_last_error(f"select('{source_folder}') failed: {status} {data}")
        return False
        
    # Try using modern MOVE command
    try:
        status, data = mail.uid('move', str(uid), destination_folder)
        if status == 'OK':
            database.delete_emails_by_uids(source_folder, [uid])
            return True
    except Exception:
        pass
        
    status, data = mail.uid('copy', str(uid), destination_folder)
    if status == 'OK':
        mail.uid('store', str(uid), '+FLAGS', '\\Deleted')
        _uid_expunge(mail, str(uid))
        database.delete_emails_by_uids(source_folder, [uid])
        return True
    _set_last_error(f"copy to '{destination_folder}' failed: {status} {data}")
    return False

def move_emails_batch(mail, source_folder, uids, destination_folder):
    if not uids:
        return True
    if source_folder.upper() == 'INBOX':
        source_folder = 'INBOX'
    if destination_folder.upper() == 'INBOX':
        destination_folder = 'INBOX'

    _set_last_error(None)
    status, data = mail.select(source_folder)
    if status != 'OK':
        _set_last_error(f"select('{source_folder}') failed: {status} {data}")
        return False

    msg_limit = get_server_message_limit(mail)
    uid_list = list(uids)
    for idx in range(0, len(uid_list), msg_limit):
        sub_uids = uid_list[idx:idx + msg_limit]
        uids_str = ','.join(str(u) for u in sub_uids)
        moved_sub = False
        try:
            status, data = mail.uid('move', uids_str, destination_folder)
            if status == 'OK':
                database.delete_emails_by_uids(source_folder, sub_uids)
                moved_sub = True
        except Exception:
            pass

        if not moved_sub:
            status, data = mail.uid('copy', uids_str, destination_folder)
            if status == 'OK':
                mail.uid('store', uids_str, '+FLAGS', '\\Deleted')
                _uid_expunge(mail, uids_str)
                database.delete_emails_by_uids(source_folder, sub_uids)
            else:
                _set_last_error(f"batch copy to '{destination_folder}' failed: {status} {data}")
                return False
    return True

def delete_email(mail, folder_name, uid):
    if folder_name.upper() == 'INBOX':
        folder_name = 'INBOX'
        
    folders = list_folders(mail)
    trash_folder = None
    for f in folders:
        if f.lower() in ['trash', 'deleted', 'deleted items', 'bin']:
            trash_folder = f
            break
            
    if trash_folder and folder_name != trash_folder:
        return move_email(mail, folder_name, uid, trash_folder)
    else:
        status, data = mail.select(folder_name)
        if status == 'OK':
            mail.uid('store', str(uid), '+FLAGS', '\\Deleted')
            _uid_expunge(mail, str(uid))
            with database.get_connection() as conn:
                conn.execute("DELETE FROM attachments WHERE folder = ? AND email_uid = ? AND filepath IS NULL", (folder_name, uid))
                conn.execute("DELETE FROM emails WHERE folder = ? AND uid = ?", (folder_name, uid))
                conn.commit()
            return True
        _set_last_error(f"select('{folder_name}') failed: {status} {data}")
    return False

def sanitize_filename(filename):
    if not filename:
        return "unnamed_file"
    try:
        decoded_parts = decode_header(filename)
        filename_parts = []
        for part, charset in decoded_parts:
            if isinstance(part, bytes):
                filename_parts.append(part.decode(charset if charset else 'utf-8', errors='replace'))
            else:
                filename_parts.append(part)
        filename = "".join(filename_parts)
    except Exception:
        pass
    filename = os.path.basename(filename)
    filename = re.sub(r'[^\w\-\.]', '_', filename).rstrip(' .')
    if not filename:
        return "unnamed_file"
    stem = os.path.splitext(filename)[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} or re.fullmatch(r"(COM|LPT)[1-9]", stem):
        filename = f"_{filename}"
    return filename
    filename = re.sub(r'[^a-zA-Z0-9_\-\.]', '_', filename)
    return filename

def sanitize_dir_name(name):
    if not name:
        return "unknown"
    email_match = re.search(r'<([^>]+)>', name)
    if email_match:
        name = email_match.group(1)
    name = re.sub(r'[^a-zA-Z0-9_\-\.\@]', '_', name)
    return name

def extract_attachments_from_message(msg, email_uid, folder, sender, output_base_dir):
    attachments = []
    
    # Calculate the subdirectory path: output_base_dir / folder / sender
    safe_folder = sanitize_dir_name(folder)
    safe_sender = sanitize_dir_name(sender)
    target_dir = os.path.join(output_base_dir, safe_folder, safe_sender)
    
    def process_part(part):
        content_type = part.get_content_type()
        content_disposition = str(part.get("Content-Disposition"))
        filename = part.get_filename()
        
        is_image = content_type.startswith('image/')
        is_attachment = "attachment" in content_disposition or filename is not None
        
        if is_image or is_attachment:
            payload = part.get_payload(decode=True)
            if payload:
                if not filename:
                    filename = part.get_param('name')
                if not filename:
                    ext = content_type.split('/')[-1] if '/' in content_type else 'bin'
                    ext = ext.split(';')[0].strip()
                    filename = f"image_{part.get_content_id() or 'unknown'}.{ext}"
                
                filename = sanitize_filename(filename)
                os.makedirs(target_dir, exist_ok=True)
                
                # Prefix with email_uid to prevent name collisions
                safe_name = f"{email_uid}_{filename}"
                filepath = os.path.join(target_dir, safe_name)
                
                with open(filepath, 'wb') as f:
                    f.write(payload)
                
                # Compute relative path from the output_base_dir for storage in DB
                relative_filepath = os.path.relpath(filepath, output_base_dir)
                
                attachments.append({
                    'filename': filename,
                    'content_type': content_type,
                    'filepath': relative_filepath,
                    'size': len(payload)
                })

    if msg.is_multipart():
        for part in msg.walk():
            process_part(part)
    else:
        process_part(msg)
        
    return attachments


def _message_dedup_key(msg, raw_bytes=None):
    mid = msg.get("Message-ID")
    if mid and str(mid).strip():
        return str(mid).strip()
    h = hashlib.sha256()
    for hdr in ("From", "To", "Cc", "Date", "Subject"):
        val = str(msg.get(hdr) or "").strip()
        h.update(f"{hdr}:{val}\n".encode("utf-8", errors="replace"))
    if msg.is_multipart():
        for part in msg.walk():
            if not part.is_multipart():
                payload = part.get_payload(decode=True) or b""
                h.update(payload.replace(b"\r\n", b"\n").rstrip(b"\n"))
    else:
        payload = msg.get_payload(decode=True) or b""
        h.update(payload.replace(b"\r\n", b"\n").rstrip(b"\n"))
    return f"sha256:{h.hexdigest()}"


def scan_mbox_message_ids(output_path):
    """Scan an existing .mbox file and return its set of deduplication keys."""
    if not os.path.exists(output_path):
        return set()
    mbox = mailbox.mbox(output_path, create=False)
    try:
        return {_message_dedup_key(msg) for msg in mbox}
    finally:
        mbox.close()


def _move_uids_to_trash_server_only(mail, source_folder, uids, trash_folder):
    """Move UIDs to Trash on the IMAP server without overwriting Trash rows in SQLite."""
    if not uids or not trash_folder or source_folder == trash_folder:
        return False
    status, data = mail.select(source_folder)
    if status != 'OK':
        _set_last_error(f"select('{source_folder}') failed: {status} {data}")
        return False

    uids_str = ','.join(str(u) for u in uids)
    try:
        status, data = mail.uid('move', uids_str, trash_folder)
        if status == 'OK':
            return True
    except Exception:
        pass

    status, data = mail.uid('copy', uids_str, trash_folder)
    if status == 'OK':
        mail.uid('store', uids_str, '+FLAGS', '\\Deleted')
        mail.expunge()
        return True
    _set_last_error(f"move/copy to Trash '{trash_folder}' failed: {status} {data}")
    return False


def export_to_mbox(
    mail,
    uids_by_folder,
    output_path,
    batch_size=25,
    delete_after=False,
    known_msg_ids=None,
    archive_label=None,
    verify_folder=None,
    return_ids=False,
    progress_cb=None,
    cancel_check=None,
):
    """Export emails to a standard mbox file in batches, resuming via Message-ID/SHA-256 dedup."""
    if verify_folder:
        vf = 'INBOX' if verify_folder.upper() == 'INBOX' else verify_folder
        v_status, v_data = mail.select(vf)
        if v_status != 'OK':
            raise LookupError(f"Folder '{vf}' does not exist on Yahoo Mail server ({v_status}: {v_data}).")

    parent_dir = os.path.dirname(os.path.abspath(output_path))
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    mbox = mailbox.mbox(output_path)
    mbox.lock()
    exported_count = 0
    skipped_count = 0
    label = archive_label or os.path.splitext(os.path.basename(output_path))[0] or "mbox"

    try:
        if known_msg_ids is not None:
            existing_msg_ids = set(known_msg_ids)
        else:
            existing_msg_ids = set()
            for msg in mbox:
                existing_msg_ids.add(_message_dedup_key(msg))

        trash_folder = None
        if delete_after:
            for f in list_folders(mail):
                if f.lower() in ('trash', 'deleted', 'deleted items', 'bin'):
                    trash_folder = f
                    break

        msg_limit = get_server_message_limit(mail)
        batch_size = min(max(1, batch_size), msg_limit)
        for folder_name, uids in uids_by_folder.items():
            if not uids:
                continue
            target_folder = 'INBOX' if folder_name.upper() == 'INBOX' else folder_name
            # Pre-filter UIDs whose Message-ID is already in the mbox so we don't re-fetch them from IMAP
            if existing_msg_ids:
                with database.get_connection() as conn:
                    uid_to_mid = {}
                    for k in range(0, len(uids), 999):
                        chunk = uids[k:k + 999]
                        ph = ','.join('?' for _ in chunk)
                        for row in conn.execute(
                            f"SELECT uid, message_id FROM emails WHERE folder = ? AND uid IN ({ph})",
                            [target_folder] + chunk,
                        ):
                            if row['message_id']:
                                uid_to_mid[row['uid']] = row['message_id'].strip()
                    filtered_uids = [u for u in uids if uid_to_mid.get(u) not in existing_msg_ids]
                    pre_skipped = len(uids) - len(filtered_uids)
                    if pre_skipped:
                        skipped_count += pre_skipped
                        if progress_cb:
                            progress_cb(processed_delta=pre_skipped, exported_delta=0, skipped_delta=pre_skipped, folder_name=target_folder)
                    uids = filtered_uids
                    if not uids:
                        continue

            status, s_data = mail.select(target_folder)
            if status != 'OK':
                if verify_folder and target_folder == ('INBOX' if verify_folder.upper() == 'INBOX' else verify_folder):
                    raise LookupError(f"Folder '{target_folder}' does not exist on Yahoo Mail server ({status}: {s_data}).")
                logging.error("Failed to select folder %s for mbox export", target_folder)
                continue

            for i in range(0, len(uids), batch_size):
                if cancel_check and cancel_check():
                    mbox.flush()
                    break

                batch = uids[i:i + batch_size]
                uids_str = ','.join(str(u) for u in batch)
                status, data = mail.uid('fetch', uids_str, '(RFC822 FLAGS)')
                if status != 'OK' or not data:
                    raise imaplib.IMAP4.abort(f"IMAP fetch failed for batch in {target_folder}: {status}")
                tuples_in_resp = sum(1 for x in data if isinstance(x, tuple) and len(x) >= 2)

                batch_exported_uids = []
                batch_new = 0
                batch_skipped = 0
                for response_part in data:
                    if isinstance(response_part, tuple) and len(response_part) >= 2:
                        envelope_info = response_part[0].decode('utf-8', errors='ignore')
                        raw_bytes = response_part[1]
                        uid_match = re.search(r'UID (\d+)', envelope_info)
                        uid = int(uid_match.group(1)) if uid_match else None

                        mbox_msg = mailbox.mboxMessage(raw_bytes)
                        from_addr = parseaddr(str(mbox_msg.get("From") or ""))[1] or "MAILER-DAEMON"
                        date_hdr = mbox_msg.get("Date")
                        if date_hdr:
                            try:
                                dt = parsedate_to_datetime(str(date_hdr))
                                mbox_msg.set_from(from_addr, dt.timetuple())
                            except Exception:
                                mbox_msg.set_from(from_addr, time.gmtime())
                        else:
                            mbox_msg.set_from(from_addr, time.gmtime())
                        dedup_key = _message_dedup_key(mbox_msg, raw_bytes=raw_bytes)
                        if dedup_key in existing_msg_ids:
                            skipped_count += 1
                            batch_skipped += 1
                            if uid is not None:
                                batch_exported_uids.append(uid)
                            continue

                        if '\\Seen' in envelope_info:
                            mbox_msg.add_flag('RO')
                        mbox.add(mbox_msg)
                        existing_msg_ids.add(dedup_key)
                        exported_count += 1
                        batch_new += 1
                        if uid is not None:
                            batch_exported_uids.append(uid)

                mbox.flush()
                if getattr(mbox, '_file', None) and not mbox._file.closed:
                    try:
                        os.fsync(mbox._file.fileno())
                    except OSError:
                        pass

                if delete_after and batch_exported_uids and trash_folder and target_folder != trash_folder:
                    # Pre-delete safety gate: ensure mbox exists and is non-empty on disk
                    if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                        if _move_uids_to_trash_server_only(mail, target_folder, batch_exported_uids, trash_folder):
                            database.mark_emails_archived(target_folder, batch_exported_uids, label)
                        mail.select(target_folder)

                if progress_cb:
                    progress_cb(
                        processed_delta=batch_new + batch_skipped,
                        exported_delta=batch_new,
                        skipped_delta=batch_skipped,
                        folder_name=target_folder,
                    )
                if tuples_in_resp < len(batch):
                    raise imaplib.IMAP4.abort(
                        f"Yahoo throttled RFC822 fetch in {target_folder} ({tuples_in_resp}/{len(batch)} returned); reconnecting..."
                    )
                mail.noop()

            if cancel_check and cancel_check():
                break
    finally:
        mbox.unlock()
        mbox.close()

    if return_ids:
        return exported_count, skipped_count, existing_msg_ids
    return exported_count, skipped_count


def import_from_mbox(mail, input_path, target_folder):
    """Import messages from a standard mbox file into a Yahoo Mail folder."""
    if target_folder.upper() == 'INBOX':
        target_folder = 'INBOX'

    status, _ = mail.select(target_folder)
    if status != 'OK':
        c_status, c_data = mail.create(target_folder)
        if c_status != 'OK':
            raise RuntimeError(f"Failed to create folder '{target_folder}': {c_data}")

    mbox = mailbox.mbox(input_path, create=False)
    imported = 0
    try:
        for idx, msg in enumerate(mbox, 1):
            raw_bytes = msg.as_bytes()
            flags = '\\Seen' if ('R' in msg.get_flags() or 'O' in msg.get_flags()) else ''
            date_param = imaplib.Time2Internaldate(time.time())
            date_hdr = msg.get("Date")
            if date_hdr:
                try:
                    dt = parsedate_to_datetime(str(date_hdr))
                    date_param = imaplib.Time2Internaldate(dt.timetuple())
                except Exception:
                    pass

            status, data = mail.append(target_folder, flags, date_param, raw_bytes)
            if status != 'OK':
                raise RuntimeError(f"IMAP APPEND failed at message {idx}: {status} {data}")
            imported += 1
            if imported % 25 == 0:
                mail.noop()
    finally:
        mbox.close()

    return imported


def bulk_move_emails(mail, source_folder, uids, destination_folder, batch_size=100):
    """Move a list of UIDs from source_folder to destination_folder in IMAP batches."""
    if source_folder.upper() == 'INBOX':
        source_folder = 'INBOX'
    if destination_folder.upper() == 'INBOX':
        destination_folder = 'INBOX'

    status, _ = mail.select(source_folder)
    if status != 'OK':
        return 0

    moved = 0
    batch_size = min(max(1, batch_size), get_server_message_limit(mail))
    uid_list = [str(u) for u in uids]
    for i in range(0, len(uid_list), batch_size):
        chunk = uid_list[i:i + batch_size]
        uid_set = ','.join(chunk)
        status, _ = mail.uid('move', uid_set, destination_folder)
        if status == 'OK':
            database.delete_emails_by_uids(source_folder, [int(u) for u in chunk])
            moved += len(chunk)
            print(f"  Moved {moved}/{len(uid_list)}...")
        else:
            logging.error("Bulk move failed on batch starting at %d: %s", i, status)
    return moved


def create_folder(mail, folder_name):
    """Create a new IMAP folder on the server."""
    status, data = mail.create(folder_name)
    if status == 'OK':
        return True, f"Created folder '{folder_name}'."
    return False, f"Failed to create folder '{folder_name}': {data}"


def rename_folder(mail, old_name, new_name):
    """Rename an existing IMAP folder on the server."""
    status, data = mail.rename(old_name, new_name)
    if status == 'OK':
        return True, f"Renamed folder '{old_name}' to '{new_name}'."
    return False, f"Failed to rename folder '{old_name}' to '{new_name}': {data}"


def delete_folder(mail, folder_name):
    """Delete an IMAP folder on the server only if it is empty."""
    status, data = mail.select(folder_name, readonly=True)
    if status != 'OK':
        return False, f"Failed to select folder '{folder_name}': {data}"
    try:
        msg_count = int(data[0]) if data and data[0] is not None else 0
    except (ValueError, TypeError):
        msg_count = 0
    mail.close()
    if msg_count > 0:
        return False, f"Cannot delete folder '{folder_name}': folder is not empty ({msg_count} messages)."
    status, data = mail.delete(folder_name)
    if status == 'OK':
        return True, f"Deleted folder '{folder_name}'."
    return False, f"Failed to delete folder '{folder_name}': {data}"


def build_email_message(from_addr, to_addr, subject, body_text, cc=None, body_format="plain"):
    fmt = (body_format or "plain").strip().lower()
    if fmt not in {"plain", "markdown", "html"}:
        raise ValueError(f"Unsupported body_format '{body_format}'. Must be 'plain', 'markdown', or 'html'.")

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_addr
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject

    if fmt == "plain":
        msg.set_content(body_text)
    elif fmt == "markdown":
        import markdown as md_lib
        msg.set_content(body_text)
        html_body = md_lib.markdown(body_text, extensions=["extra", "nl2br"])
        msg.add_alternative(html_body, subtype="html")
    else:  # html
        plain_fallback = re.sub(r"<[^>]+>", "", body_text or "")
        msg.set_content(plain_fallback)
        msg.add_alternative(body_text, subtype="html")
    return msg


def save_draft(mail, to_addr, subject, body_text, cc=None, credentials_path=None, body_format="plain"):
    """Save an email as a draft in Yahoo's Draft/Drafts folder via IMAP APPEND."""
    from_addr, _, _ = read_credentials(credentials_path)
    msg = build_email_message(
        from_addr or "me@yahoo.com", to_addr, subject, body_text, cc=cc, body_format=body_format
    )
    raw_bytes = msg.as_bytes()
    date_param = imaplib.Time2Internaldate(time.time())

    for folder_candidate in ("Draft", "Drafts"):
        status, _ = mail.select(folder_candidate)
        if status == 'OK':
            a_status, a_data = mail.append(folder_candidate, '\\Draft', date_param, raw_bytes)
            if a_status == 'OK':
                return True, f"Saved draft to '{folder_candidate}' (To: {to_addr}, Subject: {subject})."
            return False, f"Failed to append draft to '{folder_candidate}': {a_data}"
    return False, "Could not find 'Draft' or 'Drafts' folder on server."


def send_smtp_email(to_addr, subject, body_text, cc=None, credentials_path=None, body_format="plain"):
    """Send an email via Yahoo SMTP SSL (smtp.mail.yahoo.com:465)."""
    from_addr, app_password, _ = read_credentials(credentials_path)
    if not from_addr or not app_password:
        raise ValueError("Missing Yahoo credentials in yahoo.txt.")
    msg = build_email_message(from_addr, to_addr, subject, body_text, cc=cc, body_format=body_format)
    with smtplib.SMTP_SSL("smtp.mail.yahoo.com", 465, timeout=30) as smtp:
        smtp.login(from_addr, app_password)
        smtp.send_message(msg)
    return f"Sent email to {to_addr} (Subject: {subject})."
