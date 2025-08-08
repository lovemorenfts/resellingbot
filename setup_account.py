#!/usr/bin/env python3
"""
Account Setup Script für eBay Kleinanzeigen
Fügt Account sicher mit verschlüsselter Speicherung hinzu
"""

import asyncio
import sys
import os
from pathlib import Path

# Projekt-Pfad hinzufügen
sys.path.insert(0, str(Path(__file__).parent))

from src.utils.account_manager import AccountManager
from src.utils.database import DatabaseManager


async def setup_ebay_account():
    """Fügt eBay Kleinanzeigen Account hinzu"""
    try:
        print("🔐 eBay Kleinanzeigen Account Setup")
        print("=" * 50)
        
        # Account Manager initialisieren
        account_manager = AccountManager()
        master_password = "YourSecurePassword2025!@#"  # Aus .env MASTER_PASSWORD
        
        print("📝 Initialisiere Account Manager...")
        await account_manager.initialize_with_password(master_password)
        
        # Account-Daten
        account_data = {
            'username': 'sturmcedric2000',
            'email': 'sturmcedric2000@gmail.com',
            'password': 'Astrofreddy1#',
            'additional_data': {
                'account_created': '2021',
                'trust_level': 'high',
                'notes': 'Alter Account von 2021 - hohe Vertrauenswürdigkeit'
            }
        }
        
        print("🔒 Füge Account verschlüsselt hinzu...")
        success = await account_manager.add_account('ebay_kleinanzeigen', account_data)
        
        if success:
            print("✅ eBay Kleinanzeigen Account erfolgreich hinzugefügt!")
            
            # Account-Statistiken anzeigen
            stats = account_manager.get_statistics()
            print(f"📊 Statistiken: {stats}")
            
            # Health-Status prüfen
            health = account_manager.get_health_status()
            print(f"💚 Health: {health}")
            
        else:
            print("❌ Fehler beim Hinzufügen des Accounts")
            return False
        
        return True
        
    except Exception as e:
        print(f"💥 Setup Fehler: {e}")
        return False


async def test_account_retrieval():
    """Testet Account-Abruf"""
    try:
        print("\n🧪 Teste Account-Abruf...")
        
        account_manager = AccountManager()
        await account_manager.initialize_with_password("YourSecurePassword2025!@#")
        
        # Account abrufen
        account = await account_manager.get_account('ebay_kleinanzeigen')
        
        if account:
            print(f"✅ Account erfolgreich abgerufen:")
            print(f"   Username: {account['username']}")
            print(f"   Email: {account['email']}")
            print(f"   Status: {account['status']}")
            print(f"   Erstellt: {account['created_at']}")
            return True
        else:
            print("❌ Account konnte nicht abgerufen werden")
            return False
            
    except Exception as e:
        print(f"💥 Test Fehler: {e}")
        return False


if __name__ == "__main__":
    async def main():
        print("🚀 Starte eBay Kleinanzeigen Account Setup")
        
        # Setup
        setup_success = await setup_ebay_account()
        
        if setup_success:
            # Test
            test_success = await test_account_retrieval()
            
            if test_success:
                print("\n🎉 Account Setup abgeschlossen!")
                print("💾 Credentials sind verschlüsselt gespeichert")
                print("🔐 Master-Passwort: reselling_bot_production_2024")
            else:
                print("\n⚠️ Setup erfolgreich, aber Test fehlgeschlagen")
        else:
            print("\n💥 Account Setup fehlgeschlagen")
    
    asyncio.run(main())