#!/usr/bin/env python3
import sqlite3
import os
from datetime import datetime, timedelta
from collections import Counter
import database

def get_db_path():
    return database.get_db_path()

def get_top_senders_by_size(limit=10):
    """Get top senders by total email size"""
    query = """
    SELECT sender, SUM(size) as total_size, COUNT(*) as email_count
    FROM emails
    GROUP BY sender
    ORDER BY total_size DESC
    LIMIT ?
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query, (limit,))
        return cursor.fetchall()

def get_frequent_senders(limit=10):
    """Get most frequent senders by email count"""
    query = """
    SELECT sender, COUNT(*) as email_count
    FROM emails
    GROUP BY sender
    ORDER BY email_count DESC
    LIMIT ?
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query, (limit,))
        return cursor.fetchall()

def get_emails_from_today():
    """Get emails received today"""
    today = datetime.now().strftime('%Y-%m-%d')
    query = """
    SELECT * FROM emails
    WHERE date LIKE ?
    ORDER BY uid DESC
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query, (f"{today}%",))
        emails = cursor.fetchall()
        return emails if emails else []

def get_average_emails_per_day():
    """Calculate average number of emails per day"""
    query = """
    SELECT COUNT(*) as total_emails,
           MIN(date) as first_date,
           MAX(date) as last_date
    FROM emails
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        result = cursor.fetchone()
        
        if result and result[0] > 0:
            # Try multiple date formats
            date_formats = ['%a, %d %b %Y %H:%M:%S %z', '%Y-%m-%d %H:%M:%S', '%d-%b-%Y %H:%M:%S %z']
            
            # Parse first_date
            first_date = None
            for fmt in date_formats:
                try:
                    first_date = datetime.strptime(result[1], fmt)
                    break
                except ValueError:
                    continue
            
            # Parse last_date
            last_date = None
            for fmt in date_formats:
                try:
                    last_date = datetime.strptime(result[2], fmt)
                    break
                except ValueError:
                    continue
            
            if first_date is None or last_date is None:
                return 0
            days_diff = (last_date - first_date).days + 1
            return result[0] / days_diff
        return 0

def get_average_emails_per_month():
    """Calculate average number of emails per month"""
    query = """
    SELECT COUNT(*) as total_emails,
           MIN(date) as first_date,
           MAX(date) as last_date
    FROM emails
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        result = cursor.fetchone()
        
        if result and result[0] > 0:
            # Try multiple date formats
            date_formats = ['%a, %d %b %Y %H:%M:%S %z', '%Y-%m-%d %H:%M:%S', '%d-%b-%Y %H:%M:%S %z']
            
            # Parse first_date
            first_date = None
            for fmt in date_formats:
                try:
                    first_date = datetime.strptime(result[1], fmt)
                    break
                except ValueError:
                    continue
            
            # Parse last_date
            last_date = None
            for fmt in date_formats:
                try:
                    last_date = datetime.strptime(result[2], fmt)
                    break
                except ValueError:
                    continue
            
            if first_date is None or last_date is None:
                return 0
            months_diff = (last_date.year - first_date.year) * 12 + (last_date.month - first_date.month) + 1
            return result[0] / months_diff
        return 0

def get_average_emails_per_year():
    """Calculate average number of emails per year"""
    query = """
    SELECT COUNT(*) as total_emails,
           MIN(date) as first_date,
           MAX(date) as last_date
    FROM emails
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        result = cursor.fetchone()
        
        if result and result[0] > 0:
            # Try multiple date formats
            date_formats = ['%a, %d %b %Y %H:%M:%S %z', '%Y-%m-%d %H:%M:%S', '%d-%b-%Y %H:%M:%S %z']
            
            # Parse first_date
            first_date = None
            for fmt in date_formats:
                try:
                    first_date = datetime.strptime(result[1], fmt)
                    break
                except ValueError:
                    continue
            
            # Parse last_date
            last_date = None
            for fmt in date_formats:
                try:
                    last_date = datetime.strptime(result[2], fmt)
                    break
                except ValueError:
                    continue
            
            if first_date is None or last_date is None:
                return 0
            years_diff = last_date.year - first_date.year + 1
            return result[0] / years_diff
        return 0

def get_largest_emails(limit=10):
    """Get largest emails by size"""
    query = """
    SELECT uid, sender, subject, size, date
    FROM emails
    ORDER BY size DESC
    LIMIT ?
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query, (limit,))
        return cursor.fetchall()

def get_emails_by_day():
    """Get email count by day"""
    query = """
    SELECT strftime('%Y-%m-%d', date) as day, COUNT(*) as count
    FROM emails
    GROUP BY day
    ORDER BY day DESC
    LIMIT 30
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        return cursor.fetchall()

def get_emails_by_month():
    """Get email count by month"""
    query = """
    SELECT strftime('%Y-%m', date) as month, COUNT(*) as count
    FROM emails
    GROUP BY month
    ORDER BY month DESC
    LIMIT 12
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        return cursor.fetchall()

def get_emails_by_year():
    """Get email count by year"""
    query = """
    SELECT strftime('%Y', date) as year, COUNT(*) as count
    FROM emails
    GROUP BY year
    ORDER BY year DESC
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        return cursor.fetchall()


