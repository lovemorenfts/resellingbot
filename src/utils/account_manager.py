"""
Account Manager für sichere Verwaltung von Login-Credentials
Unterstützt eBay Kleinanzeigen, eBay.de und weitere Plattformen
"""

import asyncio
import logging
import json
import base64
from typing import Dict, List, Optional, Any
from datetime import datetime, timedelta
from pathlib import Path
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .config import get_config
from .database import DatabaseManager
from .error_handler import ErrorHandler


class AccountManager:
    """
    Sicherer Account Manager für Login-Credentials
    Features:
    - Verschlüsselte Speicherung von Zugangsdaten
    - Multi-Platform Support (eBay Kleinanzeigen, eBay.de, etc.)
    - Session-Tracking für dauerhafte Anmeldung
    - Account-Rotation für Skalierung
    - Security-Features (2FA, Rate-Limiting)
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.error_handler = ErrorHandler()
        
        self.logger = logging.getLogger(__name__)
        
        # Encryption Setup
        self.encryption_key = None
        self.accounts_file = Path("/opt/reselling-bot/data/accounts.encrypted")
        self.master_password = None
        
        # Account Storage
        self.accounts = {}
        self.active_sessions = {}
        
        # Security Configuration
        self.max_login_attempts = 3
        self.login_timeout_minutes = 30
        self.session_refresh_hours = 24
        
        self.logger.info("Account Manager initialisiert")
    
    def _derive_key_from_password(self, password: str, salt: bytes = None) -> tuple:
        """Leitet Verschlüsselungsschlüssel aus Master-Passwort ab"""
        if salt is None:
            salt = b'reselling_bot_salt_2024'  # In Production: Random Salt pro Installation
        
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=100000,
        )
        key = base64.urlsafe_b64encode(kdf.derive(password.encode()))
        return Fernet(key), salt
    
    def set_master_password(self, password: str):
        """Setzt Master-Passwort für Verschlüsselung"""
        self.master_password = password
        self.encryption_key, _ = self._derive_key_from_password(password)
        self.logger.info("Master-Passwort gesetzt")
    
    def _encrypt_data(self, data: str) -> str:
        """Verschlüsselt Daten mit Master-Passwort"""
        if not self.encryption_key:
            raise ValueError("Master-Passwort nicht gesetzt")
        
        encrypted_data = self.encryption_key.encrypt(data.encode())
        return base64.urlsafe_b64encode(encrypted_data).decode()
    
    def _decrypt_data(self, encrypted_data: str) -> str:
        """Entschlüsselt Daten"""
        if not self.encryption_key:
            raise ValueError("Master-Passwort nicht gesetzt")
        
        try:
            decoded_data = base64.urlsafe_b64decode(encrypted_data.encode())
            decrypted_data = self.encryption_key.decrypt(decoded_data)
            return decrypted_data.decode()
        except Exception as e:
            raise ValueError(f"Entschlüsselung fehlgeschlagen: {e}")
    
    async def add_account(self, platform: str, account_data: Dict) -> bool:
        """
        Fügt Account hinzu mit verschlüsselter Speicherung
        
        Args:
            platform: Plattform (ebay_kleinanzeigen, ebay_de, etc.)
            account_data: Dictionary mit Login-Daten
            
        Returns:
            True wenn erfolgreich
        """
        try:
            if not self.encryption_key:
                raise ValueError("Master-Passwort erforderlich")
            
            # Account-ID generieren
            account_id = f"{platform}_{account_data.get('username', 'unknown')}_{int(datetime.now().timestamp())}"
            
            # Account-Daten strukturieren
            account_info = {
                'id': account_id,
                'platform': platform,
                'username': account_data.get('username'),
                'email': account_data.get('email'),
                'password': account_data.get('password'),
                'additional_data': account_data.get('additional_data', {}),
                'created_at': datetime.now().isoformat(),
                'last_login': None,
                'login_attempts': 0,
                'status': 'active',
                'session_data': {}
            }
            
            # Passwort verschlüsseln
            if account_info['password']:
                account_info['password'] = self._encrypt_data(account_info['password'])
            
            # Zusätzliche sensitive Daten verschlüsseln
            if account_info['additional_data']:
                encrypted_additional = {}
                for key, value in account_info['additional_data'].items():
                    if isinstance(value, str) and 'password' in key.lower():
                        encrypted_additional[key] = self._encrypt_data(value)
                    else:
                        encrypted_additional[key] = value
                account_info['additional_data'] = encrypted_additional
            
            # In Memory speichern
            self.accounts[account_id] = account_info
            
            # Persistent speichern
            await self._save_accounts()
            
            self.logger.info(f"Account hinzugefügt: {platform} - {account_data.get('username', 'unknown')}")
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"add_account_{platform}")
            return False
    
    async def get_account(self, platform: str, account_id: str = None) -> Optional[Dict]:
        """
        Holt Account-Daten für Plattform
        
        Args:
            platform: Plattform-Name
            account_id: Spezifische Account-ID (optional)
            
        Returns:
            Account-Dictionary mit entschlüsselten Daten
        """
        try:
            # Spezifischer Account
            if account_id and account_id in self.accounts:
                account = self.accounts[account_id].copy()
                
                # Passwort entschlüsseln
                if account.get('password'):
                    account['password'] = self._decrypt_data(account['password'])
                
                # Zusätzliche Daten entschlüsseln
                if account.get('additional_data'):
                    decrypted_additional = {}
                    for key, value in account['additional_data'].items():
                        if isinstance(value, str) and 'password' in key.lower():
                            try:
                                decrypted_additional[key] = self._decrypt_data(value)
                            except:
                                decrypted_additional[key] = value
                        else:
                            decrypted_additional[key] = value
                    account['additional_data'] = decrypted_additional
                
                return account
            
            # Erster aktiver Account für Plattform
            for acc_id, account in self.accounts.items():
                if account['platform'] == platform and account['status'] == 'active':
                    return await self.get_account(platform, acc_id)
            
            return None
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"get_account_{platform}")
            return None
    
    async def get_all_accounts(self, platform: str = None) -> List[Dict]:
        """Holt alle Accounts (optional gefiltert nach Plattform)"""
        try:
            accounts = []
            
            for acc_id, account in self.accounts.items():
                if platform is None or account['platform'] == platform:
                    # Nur Metadaten ohne sensitive Daten
                    safe_account = {
                        'id': account['id'],
                        'platform': account['platform'],
                        'username': account['username'],
                        'email': account['email'],
                        'created_at': account['created_at'],
                        'last_login': account['last_login'],
                        'status': account['status'],
                        'login_attempts': account['login_attempts']
                    }
                    accounts.append(safe_account)
            
            return accounts
            
        except Exception as e:
            await self.error_handler.handle_error(e, "get_all_accounts")
            return []
    
    async def update_account_status(self, account_id: str, status: str, last_login: str = None) -> bool:
        """Aktualisiert Account-Status"""
        try:
            if account_id in self.accounts:
                self.accounts[account_id]['status'] = status
                
                if last_login:
                    self.accounts[account_id]['last_login'] = last_login
                
                if status == 'active':
                    self.accounts[account_id]['login_attempts'] = 0
                
                await self._save_accounts()
                return True
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"update_account_status_{account_id}")
            return False
    
    async def increment_login_attempts(self, account_id: str) -> bool:
        """Erhöht Login-Versuche (für Rate-Limiting)"""
        try:
            if account_id in self.accounts:
                self.accounts[account_id]['login_attempts'] += 1
                
                # Account sperren bei zu vielen Versuchen
                if self.accounts[account_id]['login_attempts'] >= self.max_login_attempts:
                    self.accounts[account_id]['status'] = 'locked'
                    self.logger.warning(f"Account gesperrt wegen zu vielen Login-Versuchen: {account_id}")
                
                await self._save_accounts()
                return True
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"increment_login_attempts_{account_id}")
            return False
    
    async def save_session_data(self, account_id: str, session_data: Dict) -> bool:
        """Speichert Session-Daten für dauerhaften Login"""
        try:
            if account_id in self.accounts:
                # Session-Daten verschlüsseln
                encrypted_session = {}
                for key, value in session_data.items():
                    if isinstance(value, str):
                        encrypted_session[key] = self._encrypt_data(value)
                    else:
                        encrypted_session[key] = value
                
                self.accounts[account_id]['session_data'] = encrypted_session
                self.accounts[account_id]['session_updated'] = datetime.now().isoformat()
                
                await self._save_accounts()
                return True
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"save_session_data_{account_id}")
            return False
    
    async def get_session_data(self, account_id: str) -> Optional[Dict]:
        """Holt Session-Daten für dauerhaften Login"""
        try:
            if account_id in self.accounts:
                encrypted_session = self.accounts[account_id].get('session_data', {})
                
                if not encrypted_session:
                    return None
                
                # Session-Alter prüfen
                session_updated = self.accounts[account_id].get('session_updated')
                if session_updated:
                    updated_time = datetime.fromisoformat(session_updated)
                    if datetime.now() - updated_time > timedelta(hours=self.session_refresh_hours):
                        self.logger.info(f"Session abgelaufen für {account_id}")
                        return None
                
                # Session-Daten entschlüsseln
                decrypted_session = {}
                for key, value in encrypted_session.items():
                    if isinstance(value, str):
                        try:
                            decrypted_session[key] = self._decrypt_data(value)
                        except:
                            decrypted_session[key] = value
                    else:
                        decrypted_session[key] = value
                
                return decrypted_session
            
            return None
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"get_session_data_{account_id}")
            return None
    
    async def _save_accounts(self):
        """Speichert Accounts verschlüsselt auf Festplatte"""
        try:
            if not self.encryption_key:
                return
            
            # Accounts serialisieren
            accounts_json = json.dumps(self.accounts, indent=2)
            
            # Komplett verschlüsseln
            encrypted_accounts = self._encrypt_data(accounts_json)
            
            # Datei speichern
            self.accounts_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.accounts_file, 'w') as f:
                f.write(encrypted_accounts)
            
            self.logger.debug("Accounts gespeichert")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "save_accounts")
    
    async def _load_accounts(self):
        """Lädt Accounts von Festplatte"""
        try:
            if not self.accounts_file.exists() or not self.encryption_key:
                return
            
            with open(self.accounts_file, 'r') as f:
                encrypted_accounts = f.read()
            
            # Entschlüsseln
            accounts_json = self._decrypt_data(encrypted_accounts)
            self.accounts = json.loads(accounts_json)
            
            self.logger.info(f"Accounts geladen: {len(self.accounts)} Accounts")
            
        except Exception as e:
            self.logger.warning(f"Fehler beim Laden der Accounts: {e}")
            self.accounts = {}
    
    async def remove_account(self, account_id: str) -> bool:
        """Entfernt Account"""
        try:
            if account_id in self.accounts:
                platform = self.accounts[account_id]['platform']
                username = self.accounts[account_id]['username']
                
                del self.accounts[account_id]
                await self._save_accounts()
                
                self.logger.info(f"Account entfernt: {platform} - {username}")
                return True
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"remove_account_{account_id}")
            return False
    
    def get_statistics(self) -> Dict:
        """Gibt Account-Statistiken zurück"""
        stats = {
            'total_accounts': len(self.accounts),
            'accounts_by_platform': {},
            'accounts_by_status': {},
            'master_password_set': self.master_password is not None
        }
        
        for account in self.accounts.values():
            platform = account['platform']
            status = account['status']
            
            stats['accounts_by_platform'][platform] = stats['accounts_by_platform'].get(platform, 0) + 1
            stats['accounts_by_status'][status] = stats['accounts_by_status'].get(status, 0) + 1
        
        return stats
    
    def get_health_status(self) -> Dict:
        """Gibt Health-Status zurück"""
        active_accounts = sum(1 for acc in self.accounts.values() if acc['status'] == 'active')
        locked_accounts = sum(1 for acc in self.accounts.values() if acc['status'] == 'locked')
        
        if not self.master_password:
            status = 'critical'
            message = 'Master-Passwort nicht gesetzt'
        elif active_accounts == 0:
            status = 'warning'
            message = 'Keine aktiven Accounts'
        elif locked_accounts > 0:
            status = 'warning'
            message = f'{locked_accounts} gesperrte Accounts'
        else:
            status = 'healthy'
            message = f'{active_accounts} aktive Accounts'
        
        return {
            'status': status,
            'message': message,
            'active_accounts': active_accounts,
            'locked_accounts': locked_accounts,
            'total_accounts': len(self.accounts)
        }
    
    async def initialize_with_password(self, master_password: str):
        """Initialisiert Account Manager mit Master-Passwort"""
        try:
            self.set_master_password(master_password)
            await self._load_accounts()
            
            self.logger.info("Account Manager mit Master-Passwort initialisiert")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "initialize_with_password")
            raise


# Test-Funktion
async def test_account_manager():
    """Test-Funktion für Account Manager"""
    account_manager = AccountManager()
    
    # Master-Passwort setzen
    await account_manager.initialize_with_password("test_master_password_123")
    
    # Test-Account hinzufügen
    test_account = {
        'username': 'test_user',
        'email': 'test@example.com',
        'password': 'secure_password_123',
        'additional_data': {
            '2fa_secret': 'secret_2fa_key'
        }
    }
    
    # Account hinzufügen
    success = await account_manager.add_account('ebay_kleinanzeigen', test_account)
    print(f"Account hinzugefügt: {success}")
    
    # Account abrufen
    retrieved_account = await account_manager.get_account('ebay_kleinanzeigen')
    print(f"Account abgerufen: {retrieved_account['username'] if retrieved_account else 'None'}")
    
    # Statistiken
    stats = account_manager.get_statistics()
    print(f"Statistiken: {stats}")
    
    # Health Status
    health = account_manager.get_health_status()
    print(f"Health: {health}")


if __name__ == "__main__":
    asyncio.run(test_account_manager())