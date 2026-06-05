import imaplib
import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import ssl
import re
import argparse
import os
import csv
import logging
import time

# To save progress and restart
PROGRESS_FILE = 'last_email_id.txt'
RESTART_CSV_FILE = 'yahoo_inbox_restart.csv'

def read_credentials(file_path="yahoo.txt"):
    """
    Reads email address, app password, and IMAP server from a specified file.
    The file should have the email on the first line, app password on the second,
    and IMAP server address on the third.

    Args:
        file_path (str): The path to the credentials file.

    Returns:
        tuple: (email_address, app_password, imap_server) or (None, None, None) if an error occurs.
    """
    if not os.path.exists(file_path):
        logging.error("Credentials file '%s' not found.", file_path)
        print("Please create a file named 'yahoo.txt' with your Yahoo email on line 1, App Password on line 2, and IMAP server on line 3.")
        return None, None, None
    
    try:
        with open(file_path, 'r') as f:
            lines = f.readlines()
            if len(lines) < 3:
                logging.error("Credentials file '%s' must contain at least three lines.", file_path)
                return None, None, None
            email_address = lines[0].strip()
            app_password = lines[1].strip()
            imap_server = lines[2].strip()
            return email_address, app_password, imap_server
    except Exception as e:
        logging.error("Error reading credentials file '%s': %s", file_path, e)
        return None, None, None

def save_progress(email_id):
    """Saves the last processed email ID to a file."""
    try:
        with open(PROGRESS_FILE, 'w') as f:
            f.write(str(email_id))
        logging.info("Progress saved: last email ID was %s", email_id)
    except Exception as e:
        logging.error("Failed to save progress: %s", e)

def load_progress():
    """Loads the last processed email ID from a file."""
    try:
        if os.path.exists(PROGRESS_FILE):
            with open(PROGRESS_FILE, 'r') as f:
                return f.read().strip()
    except Exception as e:
        logging.error("Failed to load progress: %s", e)
    return None