def search_emails_by_sender(search_term):
    """Search emails by sender (case insensitive)"""
    query = """
    SELECT uid, sender, subject, size, date
    FROM emails
    WHERE LOWER(sender) LIKE LOWER(?)
    ORDER BY date DESC
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query, (f"%{search_term}%",))
        results = cursor.fetchall()
        
        if results:
            for email in results:
                print(f"UID: {email[0]}")
                print(f"From: {email[1]}")
                print(f"Subject: {email[2]}")
                print(f"Date: {email[4]}")
                print(f"Size: {email[3]} bytes")
                print("-" * 60)
            print(f"Found {len(results)} emails matching '{search_term}'")
        else:
            print(f"No emails found matching '{search_term}'")


def search_emails_by_subject(search_term):
    """Search emails by subject (case insensitive)"""
    query = """
    SELECT uid, sender, subject, size, date
    FROM emails
    WHERE LOWER(subject) LIKE LOWER(?)
    ORDER BY date DESC
    """
    with sqlite3.connect(get_db_path()) as conn:
        cursor = conn.cursor()
        cursor.execute(query, (f"%{search_term}%",))
        results = cursor.fetchall()
        
        if results:
            for email in results:
                print(f"UID: {email[0]}")
                print(f"From: {email[1]}")
                print(f"Subject: {email[2]}")
                print(f"Date: {email[4]}")
                print(f"Size: {email[3]} bytes")
                print("-" * 60)
            print(f"Found {len(results)} emails matching '{search_term}'")
        else:
            print(f"No emails found matching '{search_term}'")

def main():
    print("Email Statistics Menu")
    print("=" * 50)
    print("1. Top 10 senders by total size")
    print("2. Most frequent senders")
    print("3. Emails received today")
    print("4. Average emails per day")
    print("5. Average emails per month")
    print("6. Average emails per year")
    print("7. Largest emails by size")
    print("8. Emails count by day (last 30 days)")
    print("9. Emails count by month (last 12 months)")
    print("10. Emails count by year")
    print("11. Search case insensitive in email address")
    print("12. Search case insensitive in subject")
    print("0. Exit")
    print("=" * 50)
    
    while True:
        choice = input("\nEnter your choice (0-12): ")
        
        if choice == "0":
            print("Exiting...")
            break
            
        elif choice == "1":
            print("\nTop 10 senders by total size:")
            print("-" * 60)
            senders = get_top_senders_by_size()
            for sender in senders:
                print(f"{sender[0]:<40} {sender[1]:>10} bytes ({sender[2]} emails)")
        
        elif choice == "2":
            print("\nMost frequent senders:")
            print("-" * 60)
            senders = get_frequent_senders()
            for sender in senders:
                print(f"{sender[0]:<40} {sender[1]:>10} emails")
        
        elif choice == "3":
            print("\nEmails received today:")
            print("-" * 60)
            emails = get_emails_from_today()
            if emails:
                for email in emails:
                    print(f"UID: {email[0]}")
                    print(f"From: {email[3]}")
                    print(f"Subject: {email[4]}")
                    print(f"Date: {email[5]}")
                    print(f"Size: {email[6]} bytes")
                    print("-" * 60)
            else:
                print("No emails received today.")
                print(f"Current date and time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"\nCurrent date and time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        
        elif choice == "4":
            avg = get_average_emails_per_day()
            print(f"\nAverage emails per day: {avg:.2f}")
        
        elif choice == "5":
            avg = get_average_emails_per_month()
            print(f"\nAverage emails per month: {avg:.2f}")
        
        elif choice == "6":
            avg = get_average_emails_per_year()
            print(f"\nAverage emails per year: {avg:.2f}")
        
        elif choice == "7":
            print("\nLargest emails by size:")
            print("-" * 60)
            emails = get_largest_emails()
            for email in emails:
                print(f"UID: {email[0]}")
                print(f"From: {email[1]}")
                print(f"Subject: {email[2]}")
                print(f"Size: {email[3]} bytes")
                print(f"Date: {email[4]}")
                print("-" * 60)
        
        elif choice == "8":
            print("\nEmails count by day (last 30 days):")
            print("-" * 60)
            days = get_emails_by_day()
            for day in days:
                print(f"{day[0]}: {day[1]} emails")
        
        elif choice == "9":
            print("\nEmails count by month (last 12 months):")
            print("-" * 60)
            months = get_emails_by_month()
            for month in months:
                print(f"{month[0]}: {month[1]} emails")
        
        elif choice == "10":
            print("\nEmails count by year:")
            print("-" * 60)
            years = get_emails_by_year()
            for year in years:
                print(f"{year[0]}: {year[1]} emails")
        
        elif choice == "11":
            search_term = input("\nEnter search term for email address: ")
            print(f"\nSearching for '{search_term}' in email addresses (case insensitive):")
            print("-" * 60)
            search_emails_by_sender(search_term)
        
        elif choice == "12":
            search_term = input("\nEnter search term for subject: ")
            print(f"\nSearching for '{search_term}' in subjects (case insensitive):")
            print("-" * 60)
            search_emails_by_subject(search_term)
        
        else:
            print("Invalid choice. Please try again.")

if __name__ == "__main__":
    database.init_db()
    main()