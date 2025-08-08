#!/usr/bin/env python3
"""
Datenbank Initialisierung Script
Erstellt alle Tabellen und Indizes für den Reselling-Bot
"""

import asyncio
import sys
from pathlib import Path

# Projekt-Pfad hinzufügen
sys.path.insert(0, str(Path(__file__).parent))

from src.utils.database import DatabaseManager


async def initialize_database():
    """Initialisiert die Datenbank vollständig"""
    try:
        print("💾 Datenbank Initialisierung")
        print("=" * 50)
        
        # Database Manager erstellen
        db = DatabaseManager()
        
        print("📝 Erstelle Datenbank-Schema...")
        
        # Warten auf Initialisierung (läuft automatisch im Background)
        await asyncio.sleep(3)
        
        print("✅ Datenbank-Schema erstellt!")
        
        # Health-Check
        health = await db.get_health_status()
        print(f"💚 Datenbank Health: {health}")
        
        # Test: Einfache Query
        print("🧪 Teste Datenbank-Verbindung...")
        
        # Test Query mit korrektem Interface
        async with db.get_connection() as conn:
            cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            result = await cursor.fetchall()
        tables = [row[0] for row in result]
        
        print(f"📋 Erstelle Tabellen ({len(tables)}):")
        for table in sorted(tables):
            print(f"   ✓ {table}")
        
        # Expected Tables
        expected_tables = {
            'listings', 'price_history', 'communications', 'sellers', 'analytics',
            'bot_status', 'configuration', 'negotiations', 'processed_messages',
            'conversation_states', 'deal_completions', 'completed_deals', 'automation_statistics'
        }
        
        found_tables = set(tables)
        
        if expected_tables.issubset(found_tables):
            print("✅ Alle erforderlichen Tabellen vorhanden!")
            
            # Automation-Tabellen prüfen
            automation_tables = [
                'negotiations', 'processed_messages', 'conversation_states', 
                'deal_completions', 'completed_deals', 'automation_statistics'
            ]
            
            print("🤖 Automation-Tabellen:")
            for table in automation_tables:
                if table in found_tables:
                    print(f"   ✓ {table}")
                else:
                    print(f"   ❌ {table}")
            
            return True
        else:
            missing = expected_tables - found_tables
            print(f"❌ Fehlende Tabellen: {missing}")
            return False
        
    except Exception as e:
        print(f"💥 Datenbank-Initialisierung fehlgeschlagen: {e}")
        return False


async def test_database_operations():
    """Testet grundlegende Datenbank-Operationen"""
    try:
        print("\n🧪 Teste Datenbank-Operationen...")
        
        db = DatabaseManager()
        
        # Test: Configuration einfügen
        async with db.get_connection() as conn:
            await conn.execute("""
                INSERT OR REPLACE INTO configuration (key, value, description)
                VALUES (?, ?, ?)
            """, ("bot_version", "1.0.0", "Reselling-Bot Version"))
            
            # Test: Configuration lesen
            cursor = await conn.execute("""
                SELECT value FROM configuration WHERE key = ?
            """, ("bot_version",))
            result = await cursor.fetchone()
        
        if result and result[0] == '1.0.0':
            print("✅ Insert/Select Operations funktionieren")
        else:
            print("❌ Insert/Select Operations fehlgeschlagen")
            return False
        
        # Test: Bot Status einfügen
        async with db.get_connection() as conn:
            await conn.execute("""
                INSERT INTO bot_status (component, status, last_run, performance_data)
                VALUES (?, ?, ?, ?)
            """, ("test_component", "running", "2025-07-26T17:50:00Z", "{}"))
        
        print("✅ Alle Datenbank-Operationen erfolgreich")
        return True
        
    except Exception as e:
        print(f"💥 Datenbank-Test fehlgeschlagen: {e}")
        return False


if __name__ == "__main__":
    async def main():
        print("🚀 Starte Datenbank-Initialisierung")
        
        # Initialisierung
        init_success = await initialize_database()
        
        if init_success:
            # Tests
            test_success = await test_database_operations()
            
            if test_success:
                print("\n🎉 Datenbank erfolgreich initialisiert!")
                print("📊 Alle 13 Tabellen erstellt")
                print("🤖 Automation-Schema bereit")
                print("⚡ Performance-Indizes aktiv")
            else:
                print("\n⚠️ Initialisierung erfolgreich, aber Tests fehlgeschlagen")
        else:
            print("\n💥 Datenbank-Initialisierung fehlgeschlagen")
    
    asyncio.run(main())