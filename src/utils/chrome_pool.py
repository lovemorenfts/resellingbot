"""
Chrome WebDriver Pool für Memory-Optimierung
Reduziert Memory-Verbrauch durch Wiederverwendung von Chrome-Instanzen
"""

import asyncio
import logging
import time
from typing import Optional, Dict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import WebDriverException


class ChromeDriverPool:
    """
    Chrome Driver Pool für effiziente Memory-Nutzung
    Features:
    - Wiederverwendung von Chrome-Instanzen
    - Automatisches Session-Recycling
    - Memory-basiertes Cleanup
    - Thread-safe Implementation
    """
    
    def __init__(self, max_drivers: int = 1, session_timeout: int = 900):
        self.logger = logging.getLogger(__name__)
        self.max_drivers = max_drivers  # Reduziert auf 1 für VPS
        self.session_timeout = session_timeout  # 15 Minuten (war 30)
        
        # Pool-Verwaltung
        self._drivers = []  # Liste von (driver, last_used, in_use)
        self._lock = asyncio.Lock()
        
        # Statistiken
        self.total_created = 0
        self.total_reused = 0
        self.total_recycled = 0
        
        self.logger.info(f"Chrome Driver Pool initialisiert (max: {max_drivers})")
    
    def _create_chrome_options(self, user_agent: str = None) -> Options:
        """Erstellt optimierte Chrome-Optionen"""
        options = Options()
        
        # Headless für Server
        options.add_argument('--headless')
        
        # Memory-Optimierungen (aggressiver für VPS)
        options.add_argument('--no-sandbox')
        options.add_argument('--disable-dev-shm-usage')
        options.add_argument('--disable-gpu')
        options.add_argument('--disable-extensions')
        options.add_argument('--disable-images')
        # options.add_argument('--disable-javascript')  # Deaktiviert weil eBay Kleinanzeigen JS braucht
        options.add_argument('--memory-pressure-off')
        options.add_argument('--max_old_space_size=256')
        options.add_argument('--memory-pressure-off')  # Doppelt für Sicherheit
        options.add_argument('--aggressive-cache-discard')
        options.add_argument('--disable-background-networking')
        
        # Performance-Optimierungen
        options.add_argument('--disable-background-timer-throttling')
        options.add_argument('--disable-backgrounding-occluded-windows')
        options.add_argument('--disable-renderer-backgrounding')
        options.add_argument('--disable-features=TranslateUI')
        options.add_argument('--disable-ipc-flooding-protection')
        options.add_argument('--aggressive-cache-discard')
        options.add_argument('--disable-background-networking')
        
        # User-Agent
        if user_agent:
            options.add_argument(f'--user-agent={user_agent}')
        else:
            options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
        
        # Window-Size
        options.add_argument('--window-size=1366,768')
        
        return options
    
    def _create_driver(self, options: Options = None) -> webdriver.Chrome:
        """Erstellt neue Chrome-Instanz"""
        if not options:
            options = self._create_chrome_options()
        
        driver = webdriver.Chrome(options=options)
        driver.implicitly_wait(8)
        driver.set_page_load_timeout(20)
        
        self.total_created += 1
        self.logger.debug(f"Neuer Chrome Driver erstellt (Total: {self.total_created})")
        
        return driver
    
    @asynccontextmanager
    async def get_driver(self, user_agent: str = None):
        """
        Context Manager für Chrome Driver aus Pool
        Wiederverwendet existierende Driver wenn möglich
        """
        driver = None
        driver_info = None
        
        async with self._lock:
            # Suche verfügbaren Driver
            current_time = time.time()
            
            for i, (drv, last_used, in_use) in enumerate(self._drivers):
                if not in_use and (current_time - last_used) < self.session_timeout:
                    # Driver gefunden und noch gültig
                    driver = drv
                    driver_info = i
                    self._drivers[i] = (drv, current_time, True)
                    self.total_reused += 1
                    self.logger.debug(f"Driver wiederverwendet (Reused: {self.total_reused})")
                    break
            
            # Kein verfügbarer Driver - erstelle neuen
            if driver is None:
                # Prüfe ob Limit erreicht
                if len(self._drivers) >= self.max_drivers:
                    # Entferne ältesten ungenutzten Driver
                    for i, (drv, last_used, in_use) in enumerate(self._drivers):
                        if not in_use:
                            try:
                                drv.quit()
                            except:
                                pass
                            del self._drivers[i]
                            self.total_recycled += 1
                            self.logger.debug(f"Alter Driver recycled (Total: {self.total_recycled})")
                            break
                
                # Erstelle neuen Driver
                options = self._create_chrome_options(user_agent)
                driver = self._create_driver(options)
                driver_info = len(self._drivers)
                self._drivers.append((driver, current_time, True))
        
        try:
            # Clear cookies und reset für neuen Nutzer
            try:
                driver.delete_all_cookies()
                driver.execute_script("window.localStorage.clear();")
                driver.execute_script("window.sessionStorage.clear();")
            except:
                pass
            
            yield driver
            
        finally:
            # Driver wieder freigeben
            async with self._lock:
                if driver_info is not None and driver_info < len(self._drivers):
                    self._drivers[driver_info] = (driver, time.time(), False)
    
    async def cleanup_old_sessions(self):
        """Entfernt alte/ungenutzte Sessions"""
        async with self._lock:
            current_time = time.time()
            to_remove = []
            
            for i, (driver, last_used, in_use) in enumerate(self._drivers):
                if not in_use and (current_time - last_used) > self.session_timeout:
                    to_remove.append(i)
            
            # Entferne alte Driver
            for i in reversed(to_remove):
                driver, _, _ = self._drivers[i]
                try:
                    driver.quit()
                except:
                    pass
                del self._drivers[i]
                self.total_recycled += 1
            
            if to_remove:
                self.logger.info(f"Cleaned up {len(to_remove)} alte Chrome Sessions")
    
    async def cleanup_all(self):
        """Beendet alle Chrome Driver"""
        async with self._lock:
            for driver, _, _ in self._drivers:
                try:
                    driver.quit()
                except:
                    pass
            
            self._drivers.clear()
            self.logger.info(f"Chrome Pool cleanup: Created={self.total_created}, Reused={self.total_reused}, Recycled={self.total_recycled}")
    
    def get_statistics(self) -> Dict:
        """Gibt Pool-Statistiken zurück"""
        active_count = sum(1 for _, _, in_use in self._drivers if in_use)
        total_count = len(self._drivers)
        
        return {
            'active_drivers': active_count,
            'total_drivers': total_count,
            'max_drivers': self.max_drivers,
            'total_created': self.total_created,
            'total_reused': self.total_reused,
            'total_recycled': self.total_recycled,
            'reuse_rate': self.total_reused / max(1, self.total_created + self.total_reused)
        }


# Globale Pool-Instanz
_chrome_pool = None

def get_chrome_pool() -> ChromeDriverPool:
    """Gibt globale Chrome Pool Instanz zurück"""
    global _chrome_pool
    if _chrome_pool is None:
        _chrome_pool = ChromeDriverPool(max_drivers=1)  # Optimiert für VPS
    return _chrome_pool