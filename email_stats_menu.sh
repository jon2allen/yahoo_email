#!/bin/bash

# Email Statistics Menu Script
# This script provides a menu-driven interface for common email statistics queries

EMAIL_STATS_PY="./email_stats.py"

# Function to display the menu
show_menu() {
    clear
    echo "=========================================="
    echo "    Email Statistics Menu"
    echo "=========================================="
    echo "1.  Top 10 senders by total size"
    echo "2.  Most frequent senders"
    echo "3.  Emails received today"
    echo "4.  Average emails per day"
    echo "5.  Average emails per month"
    echo "6.  Average emails per year"
    echo "7.  Largest emails by size"
    echo "8.  Emails count by day (last 30 days)"
    echo "9.  Emails count by month (last 12 months)"
    echo "10. Emails count by year"
    echo "11. Search case insensitive in email address"
    echo "12. Search case insensitive in subject"
    echo "------------------------------------------"
    echo "0.  Exit"
    echo "=========================================="
}

# Function to run Python script with specific option
run_statistic() {
    local option=$1
    python3 "$EMAIL_STATS_PY" << EOF
$option
0
EOF
}

# Main menu loop
while true; do
    show_menu
    read -p "Enter your choice (0-12): " choice
    
    case $choice in
        0)
            echo "Exiting..."
            exit 0
            ;;
        1)
            echo ""
            echo "Top 10 senders by total size:"
            echo "------------------------------------------"
            run_statistic 1
            read -p "Press Enter to continue..." 
            ;;
        2)
            echo ""
            echo "Most frequent senders:"
            echo "------------------------------------------"
            run_statistic 2
            read -p "Press Enter to continue..." 
            ;;
        3)
            echo ""
            echo "Emails received today: $(date '+%Y-%m-%d %H:%M:%S')"
            echo "------------------------------------------"
            run_statistic 3
            echo ""
            echo "Current date and time: $(date '+%Y-%m-%d %H:%M:%S')"
            read -p "Press Enter to continue..." 
            ;;
        4)
            echo ""
            echo "Average emails per day:"
            echo "------------------------------------------"
            run_statistic 4
            read -p "Press Enter to continue..." 
            ;;
        5)
            echo ""
            echo "Average emails per month:"
            echo "------------------------------------------"
            run_statistic 5
            read -p "Press Enter to continue..." 
            ;;
        6)
            echo ""
            echo "Average emails per year:"
            echo "------------------------------------------"
            run_statistic 6
            read -p "Press Enter to continue..." 
            ;;
        7)
            echo ""
            echo "Largest emails by size:"
            echo "------------------------------------------"
            run_statistic 7
            read -p "Press Enter to continue..." 
            ;;
        8)
            echo ""
            echo "Emails count by day (last 30 days):"
            echo "------------------------------------------"
            run_statistic 8
            read -p "Press Enter to continue..." 
            ;;
        9)
            echo ""
            echo "Emails count by month (last 12 months):"
            echo "------------------------------------------"
            run_statistic 9
            read -p "Press Enter to continue..." 
            ;;
        10)
            echo ""
            echo "Emails count by year:"
            echo "------------------------------------------"
            run_statistic 10
            read -p "Press Enter to continue..." 
            ;;
        11)
            echo ""
            echo "Search case insensitive in email address:"
            echo "------------------------------------------"
            read -p "Enter search term: " search_term
            python3 "$EMAIL_STATS_PY" << EOF
11
$search_term
0
EOF
            read -p "Press Enter to continue..." 
            ;;
        12)
            echo ""
            echo "Search case insensitive in subject:"
            echo "------------------------------------------"
            read -p "Enter search term: " search_term
            python3 "$EMAIL_STATS_PY" << EOF
12
$search_term
0
EOF
            read -p "Press Enter to continue..." 
            ;;
        *)
            echo "Invalid choice. Please try again."
            read -p "Press Enter to continue..." 
            ;;
    esac
done