"""
Configuration Manager für Reselling-Bot
Zentrale Verwaltung aller Konfigurationen mit Environment Variables Support
"""

import os
import json
import logging
from typing import Dict, Any, Optional, List
from pathlib import Path
from dotenv import load_dotenv


class ConfigManager:
    """
    Zentraler Configuration Manager für den Reselling-Bot
    Features:
    - JSON-basierte Konfiguration mit Environment Override
    - Automatisches Laden von .env Dateien
    - Type-safe Zugriff auf Konfigurationswerte
    - Hot-reloading von Konfigurationen
    - Validation und Default-Werte
    """
    
    def __init__(self, config_dir: str = "/opt/reselling-bot/config"):
        self.config_dir = Path(config_dir)
        self.logger = logging.getLogger(__name__)
        
        # Konfigurationsdateien
        self.config_files = {
            'settings': self.config_dir / 'settings.json',
            'products': self.config_dir / 'products.json',
            'prompts': self.config_dir / 'prompts.json',
            'user_agents': self.config_dir / 'user_agents.json'
        }
        
        # Geladene Konfigurationen
        self._configs = {}
        self._file_timestamps = {}
        
        # Environment Variables laden
        self._load_environment()
        
        # Alle Konfigurationen laden
        self._load_all_configs()
    
    def _load_environment(self):
        """Lädt Environment Variables aus .env Datei"""
        env_file = self.config_dir.parent / '.env'
        if env_file.exists():
            load_dotenv(env_file)
            self.logger.info(f"Environment variables geladen aus {env_file}")
        else:
            self.logger.warning(f".env Datei nicht gefunden: {env_file}")
    
    def _load_all_configs(self):
        """Lädt alle Konfigurationsdateien"""
        for config_name, config_path in self.config_files.items():
            try:
                self._load_config(config_name, config_path)
            except Exception as e:
                self.logger.error(f"Fehler beim Laden von {config_name}: {e}")
                self._configs[config_name] = {}
    
    def _load_config(self, config_name: str, config_path: Path):
        """Lädt eine einzelne Konfigurationsdatei"""
        if not config_path.exists():
            self.logger.warning(f"Config-Datei nicht gefunden: {config_path}")
            self._configs[config_name] = {}
            return
        
        try:
            # Timestamp für Hot-reloading speichern
            current_timestamp = config_path.stat().st_mtime
            self._file_timestamps[config_name] = current_timestamp
            
            # JSON laden
            with open(config_path, 'r', encoding='utf-8') as f:
                config_data = json.load(f)
            
            self._configs[config_name] = config_data
            self.logger.debug(f"Konfiguration {config_name} geladen: {len(config_data)} Einträge")
            
        except Exception as e:
            self.logger.error(f"Fehler beim Laden von {config_path}: {e}")
            self._configs[config_name] = {}
    
    def _check_reload_needed(self, config_name: str) -> bool:
        """Prüft ob Konfiguration neu geladen werden muss"""
        if config_name not in self.config_files:
            return False
        
        config_path = self.config_files[config_name]
        if not config_path.exists():
            return False
        
        current_timestamp = config_path.stat().st_mtime
        last_timestamp = self._file_timestamps.get(config_name, 0)
        
        return current_timestamp > last_timestamp
    
    def reload_config(self, config_name: str = None):
        """Lädt Konfiguration(en) neu"""
        if config_name:
            if config_name in self.config_files:
                self._load_config(config_name, self.config_files[config_name])
        else:
            # Alle Konfigurationen neu laden
            self._load_all_configs()
        
        self.logger.info(f"Konfiguration(en) neu geladen: {config_name or 'alle'}")
    
    def get(self, key: str, default: Any = None, config_name: str = 'settings') -> Any:
        """
        Holt Konfigurationswert mit Environment Variable Override
        
        Args:
            key: Dot-notation Key (z.B. 'database.timeout')
            default: Default-Wert falls Key nicht gefunden
            config_name: Name der Konfigurationsdatei
        """
        # Hot-reload Check
        if self._check_reload_needed(config_name):
            self.reload_config(config_name)
        
        # Environment Variable Check (höchste Priorität)
        env_key = key.upper().replace('.', '_')
        env_value = os.getenv(env_key)
        if env_value is not None:
            return self._convert_env_value(env_value)
        
        # Config-Datei durchsuchen
        config = self._configs.get(config_name, {})
        
        # Dot-notation unterstützen
        keys = key.split('.')
        value = config
        
        for k in keys:
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                return default
        
        return value
    
    def _convert_env_value(self, value: str) -> Any:
        """Konvertiert Environment Variable String zu passendem Typ"""
        # Boolean
        if value.lower() in ('true', 'false'):
            return value.lower() == 'true'
        
        # Integer
        try:
            if '.' not in value:
                return int(value)
        except ValueError:
            pass
        
        # Float
        try:
            return float(value)
        except ValueError:
            pass
        
        # JSON
        if value.startswith(('{', '[')):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                pass
        
        # String (default)
        return value
    
    def get_products(self) -> List[Dict]:
        """Holt alle Produktkonfigurationen"""
        products_config = self._configs.get('products', {})
        return products_config.get('products', [])
    
    def get_product(self, product_id: str) -> Optional[Dict]:
        """Holt spezifische Produktkonfiguration"""
        products = self.get_products()
        for product in products:
            if product.get('id') == product_id:
                return product
        return None
    
    def get_prompt(self, prompt_category: str, prompt_type: str) -> Optional[str]:
        """
        Holt GPT-4o Prompt aus prompts.json
        
        Args:
            prompt_category: z.B. 'communication_prompts'
            prompt_type: z.B. 'phase1_interest'
        """
        prompts_config = self._configs.get('prompts', {})
        category = prompts_config.get(prompt_category, {})
        prompt_data = category.get(prompt_type, {})
        
        if isinstance(prompt_data, dict):
            # System + User Prompt zurückgeben
            return {
                'system': prompt_data.get('system', ''),
                'user': prompt_data.get('user', '')
            }
        
        return prompt_data
    
    def get_user_agents(self, agent_type: str = 'desktop_agents') -> List[str]:
        """Holt User-Agents für Anti-Detection"""
        user_agents_config = self._configs.get('user_agents', {})
        return user_agents_config.get(agent_type, [])
    
    def get_database_config(self) -> Dict:
        """Holt Datenbank-Konfiguration"""
        db_config = self.get('database', {})
        
        # Default-Werte setzen
        defaults = {
            'type': 'sqlite',
            'path': '/opt/reselling-bot/data/reselling.db',
            'connection_timeout': 30,
            'journal_mode': 'WAL',
            'synchronous': 'NORMAL',
            'cache_size': 262144,
            'mmap_size': 268435456
        }
        
        for key, default_value in defaults.items():
            if key not in db_config:
                db_config[key] = default_value
        
        return db_config
    
    def get_openai_config(self) -> Dict:
        """Holt OpenAI/GPT-4o Konfiguration"""
        gpt_config = self.get('gpt_analysis', {})
        
        # API Key aus Environment
        api_key = os.getenv('OPENAI_API_KEY')
        if not api_key:
            self.logger.warning("OPENAI_API_KEY nicht in Environment gefunden")
        
        return {
            'api_key': api_key,
            'model': gpt_config.get('model', 'gpt-4o'),
            'max_tokens': gpt_config.get('max_tokens', 1000),
            'temperature': gpt_config.get('temperature', 0.3),
            'timeout': gpt_config.get('timeout', 30),
            'image_analysis': gpt_config.get('image_analysis', {}),
            'prompt_caching': gpt_config.get('prompt_caching', {})
        }
    
    def get_telegram_config(self) -> Dict:
        """Holt Telegram Bot Konfiguration"""
        telegram_config = self.get('telegram', {})
        
        # Bot Token und Chat ID aus Environment
        bot_token = os.getenv('TELEGRAM_BOT_TOKEN')
        chat_id = os.getenv('TELEGRAM_CHAT_ID')
        
        if not bot_token:
            self.logger.warning("TELEGRAM_BOT_TOKEN nicht in Environment gefunden")
        if not chat_id:
            self.logger.warning("TELEGRAM_CHAT_ID nicht in Environment gefunden")
        
        telegram_config.update({
            'bot_token': bot_token,
            'chat_id': chat_id
        })
        
        return telegram_config
    
    def get_selenium_config(self) -> Dict:
        """Holt Selenium/Chrome Konfiguration"""
        return self.get('selenium', {})
    
    def get_monitoring_config(self, platform: str) -> Dict:
        """Holt Monitoring-Konfiguration für spezifische Plattform"""
        monitoring_config = self.get('monitoring', {})
        return monitoring_config.get(platform, {})
    
    def get_memory_config(self) -> Dict:
        """Holt Memory Management Konfiguration"""
        return self.get('memory_management', {})
    
    def get_security_config(self) -> Dict:
        """Holt Sicherheits-Konfiguration"""
        return self.get('security', {})
    
    def set_config_value(self, key: str, value: Any, config_name: str = 'settings'):
        """
        Setzt Konfigurationswert (Runtime only, nicht persistent)
        
        Args:
            key: Dot-notation Key
            value: Neuer Wert
            config_name: Name der Konfigurationsdatei
        """
        if config_name not in self._configs:
            self._configs[config_name] = {}
        
        config = self._configs[config_name]
        keys = key.split('.')
        
        # Navigiere zu parent
        for k in keys[:-1]:
            if k not in config:
                config[k] = {}
            config = config[k]
        
        # Wert setzen
        config[keys[-1]] = value
        self.logger.debug(f"Konfigurationswert gesetzt: {key} = {value}")
    
    def validate_config(self) -> Dict[str, List[str]]:
        """
        Validiert alle Konfigurationen und gibt Fehler zurück
        
        Returns:
            Dict mit Fehlerliste pro Konfiguration
        """
        errors = {}
        
        # Settings validieren
        settings_errors = []
        
        # Kritische Environment Variables prüfen
        required_env_vars = ['OPENAI_API_KEY', 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID']
        for env_var in required_env_vars:
            if not os.getenv(env_var):
                settings_errors.append(f"Environment Variable {env_var} fehlt")
        
        # Database Config prüfen
        db_config = self.get_database_config()
        db_path = Path(db_config['path']).parent
        if not db_path.exists():
            settings_errors.append(f"Database-Verzeichnis existiert nicht: {db_path}")
        
        if settings_errors:
            errors['settings'] = settings_errors
        
        # Products validieren
        products_errors = []
        products = self.get_products()
        
        if not products:
            products_errors.append("Keine Produkte konfiguriert")
        else:
            for i, product in enumerate(products):
                required_fields = ['id', 'name', 'search_terms', 'price_limits']
                for field in required_fields:
                    if field not in product:
                        products_errors.append(f"Produkt {i}: Feld '{field}' fehlt")
        
        if products_errors:
            errors['products'] = products_errors
        
        # Prompts validieren
        prompts_errors = []
        prompts_config = self._configs.get('prompts', {})
        
        required_prompts = [
            ('communication_prompts', 'seller_analysis'),
            ('communication_prompts', 'phase1_interest'),
            ('communication_prompts', 'phase2_verification'),
            ('communication_prompts', 'phase3_negotiation')
        ]
        
        for category, prompt_type in required_prompts:
            if category not in prompts_config or prompt_type not in prompts_config[category]:
                prompts_errors.append(f"Prompt fehlt: {category}.{prompt_type}")
        
        if prompts_errors:
            errors['prompts'] = prompts_errors
        
        return errors
    
    def get_health_status(self) -> Dict:
        """Gibt Config-Health Status zurück"""
        errors = self.validate_config()
        
        total_errors = sum(len(error_list) for error_list in errors.values())
        
        if total_errors == 0:
            status = 'healthy'
        elif total_errors <= 2:
            status = 'warning'
        else:
            status = 'critical'
        
        return {
            'status': status,
            'total_errors': total_errors,
            'errors_by_category': errors,
            'configs_loaded': list(self._configs.keys()),
            'config_files_found': {
                name: path.exists() 
                for name, path in self.config_files.items()
            }
        }
    
    def __repr__(self):
        return f"ConfigManager(config_dir={self.config_dir})"


# Globale Config-Instanz
_config_manager = None

def get_config() -> ConfigManager:
    """Singleton Pattern für Config Manager"""
    global _config_manager
    if _config_manager is None:
        _config_manager = ConfigManager()
    return _config_manager


# Test-Funktion
def test_config_manager():
    """Test-Funktion für Config Manager"""
    config = get_config()
    
    print("=== CONFIG MANAGER TEST ===")
    
    # Health Check
    health = config.get_health_status()
    print(f"Health Status: {health}")
    
    # Settings Test
    db_timeout = config.get('database.connection_timeout', 30)
    print(f"DB Timeout: {db_timeout}")
    
    # Products Test
    products = config.get_products()
    print(f"Anzahl Produkte: {len(products)}")
    
    # OpenAI Config Test
    openai_config = config.get_openai_config()
    print(f"OpenAI Model: {openai_config['model']}")
    
    # User Agents Test
    user_agents = config.get_user_agents()
    print(f"User Agents: {len(user_agents)}")
    
    # Prompt Test
    prompt = config.get_prompt('communication_prompts', 'phase1_interest')
    print(f"Phase1 Prompt verfügbar: {prompt is not None}")


if __name__ == "__main__":
    test_config_manager()