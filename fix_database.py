#!/usr/bin/env python3
"""
Fixes database schema - adds missing updated_at column
"""

import sqlite3
import os

def fix_database():
    db_path = '/opt/reselling-bot/data/reselling.db'
    
    if not os.path.exists(db_path):
        print(f"❌ Database not found at {db_path}")
        return False
    
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        # Check if column exists
        cursor.execute("PRAGMA table_info(listings)")
        columns = [column[1] for column in cursor.fetchall()]
        
        if 'updated_at' not in columns:
            print("📝 Adding updated_at column to listings table...")
            cursor.execute("""
                ALTER TABLE listings 
                ADD COLUMN updated_at TIMESTAMP
            """)
            conn.commit()
            print("✅ Column added successfully!")
        else:
            print("✓ Column already exists")
        
        # Verify
        cursor.execute("PRAGMA table_info(listings)")
        columns = [column[1] for column in cursor.fetchall()]
        print(f"📊 Current columns: {columns}")
        
        conn.close()
        return True
        
    except Exception as e:
        print(f"❌ Error: {e}")
        return False

if __name__ == "__main__":
    print("🔧 Fixing database schema...")
    success = fix_database()
    if success:
        print("✅ Database fixed!")
    else:
        print("❌ Fix failed!")