def get_yahoo_inbox_details(imap_server, email_address, app_password, num_emails_to_fetch, csv_writer=None, restart=False, email_range=None):
    """
    Connects to an IMAP server, logs in, and retrieves details (sender, subject, size, date)
    for a specified number of recent messages in the inbox.
    If a csv_writer is provided, it will write each email's details to the CSV file.

    Args:
        imap_server (str): The IMAP server address.
        email_address (str): Your Yahoo email address.
        app_password (str): The app password generated from your Yahoo account security.
        num_emails_to_fetch (int): The number of recent emails to fetch details for.
        csv_writer (csv.DictWriter, optional): An initialized DictWriter object to write to a CSV file.
        restart (bool): If True, attempts to restart from a previous session.
        email_range (tuple, optional): A tuple of (start, end) email numbers to fetch.

    Returns:
        bool: True on success, False on failure.
    """
    IMAP_PORT = 993
    mail = None

    try:
        logging.info("Connecting to IMAP server: %s:%s...", imap_server, IMAP_PORT)
        mail = imaplib.IMAP4_SSL(imap_server, IMAP_PORT)
        logging.info("Connection successful.")

        logging.info("Logging in as %s...", email_address)
        mail.login(email_address, app_password)
        logging.info("Login successful.")

        logging.info("Selecting INBOX...")
        status, messages_count = mail.select('INBOX')

        if status == 'OK':
            total_messages = int(messages_count[0])
            logging.info("Successfully selected INBOX. Total messages: %d", total_messages)

            # Use "1:N" to get the email IDs in order from oldest to newest.
            # This is the key change to support range correctly.
            status, data = mail.search(None, '1:' + str(total_messages))
            if status != 'OK':
                logging.error("Error searching for messages: %s", status)
                return False

            email_ids = data[0].split()
            
            start_index = 0
            num_to_fetch = num_emails_to_fetch
            
            if email_range:
                start_range, end_range = email_range
                # Adjusting to 0-based index. IMAP emails are 1-based.
                start_index = start_range - 1
                end_index = end_range
                
                # Check for invalid range
                if start_index < 0 or end_index > len(email_ids):
                    logging.error("Invalid range specified. The range must be within 1 and %d.", len(email_ids))
                    return False
                
                email_ids_to_process = email_ids[start_index:end_index]
                logging.info("Fetching details for emails in range %d to %d...", start_range, end_range)
                num_to_fetch = len(email_ids_to_process)
            elif restart:
                last_id = load_progress()
                if last_id:
                    try:
                        # Find the index of the last processed email ID
                        start_index = email_ids.index(last_id.encode()) + 1
                        logging.info("Restarting from last email ID: %s", last_id)
                    except ValueError:
                        logging.warning("Last email ID not found, starting from the beginning.")
                
                num_to_fetch = min(num_emails_to_fetch, len(email_ids) - start_index)
                email_ids_to_process = email_ids[start_index:start_index + num_to_fetch]
            else:
                # Default behavior: fetch the most recent N emails
                num_to_fetch = min(num_emails_to_fetch, len(email_ids) - start_index)
                email_ids_to_process = email_ids[-num_to_fetch:]
            
            if num_to_fetch <= 0:
                logging.info("No new emails to fetch or the specified range is invalid.")
                return True

            logging.info("Fetching details for %d messages...", len(email_ids_to_process))

            noop_counter = 0
            noop_interval = 50

            for email_id in email_ids_to_process:
                try:
                    noop_counter += 1
                    if noop_counter % noop_interval == 0:
                        logging.debug("Sending NOOP command to keep connection alive...")
                        mail.noop()
                    
                    logging.debug("Fetching details for email ID: %s", email_id)
                    status, msg_data = mail.fetch(email_id, '(BODY.PEEK[HEADER] RFC822.SIZE)')

                    if status == 'OK' and msg_data and len(msg_data[0]) >= 2:
                        imap_response_string = msg_data[0][0]
                        raw_email_headers = msg_data[0][1]

                        if isinstance(raw_email_headers, int):
                            logging.warning("Skipping email ID %s due to unexpected data format (raw_email_headers is an integer).", email_id)
                            continue
                        
                        msg = email.message_from_bytes(raw_email_headers)

                        sender = msg.get("From", "N/A")
                        try:
                            decoded_sender = decode_header(sender)
                            sender_parts = []
                            for part, charset in decoded_sender:
                                if isinstance(part, bytes):
                                    sender_parts.append(part.decode(charset if charset else 'utf-8', errors='replace'))
                                else:
                                    sender_parts.append(part)
                            sender = "".join(sender_parts).replace('\n', ' ').replace('\r', ' ')
                        except Exception:
                            pass

                        subject = msg.get("Subject", "N/A")
                        try:
                            decoded_subject = decode_header(subject)
                            subject_parts = []
                            for part, charset in decoded_subject:
                                if isinstance(part, bytes):
                                    subject_parts.append(part.decode(charset if charset else 'utf-8', errors='replace'))
                                else:
                                    subject_parts.append(part)
                            subject = "".join(subject_parts).replace('\n', ' ').replace('\r', ' ')
                        except Exception:
                            pass

                        send_date = msg.get("Date", "N/A")
                        dt_object = None
                        try:
                            dt_object = parsedate_to_datetime(send_date)
                        except Exception:
                            pass
                        
                        if dt_object:
                            send_date = dt_object.strftime("%Y-%m-%d %H:%M:%S %Z")
                        else:
                            send_date = "N/A"

                        email_size = "N/A"
                        if isinstance(imap_response_string, bytes):
                            response_str_decoded = imap_response_string.decode('utf-8', errors='ignore')
                            match = re.search(r'RFC822\.SIZE (\d+)', response_str_decoded)
                            if match:
                                try:
                                    email_size = int(match.group(1))
                                except ValueError:
                                    pass

                        email_data = {
                            'sender': sender,
                            'subject': subject,
                            'date': send_date,
                            'dt_object': dt_object,
                            'size': email_size
                        }

                        if csv_writer:
                            csv_date = dt_object.strftime("%Y-%m-%d %H:%M:%S") if dt_object else "N/A"
                            csv_writer.writerow({
                                'Sender': email_data['sender'],
                                'Subject': email_data['subject'],
                                'Date': csv_date,
                                'Size (bytes)': email_data['size']
                            })
                            save_progress(email_id.decode())
                        else:
                            print(f"\n--- Email from {email_data['sender']} ---")
                            print(f"Subject: {email_data['subject']}")
                            print(f"Date: {email_data['date']}")
                            print(f"Size: {email_data['size']} bytes")
                    else:
                        logging.error("Error fetching message %s details or unexpected data format: %s", email_id, status)
                except Exception as e:
                    logging.error("Skipping email ID %s due to an unexpected error during processing: %s", email_id, e)
                    continue
            return True

        else:
            logging.error("Error selecting INBOX: %s", status)
            return False

    except imaplib.IMAP4.error as e:
        logging.error("IMAP error: %s", e)
        return False
    except Exception as e:
        logging.error("An unexpected error occurred: %s", e)
        return False
    finally:
        if mail:
            try:
                mail.logout()
                logging.info("Logged out from IMAP server.")
            except Exception as e:
                logging.error("Error during logout: %s", e)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Retrieve email details from Yahoo IMAP inbox.")
    parser.add_argument('--num', '-n', type=int, default=10,
                        help="Number of most recent emails to display. Default is 10.")
    parser.add_argument('--csv', type=str, metavar='FILENAME', nargs='?', const='yahoo_inbox.csv',
                        help="Output email details to a CSV file. If a filename is provided, it will be used. Otherwise, it defaults to 'yahoo_inbox.csv'.")
    parser.add_argument('--debug', action='store_true',
                        help="Enable verbose debug logging to show each step and email fetched.")
    parser.add_argument('--restart', action='store_true',
                        help=f"Restart from the last saved progress. Requires a previous run with --csv and will append to the '{RESTART_CSV_FILE}' file.")
    parser.add_argument('--range', type=str, metavar='X-Y',
                        help="Fetch emails within a specific range (e.g., '10000-20000'). Emails are indexed from 1 (oldest) to N (newest).")
    args = parser.parse_args()

    log_level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(levelname)s - %(message)s',
        filename='debug.log',
        filemode='a'
    )
    logging.info("Program starting...")

    YAHOO_EMAIL, YAHOO_APP_PASSWORD, IMAP_SERVER = read_credentials("yahoo.txt")

    if YAHOO_EMAIL is None or YAHOO_APP_PASSWORD is None or IMAP_SERVER is None:
        print("Exiting due to missing or invalid credentials.")
    else:
        email_range = None
        if args.range:
            try:
                start, end = map(int, args.range.split('-'))
                if start >= end or start < 1:
                    print("Invalid range. Start email number must be less than end email number and greater than 0.")
                    exit()
                email_range = (start, end)
            except ValueError:
                print("Invalid range format. Please use 'start-end' (e.g., '10000-20000').")
                exit()
        
        csv_filename = RESTART_CSV_FILE if args.restart else args.csv
        file_mode = 'a' if args.restart and os.path.exists(csv_filename) else 'w'
        
        if csv_filename:
            try:
                with open(csv_filename, file_mode, newline='', encoding='utf-8') as csvfile:
                    fieldnames = ['Sender', 'Subject', 'Date', 'Size (bytes)']
                    writer = csv.DictWriter(csvfile, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
                    if file_mode == 'w':
                        writer.writeheader()
                    
                    success = get_yahoo_inbox_details(IMAP_SERVER, YAHOO_EMAIL, YAHOO_APP_PASSWORD, args.num, writer, restart=args.restart, email_range=email_range)
                    
                    if success:
                        print(f"\nSuccessfully wrote email details to '{csv_filename}'")
            except Exception as e:
                logging.error("Error writing to CSV file: %s", e)
                print(f"\nError writing to CSV file: {e}")
        else:
            print(f"\nDetails for the latest {args.num} emails in your Yahoo inbox:")
            get_yahoo_inbox_details(IMAP_SERVER, YAHOO_EMAIL, YAHOO_APP_PASSWORD, args.num, email_range=email_range)
