"""
Bonavendi.de Scraper für echte Clevertronic-Marktpreise
Dynamische Preisextraktion mit speziellem Clevertronic-Filter
"""

import asyncio
import random
import time
import json
import logging
import re
import subprocess
import psutil
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from urllib.parse import urljoin, quote

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException, NoSuchElementException
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..utils.chrome_singleton import get_chrome_singleton


class BonavendiScraper:
    """
    Bonavendi.de Scraper für echte Clevertronic-Marktpreise
    Features:
    - JavaScript-basiertes Scraping für moderne Web-App
    - Clevertronic-spezifische Preisfilterung
    - Anti-Detection mit User-Agent Rotation
    - Neue Preisformel: Clevertronic - 40€ - 10€ = Max-Kaufpreis
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        
        self.logger = logging.getLogger(__name__)
        
        # Bonavendi URLs
        self.base_url = "https://www.bonavendi.de"
        self.search_products = {
            "airpods_pro_1": {
                "search_term": "Apple AirPods Pro 1. Generation",
                "alternative_terms": ["AirPods Pro MagSafe", "AirPods Pro erste Generation"]
            },
            "airpods_pro_2": {
                "search_term": "Apple AirPods Pro 2. Generation Lightning",
                "alternative_terms": ["AirPods Pro 2", "AirPods Pro zweite Generation"]
            },
            "airpods_pro_2_usbc": {
                "search_term": "Apple AirPods Pro 2. Generation USB-C",
                "alternative_terms": ["AirPods Pro USB-C", "AirPods Pro 2 USB-C"]
            },
            "nintendo_switch_v2": {
                "search_term": "Nintendo Switch Konsole V2",
                "alternative_terms": ["Nintendo Switch 2019", "Nintendo Switch verbesserte Akkulaufzeit"]
            }
        }
        
        # Chrome Singleton Setup
        self.chrome_singleton = get_chrome_singleton()
        self.driver_restart_count = 0
        self.max_driver_restarts = 3
        
        # Rate Limiting
        self.last_request_time = 0
        self.rate_limit_seconds = 5  # Bonavendi ist empfindlicher
        
        # Preisberechnungs-Konstanten
        self.profit_margin = 40  # €
        self.safety_buffer = 10  # €
        
        # Cache für Preisdaten
        self.price_cache = {}
        self.cache_duration = timedelta(hours=3)
        
    def _get_driver_context(self):
        """
        Gibt Chrome Driver Context vom Singleton zurück
        """
        return self.chrome_singleton.get_driver("bonavendi_monitor")
        options.add_argument('--disable-web-security')
        options.add_argument('--allow-running-insecure-content')
        
        # Natürlicher User-Agent
        options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
        
        # Window Size für bessere Kompatibilität
        options.add_argument('--window-size=1366,768')
        
        # Memory-Optimierungen für 1GB VPS
        options.add_argument('--memory-pressure-off')
        options.add_argument('--max_old_space_size=256')
        
        try:
            driver = webdriver.Chrome(options=options)
            driver.implicitly_wait(15)
            driver.set_page_load_timeout(45)
            
            # Anti-Detection: Remove webdriver properties
            driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            
            self.logger.info("Chrome Driver für Bonavendi initialisiert")
            return driver
            
        except Exception as e:
            self.logger.error(f"Chrome Driver Setup fehlgeschlagen: {e}")
            raise
    
    async def _rate_limit_check(self):
        """Rate-Limiting für Bonavendi (empfindlicher als andere Sites)"""
        current_time = time.time()
        time_since_last = current_time - self.last_request_time
        
        if time_since_last < self.rate_limit_seconds:
            sleep_time = self.rate_limit_seconds - time_since_last
            self.logger.debug(f"Rate limit: Warte {sleep_time:.1f}s")
            await asyncio.sleep(sleep_time)
        
        # Zusätzlicher zufälliger Delay für natürlicheres Verhalten
        random_delay = random.uniform(1, 3)
        await asyncio.sleep(random_delay)
        
        self.last_request_time = time.time()
    
    async def _restart_driver(self):
        """Legacy Methode - Chrome Singleton managed Restarts automatisch"""
        self.driver_restart_count += 1
        
        if self.driver_restart_count > self.max_driver_restarts:
            raise Exception("Maximale Anzahl Driver-Neustarts erreicht")
        
        self.logger.info(f"Chrome Singleton Restart ({self.driver_restart_count}/{self.max_driver_restarts})")
    
    async def _search_product_on_bonavendi(self, product_type: str) -> Optional[Dict]:
        """
        Sucht Produkt auf Bonavendi und extrahiert Preise direkt
        """
        await self._rate_limit_check()
        
        if product_type not in self.search_products:
            self.logger.error(f"Unbekannter Produkttyp: {product_type}")
            return None
        
        search_term = self.search_products[product_type]["search_term"]
        
        try:
            # Chrome Driver vom Singleton holen
            async with self._get_driver_context() as driver:
                # Bonavendi Verkaufen-Seite laden (nicht Hauptseite!)
                search_url = f"{self.base_url}/verkaufen/gebraucht.html"
                self.logger.info(f"Lade Bonavendi-Suchseite für: {search_term}")
                driver.get(search_url)
                
                # Warten bis Seite vollständig geladen
                await asyncio.sleep(5)
                
                # Suchfeld finden und ausfüllen
                try:
                    # Spezifischer Bonavendi-Selektor
                    search_box = WebDriverWait(driver, 15).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, ".bv-productsearch-inputfield"))
                    )
                    
                    self.logger.info(f"Suchfeld gefunden, gebe ein: {search_term}")
                    
                    # Suchterm eingeben
                    search_box.clear()
                    search_box.send_keys(search_term)
                    
                    # Such-Button finden und klicken
                    try:
                        submit_button = WebDriverWait(driver, 10).until(
                            EC.element_to_be_clickable((By.CSS_SELECTOR, ".bv-productsearch-searchbutton"))
                        )
                        submit_button.click()
                        self.logger.info("Such-Button geklickt")
                    except:
                        # Fallback: Enter drücken
                        from selenium.webdriver.common.keys import Keys
                        search_box.send_keys(Keys.RETURN)
                        self.logger.info("Enter gedrückt als Fallback")
                    
                    # Auf Ergebnisse warten
                    await asyncio.sleep(7)
                    
                    current_url = driver.current_url
                    self.logger.info(f"Suchergebnisse geladen: {current_url}")
                    
                    # Jetzt direkt die Preise extrahieren, während wir noch den driver haben
                    price_data = await self._extract_clevertronic_prices_from_page(driver)
                    return price_data
                    
                except TimeoutException:
                    self.logger.error(f"Suchfeld auf Bonavendi nicht gefunden (CSS: .bv-productsearch-inputfield)")
                    # Debug: Page Source ausgeben
                    try:
                        page_source = driver.page_source
                        if "bv-productsearch" in page_source:
                            self.logger.info("Bonavendi-Suchbereich ist auf der Seite vorhanden")
                        else:
                            self.logger.warning("Bonavendi-Suchbereich nicht auf der Seite gefunden")
                    except:
                        pass
                    return None
            
        except WebDriverException as e:
            self.logger.error(f"WebDriver Fehler bei Bonavendi-Suche für {product_type}: {e}")
            await self._restart_driver()
            return None
        except Exception as e:
            self.logger.error(f"Fehler bei Bonavendi-Suche für {product_type}: {e}")
            await self._restart_driver()
            return None
    
    async def _extract_clevertronic_prices_from_page(self, driver) -> Optional[Dict]:
        """
        Extrahiert spezifisch Clevertronic-Preise aus Bonavendi-Suchergebnissen
        Wartet auf dynamisch geladene Inhalte
        """
        try:
            # Warten auf dynamische Inhalte (Suchergebnisse)
            self.logger.info("Warte auf dynamische Suchergebnisse...")
            
            # Mehrere Versuche mit unterschiedlichen Wartezeiten
            max_wait_attempts = 3
            for attempt in range(max_wait_attempts):
                try:
                    # Warten auf Suchergebnisse (verschiedene mögliche Selektoren)
                    result_selectors = [
                        ".search-results",
                        ".result-list", 
                        ".product-results",
                        "[class*='result']",
                        "[class*='price']",
                        ".bv-result"
                    ]
                    
                    results_found = False
                    for selector in result_selectors:
                        try:
                            WebDriverWait(driver, 8).until(
                                EC.presence_of_element_located((By.CSS_SELECTOR, selector))
                            )
                            results_found = True
                            self.logger.info(f"Suchergebnisse gefunden mit Selektor: {selector}")
                            break
                        except TimeoutException:
                            continue
                    
                    if results_found:
                        break
                    
                    # Wenn keine spezifischen Selektoren gefunden, warte einfach
                    await asyncio.sleep(5 + attempt * 2)
                    
                except TimeoutException:
                    self.logger.debug(f"Attempt {attempt + 1}: Noch warten auf Suchergebnisse...")
                    continue
            
            # Zusätzliches Warten für vollständiges Laden
            await asyncio.sleep(3)
            
            # Seitencontent extrahieren
            page_source = driver.page_source
            soup = BeautifulSoup(page_source, 'html.parser')
            
            # Debug: Seiteninhalt analysieren
            page_text = soup.get_text().lower()
            self.logger.info(f"Seitenlänge: {len(page_source)} Zeichen")
            
            # Suche nach Clevertronic-Einträgen mit erweiterten Methoden
            clevertronic_entries = []
            all_prices = []
            
            # Methode 1: Direkte Text-Suche nach "clevertronic"
            clevertronic_mentions = []
            if 'clevertronic' in page_text:
                clevertronic_mentions = soup.find_all(text=re.compile(r'clevertronic', re.IGNORECASE))
                self.logger.info(f"Clevertronic-Erwähnungen gefunden: {len(clevertronic_mentions)}")
                
                for mention in clevertronic_mentions:
                    parent = mention.parent
                    if parent:
                        clevertronic_entries.append(parent)
            
            # Methode 2: Suche nach allen Preisen auf der Seite (als Fallback)
            price_patterns = [
                r'(\d+)[,.]?(\d{0,2})\s*€',
                r'€\s*(\d+)[,.]?(\d{0,2})',
                r'EUR\s*(\d+)[,.]?(\d{0,2})',
                r'(\d+)\s*Euro'
            ]
            
            for pattern in price_patterns:
                matches = re.findall(pattern, page_text)
                for match in matches:
                    if isinstance(match, tuple) and len(match) >= 2:
                        try:
                            price = float(f"{match[0]}.{match[1] or '00'}")
                            # Preise im realistischen Bereich für AirPods/Nintendo Switch
                            if 50 <= price <= 400:
                                all_prices.append(price)
                        except ValueError:
                            continue
            
            self.logger.info(f"Gefundene Preise auf Seite: {all_prices}")
            
            # Falls Clevertronic-spezifische Einträge gefunden
            if clevertronic_entries:
                self.logger.info(f"Clevertronic-Einträge gefunden: {len(clevertronic_entries)}")
                # Preise aus Clevertronic-Einträgen extrahieren (original code)
                
            # Fallback: Verwende höchsten gefundenen Preis als Referenz
            elif all_prices:
                self.logger.warning("Keine spezifischen Clevertronic-Einträge, verwende höchsten gefundenen Preis")
                max_price = max(all_prices)
                avg_price = sum(all_prices) / len(all_prices)
                
                return {
                    'clevertronic_price': max_price,
                    'average_price': avg_price,
                    'all_prices': all_prices[:5],  # Nur erste 5 zur Übersicht
                    'source': 'bonavendi_general_pricing',
                    'timestamp': datetime.now().isoformat()
                }
            
            # Falls Clevertronic-spezifische Einträge gefunden - extrahiere Preise
            if clevertronic_entries:
                extracted_prices = []
                
                for entry in clevertronic_entries:
                    # Suche nach Preisangaben in der Nähe des Clevertronic-Textes
                    entry_text = entry.get_text() if hasattr(entry, 'get_text') else str(entry)
                    
                    for pattern in price_patterns:
                        matches = re.findall(pattern, entry_text)
                        for match in matches:
                            if isinstance(match, tuple) and len(match) >= 2:
                                try:
                                    price = float(f"{match[0]}.{match[1] or '00'}")
                                    
                                    # Preise im realistischen Bereich (50-500€)
                                    if 50 <= price <= 500:
                                        extracted_prices.append(price)
                                        self.logger.info(f"Clevertronic-Preis gefunden: {price}€")
                                except ValueError:
                                    continue
                
                if extracted_prices:
                    # Höchsten Preis als Referenz nehmen (meist der "Sehr gut" Zustand)
                    max_price = max(extracted_prices)
                    avg_price = sum(extracted_prices) / len(extracted_prices)
                    
                    return {
                        'clevertronic_price': max_price,
                        'average_price': avg_price,
                        'all_prices': extracted_prices,
                        'source': 'bonavendi_clevertronic',
                        'timestamp': datetime.now().isoformat()
                    }
            
            self.logger.warning("Keine Clevertronic-Einträge und keine Preise auf Bonavendi gefunden")
            
        except Exception as e:
            self.logger.error(f"Fehler beim Extrahieren der Clevertronic-Preise: {e}")
        
        return None
    
    def calculate_max_buy_price(self, clevertronic_price: float) -> float:
        """
        Berechnet maximalen Kaufpreis mit neuer Formel:
        Max-Kaufpreis = Clevertronic-Preis - 40€ (Gewinn) - 10€ (Sicherheit)
        """
        max_buy_price = clevertronic_price - self.profit_margin - self.safety_buffer
        
        # Mindestens 50€ als absolute Untergrenze
        max_buy_price = max(max_buy_price, 50)
        
        self.logger.info(f"Preisberechnung: {clevertronic_price}€ - {self.profit_margin}€ - {self.safety_buffer}€ = {max_buy_price}€")
        
        return round(max_buy_price, 2)
    
    async def scrape_product_price(self, product_type: str) -> Optional[Dict]:
        """
        Hauptfunktion: Scrapt Clevertronic-Preis für Produkt via Bonavendi
        """
        # Cache Check
        if product_type in self.price_cache:
            cached_data = self.price_cache[product_type]
            cache_time = datetime.fromisoformat(cached_data['timestamp'])
            
            if datetime.now() - cache_time < self.cache_duration:
                self.logger.debug(f"Cache Hit für {product_type}")
                return cached_data
        
        try:
            self.logger.info(f"Starte Bonavendi-Scraping für {product_type}")
            
            # Memory Check
            self.memory_manager.check_memory_usage()
            
            # Auf Bonavendi suchen und Preise extrahieren
            price_data = await self._search_product_on_bonavendi(product_type)
            if not price_data:
                return None
            
            # Maximalen Kaufpreis berechnen
            clevertronic_price = price_data['clevertronic_price']
            max_buy_price = self.calculate_max_buy_price(clevertronic_price)
            
            # Vollständige Preisdaten zusammenstellen
            result = {
                'product_type': product_type,
                'clevertronic_price': clevertronic_price,
                'max_buy_price': max_buy_price,
                'profit_margin': self.profit_margin,
                'safety_buffer': self.safety_buffer,
                'expected_profit': clevertronic_price - max_buy_price,
                'source': 'bonavendi_clevertronic',
                'timestamp': datetime.now().isoformat(),
                'raw_data': price_data
            }
            
            # Cache Update
            self.price_cache[product_type] = result
            
            # Datenbank Update
            await self.db.save_price_data(result)
            
            self.logger.info(f"Bonavendi-Preis erfolgreich: {product_type} → {clevertronic_price}€ (Max-Kauf: {max_buy_price}€)")
            
            return result
            
        except Exception as e:
            self.logger.error(f"Fehler beim Bonavendi-Scraping für {product_type}: {e}")
            await self.error_handler.handle_error(e, f"bonavendi_scraping_{product_type}")
        
        return None
    
    async def scrape_all_products(self) -> Dict[str, Dict]:
        """Scrapt alle konfigurierten Produkte von Bonavendi"""
        results = {}
        
        for product_type in self.search_products.keys():
            try:
                self.logger.info(f"Bonavendi-Scraping für {product_type}")
                
                price_data = await self.scrape_product_price(product_type)
                
                if price_data:
                    results[product_type] = price_data
                else:
                    self.logger.warning(f"Keine Bonavendi-Preise für {product_type}")
                
                # Pause zwischen Produkten
                await asyncio.sleep(random.uniform(3, 7))
                
            except Exception as e:
                self.logger.error(f"Fehler bei {product_type}: {e}")
                continue
        
        self.logger.info(f"Bonavendi-Scraping abgeschlossen: {len(results)} Produkte erfolgreich")
        return results
    
    def get_statistics(self) -> Dict:
        """Gibt Scraper-Statistiken zurück"""
        return {
            'cached_products': len(self.price_cache),
            'driver_restarts': self.driver_restart_count,
            'profit_margin': self.profit_margin,
            'safety_buffer': self.safety_buffer,
            'rate_limit_seconds': self.rate_limit_seconds
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health-Status zurück"""
        return {
            'status': 'healthy' if self.driver_restart_count < self.max_driver_restarts else 'warning',
            'driver_active': True,  # Chrome Singleton ist immer verfügbar
            'cache_size': len(self.price_cache),
            'last_request': self.last_request_time
        }
    
    async def cleanup(self):
        """Cleanup-Routine"""
        try:
            # Chrome Singleton cleanup passiert automatisch
            
            self.price_cache.clear()
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("Bonavendi Scraper Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Cleanup Fehler: {e}")


# Test-Funktion
async def test_bonavendi_scraper():
    """Test-Funktion für Bonavendi Scraper"""
    scraper = BonavendiScraper()
    
    try:
        # Test einzelnes Produkt
        result = await scraper.scrape_product_price('airpods_pro_2')
        
        if result:
            print(f"SUCCESS: {result}")
        else:
            print("FAILED: Keine Preise gefunden")
        
        # Statistiken
        stats = scraper.get_statistics()
        print(f"Stats: {stats}")
        
    except Exception as e:
        print(f"Test fehlgeschlagen: {e}")
    
    finally:
        await scraper.cleanup()


if __name__ == "__main__":
    asyncio.run(test_bonavendi_scraper())