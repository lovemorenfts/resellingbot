"""
Chrome Driver Singleton für Memory-Optimierung auf 1GB VPS
Stellt sicher, dass nur eine Chrome-Instanz gleichzeitig läuft
"""

import asyncio
import logging
import time
import os
import psutil
from typing import Optional, Dict, List
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.common.exceptions import WebDriverException, SessionNotCreatedException


class ChromeDriverSingleton:
    """
    Singleton Chrome Driver für extreme Memory-Optimierung
    - Nur EINE Chrome-Instanz systemweit
    - Aggressives Memory-Management
    - Automatisches Cleanup bei Crashes
    - Queue-System für sequenzielle Nutzung
    """
    
    _instance = None
    _lock = asyncio.Lock()
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ChromeDriverSingleton, cls).__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
            
        self.logger = logging.getLogger(__name__)
        
        # Singleton State
        self._driver = None
        self._driver_lock = asyncio.Lock()
        self._usage_queue = asyncio.Queue()
        self._current_user = None
        self._driver_created_at = None
        self._last_cleanup = time.time()
        
        # Configuration
        self.max_session_duration = 900  # 15 Minuten max Session
        self.idle_timeout = 300  # 5 Minuten Idle = Cleanup
        self.memory_threshold_mb = 200  # Für 2GB Server
        
        # Statistics
        self.stats = {
            'total_sessions': 0,
            'crashes': 0,
            'memory_cleanups': 0,
            'successful_operations': 0
        }
        
        self._initialized = True
        self.logger.info("Chrome Driver Singleton initialisiert")
    
    def _create_chrome_options(self) -> Options:
        """Erstellt extreme Memory-optimierte Chrome-Optionen"""
        options = Options()
        
        # Headless ist Pflicht für Server
        options.add_argument('--headless')
        
        # Extreme Memory-Optimierungen für 1GB VPS
        options.add_argument('--no-sandbox')
        options.add_argument('--disable-dev-shm-usage')
        options.add_argument('--disable-gpu')
        options.add_argument('--disable-extensions')
        options.add_argument('--disable-images')
        # options.add_argument('--disable-javascript')  # eBay Kleinanzeigen braucht JS
        options.add_argument('--disable-plugins')
        options.add_argument('--disable-software-rasterizer')
        
        # Memory Limits - optimiert für 2GB Server
        options.add_argument('--memory-pressure-off')
        options.add_argument('--max_old_space_size=256')  # Für 2GB Server
        options.add_argument('--js-flags="--max-old-space-size=256"')
        options.add_argument('--max-heap-size=256')
        
        # Disable Features für weniger Memory
        options.add_argument('--disable-background-networking')
        options.add_argument('--disable-background-timer-throttling')
        options.add_argument('--disable-backgrounding-occluded-windows')
        options.add_argument('--disable-renderer-backgrounding')
        options.add_argument('--disable-features=TranslateUI,BlinkGenPropertyTrees')
        options.add_argument('--disable-ipc-flooding-protection')
        options.add_argument('--disable-breakpad')
        options.add_argument('--disable-client-side-phishing-detection')
        options.add_argument('--disable-component-extensions-with-background-pages')
        options.add_argument('--disable-default-apps')
        options.add_argument('--disable-features=site-per-process')
        
        # Disk Cache deaktivieren
        options.add_argument('--disable-application-cache')
        options.add_argument('--disk-cache-size=0')
        options.add_argument('--media-cache-size=0')
        options.add_argument('--disable-lru-snapshot-cache')
        
        # Process Limits - Optimiert aber stabil
        options.add_argument('--renderer-process-limit=1')
        # Single-process ist zu instabil, stattdessen andere Optimierungen
        options.add_argument('--disable-site-isolation-trials')
        options.add_argument('--disable-web-security')  # Nur für Scraping OK
        options.add_argument('--disable-blink-features=AutomationControlled')
        options.add_argument('--disable-logging')
        options.add_argument('--disable-permissions-api')
        options.add_argument('--disable-notifications')
        
        # Window Size für 2GB Server
        options.add_argument('--window-size=800,600')
        
        # User Agent
        options.add_argument('--user-agent=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
        
        # Page Load Optimierungen
        options.add_experimental_option('prefs', {
            'profile.default_content_setting_values': {
                'images': 2,  # Bilder blockieren
                'plugins': 2,  # Plugins blockieren
                'popups': 2,  # Popups blockieren
                'geolocation': 2,  # Geo blockieren
                'notifications': 2,  # Notifications blockieren
                'media_stream': 2,  # Media streams blockieren
                'javascript': 1  # JS erlauben (für eBay Kleinanzeigen nötig)
            }
        })
        
        # Timeouts erhöhen für Login-Prozess
        options.add_argument('--disable-hang-monitor')
        options.add_argument('--disable-prompt-on-repost')
        
        return options
    
    async def _kill_existing_chrome_processes(self):
        """Beendet alle existierenden Chrome-Prozesse"""
        try:
            killed_count = 0
            
            for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
                try:
                    # Chrome/Chromium Prozesse finden
                    if proc.info['name'] and 'chrome' in proc.info['name'].lower():
                        proc.terminate()
                        killed_count += 1
                        await asyncio.sleep(0.1)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            
            if killed_count > 0:
                self.logger.info(f"Beendete {killed_count} Chrome-Prozesse")
                await asyncio.sleep(1)  # Zeit zum Aufräumen
                
        except Exception as e:
            self.logger.error(f"Fehler beim Chrome-Cleanup: {e}")
    
    async def _check_memory_usage(self) -> float:
        """Prüft aktuellen Memory-Verbrauch von Chrome"""
        try:
            if not self._driver:
                return 0.0
                
            total_memory = 0
            chrome_pids = []
            
            # Chrome Driver PID
            try:
                chrome_pids.append(self._driver.service.process.pid)
            except:
                pass
            
            # Alle Chrome-Prozesse finden
            for proc in psutil.process_iter(['pid', 'name', 'memory_info']):
                try:
                    if 'chrome' in proc.info['name'].lower():
                        memory_mb = proc.info['memory_info'].rss / 1024 / 1024
                        total_memory += memory_mb
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            
            return total_memory
            
        except Exception as e:
            self.logger.error(f"Memory Check Fehler: {e}")
            return 0.0
    
    async def _create_driver(self) -> webdriver.Chrome:
        """Erstellt neue Chrome-Instanz mit Memory-Checks"""
        try:
            # Erst alle alten Chrome-Prozesse beenden
            await self._kill_existing_chrome_processes()
            
            # Memory vor Start prüfen
            available_memory = psutil.virtual_memory().available / 1024 / 1024
            if available_memory < 200:  # Weniger als 200MB frei
                self.logger.warning(f"Wenig Memory verfügbar: {available_memory:.0f}MB")
                # Garbage Collection forcieren
                import gc
                gc.collect()
                await asyncio.sleep(1)
            
            # Chrome Options
            options = self._create_chrome_options()
            
            # Service mit Logging
            service = Service(log_path='/opt/reselling-bot/logs/chromedriver.log')
            
            # Driver erstellen
            driver = webdriver.Chrome(service=service, options=options)
            
            # Timeouts setzen - erhöht für Login-Prozess
            driver.implicitly_wait(15)
            driver.set_page_load_timeout(60)
            driver.set_script_timeout(60)
            
            # Anti-Detection
            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            
            self.stats['total_sessions'] += 1
            self._driver_created_at = datetime.now()
            
            self.logger.info(f"Chrome Driver erstellt (Session #{self.stats['total_sessions']})")
            
            return driver
            
        except SessionNotCreatedException as e:
            self.logger.error(f"Chrome Session konnte nicht erstellt werden: {e}")
            self.stats['crashes'] += 1
            raise
        except Exception as e:
            self.logger.error(f"Chrome Driver Erstellung fehlgeschlagen: {e}")
            self.stats['crashes'] += 1
            raise
    
    async def _cleanup_driver(self, force: bool = False):
        """Räumt Chrome Driver auf"""
        try:
            if self._driver:
                try:
                    # Screenshots/Logs vor Cleanup
                    if not force:
                        try:
                            self._driver.save_screenshot(f"/opt/reselling-bot/debug/cleanup_{int(time.time())}.png")
                        except:
                            pass
                    
                    # Driver beenden
                    self._driver.quit()
                except Exception as e:
                    self.logger.debug(f"Driver Quit Fehler: {e}")
                finally:
                    self._driver = None
                    self._current_user = None
                    self._driver_created_at = None
            
            # Chrome-Prozesse aufräumen
            await self._kill_existing_chrome_processes()
            
            self.stats['memory_cleanups'] += 1
            self._last_cleanup = time.time()
            
            # Garbage Collection
            import gc
            gc.collect()
            
            self.logger.info("Chrome Driver Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Cleanup Fehler: {e}")
    
    @asynccontextmanager
    async def get_driver(self, user_id: str = "default"):
        """
        Context Manager für exklusiven Chrome-Zugriff
        
        Args:
            user_id: Identifikation des Nutzers (für Logging)
        """
        driver = None
        acquired = False
        
        try:
            # Exklusiver Zugriff
            self.logger.debug(f"Chrome-Anfrage von {user_id}")
            async with self._driver_lock:
                acquired = True
                self._current_user = user_id
                
                # Memory Check
                memory_usage = await self._check_memory_usage()
                if memory_usage > self.memory_threshold_mb:
                    self.logger.warning(f"Memory-Limit überschritten: {memory_usage:.0f}MB")
                    await self._cleanup_driver(force=True)
                
                # Session Age Check
                if self._driver and self._driver_created_at:
                    age = (datetime.now() - self._driver_created_at).total_seconds()
                    if age > self.max_session_duration:
                        self.logger.info(f"Session zu alt ({age:.0f}s), erstelle neue")
                        await self._cleanup_driver()
                
                # Driver erstellen falls nötig
                if not self._driver:
                    self._driver = await self._create_driver()
                
                driver = self._driver
                
                # Clear state für neuen Nutzer
                try:
                    driver.delete_all_cookies()
                    driver.execute_script("window.localStorage.clear();")
                    driver.execute_script("window.sessionStorage.clear();")
                except:
                    pass
                
                yield driver
                
                self.stats['successful_operations'] += 1
                
        except Exception as e:
            self.logger.error(f"Chrome Driver Fehler für {user_id}: {e}")
            if driver:
                await self._cleanup_driver(force=True)
            raise
            
        finally:
            if acquired:
                self._current_user = None
                
                # Idle Cleanup Check
                await self._check_idle_cleanup()
    
    async def _check_idle_cleanup(self):
        """Prüft ob Driver idle ist und cleanup nötig"""
        try:
            if not self._driver:
                return
                
            # Wenn niemand wartet, starte Idle Timer
            if self._usage_queue.empty():
                self.logger.debug("Starte Idle Cleanup Timer")
                await asyncio.sleep(self.idle_timeout)
                
                # Nochmal prüfen ob immer noch idle
                if self._usage_queue.empty() and not self._current_user:
                    self.logger.info("Chrome idle timeout - Cleanup")
                    await self._cleanup_driver()
                    
        except Exception as e:
            self.logger.error(f"Idle Cleanup Check Fehler: {e}")
    
    def get_statistics(self) -> Dict:
        """Gibt Singleton-Statistiken zurück"""
        memory_usage = 0
        try:
            if self._driver:
                memory_usage = asyncio.create_task(self._check_memory_usage()).result()
        except:
            pass
            
        return {
            'driver_active': self._driver is not None,
            'current_user': self._current_user,
            'memory_usage_mb': memory_usage,
            'total_sessions': self.stats['total_sessions'],
            'crashes': self.stats['crashes'],
            'memory_cleanups': self.stats['memory_cleanups'],
            'successful_operations': self.stats['successful_operations'],
            'uptime_seconds': (datetime.now() - self._driver_created_at).total_seconds() if self._driver_created_at else 0
        }
    
    async def force_cleanup(self):
        """Erzwingt kompletten Cleanup"""
        self.logger.warning("Force Cleanup ausgelöst")
        await self._cleanup_driver(force=True)
    
    async def health_check(self) -> Dict:
        """Prüft Health Status des Singleton"""
        try:
            memory_usage = await self._check_memory_usage()
            available_memory = psutil.virtual_memory().available / 1024 / 1024
            
            status = 'healthy'
            issues = []
            
            if memory_usage > self.memory_threshold_mb:
                status = 'warning'
                issues.append(f"Chrome nutzt zu viel Memory: {memory_usage:.0f}MB")
            
            if available_memory < 100:
                status = 'critical'
                issues.append(f"Sehr wenig freier Speicher: {available_memory:.0f}MB")
            
            if self.stats['crashes'] > 5:
                status = 'warning'
                issues.append(f"Viele Crashes: {self.stats['crashes']}")
            
            return {
                'status': status,
                'issues': issues,
                'memory_usage_mb': memory_usage,
                'available_memory_mb': available_memory,
                'driver_active': self._driver is not None
            }
            
        except Exception as e:
            return {
                'status': 'error',
                'issues': [str(e)],
                'driver_active': False
            }


# Globale Singleton-Instanz
_chrome_singleton = None


def get_chrome_singleton() -> ChromeDriverSingleton:
    """Gibt globale Chrome Singleton Instanz zurück"""
    global _chrome_singleton
    if _chrome_singleton is None:
        _chrome_singleton = ChromeDriverSingleton()
    return _chrome_singleton


# Test-Funktion
async def test_singleton():
    """Test-Funktion für Chrome Singleton"""
    singleton = get_chrome_singleton()
    
    try:
        # Test 1: Einfacher Driver-Zugriff
        print("Test 1: Einfacher Zugriff...")
        async with singleton.get_driver("test_user_1") as driver:
            driver.get("https://www.example.com")
            print(f"Titel: {driver.title}")
            await asyncio.sleep(2)
        
        # Test 2: Concurrent Access (sollte warten)
        print("\nTest 2: Concurrent Access...")
        async def access_driver(user_id: str):
            async with singleton.get_driver(user_id) as driver:
                print(f"{user_id} hat Zugriff")
                await asyncio.sleep(3)
                print(f"{user_id} fertig")
        
        await asyncio.gather(
            access_driver("user_a"),
            access_driver("user_b")
        )
        
        # Test 3: Statistics
        print("\nTest 3: Statistiken...")
        stats = singleton.get_statistics()
        print(f"Statistiken: {stats}")
        
        # Test 4: Health Check
        print("\nTest 4: Health Check...")
        health = await singleton.health_check()
        print(f"Health: {health}")
        
    finally:
        await singleton.force_cleanup()


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    asyncio.run(test_singleton())