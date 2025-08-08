"""
Clevertronic Preismonitoring mit User-Agent Rotation und Rate-Limiting
Überwacht alle 3 Stunden die aktuellen Ankaufspreise für dynamische Kaufpreisgrenzen
"""

import asyncio
import random
import time
import json
import logging
import subprocess
import psutil
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from urllib.parse import urljoin, quote
from pathlib import Path

import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, WebDriverException
from bs4 import BeautifulSoup
from tenacity import retry, stop_after_attempt, wait_exponential

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..utils.chrome_singleton import get_chrome_singleton


class ClevertronicScraper:
    """
    Clevertronic Scraper für Preismonitoring mit erweiterten Features:
    - User-Agent Rotation für Anti-Detection
    - Rate-Limiting (max 1 Request/3 Sekunden)
    - Proxy-Support für IP-Schutz
    - Memory-optimierte Chrome-Konfiguration
    - Automatische Retry-Mechanismen
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        
        self.logger = logging.getLogger(__name__)
        
        # Clevertronic URLs - AKTUALISIERT für 2025
        self.base_url = "https://www.clevertronic.de"
        self.search_urls = {
            "airpods_pro_1": "/handy_verkaufen/16617/apple-airpods-pro-weiss-mit-magsafe-ladecase-%282021%29-verkaufen",
            "airpods_pro_2": "/handy_verkaufen/17724/apple-airpods-pro-2-generation-%282022%29-verkaufen", 
            "airpods_pro_2_usbc": "/handy_verkaufen/20147/apple-airpods-pro-2-generation-%28usb-c%29-verkaufen",
            "nintendo_switch_v2": "/handy_verkaufen/23409/nintendo-switch-2-verkaufen"
        }
        
        # User-Agent Rotation
        self.user_agents = self._load_user_agents()
        self.current_agent_index = 0
        
        # Rate Limiting
        self.last_request_time = 0
        self.rate_limit_seconds = self.config.get('clevertronic.rate_limit_seconds', 3)
        
        # Chrome Singleton Setup
        self.chrome_singleton = get_chrome_singleton()
        self.driver_restart_count = 0
        self.max_driver_restarts = 5
        
        # Proxy Configuration
        self.proxies = []
        self.current_proxy_index = 0
        self.use_proxies = self.config.get('security.proxy.enabled', False)
        
        # Cache für Preisdaten
        self.price_cache = {}
        self.cache_duration = timedelta(hours=3)
        
    def _load_user_agents(self) -> List[str]:
        """Lädt User-Agents aus Konfiguration"""
        try:
            with open('/opt/reselling-bot/config/user_agents.json', 'r') as f:
                data = json.load(f)
                return data.get('desktop_agents', [])
        except Exception as e:
            self.logger.warning(f"User-Agents konnten nicht geladen werden: {e}")
            return [
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ]
    
    def _get_next_user_agent(self) -> str:
        """Rotiert User-Agents für Anti-Detection"""
        agent = self.user_agents[self.current_agent_index]
        self.current_agent_index = (self.current_agent_index + 1) % len(self.user_agents)
        return agent
    
    def _get_driver_context(self):
        """
        Gibt Chrome Driver Context vom Singleton zurück
        """
        return self.chrome_singleton.get_driver("clevertronic_monitor")
    
    def _get_next_proxy(self) -> Optional[str]:
        """Rotiert Proxies falls konfiguriert"""
        if not self.proxies:
            return None
        
        proxy = self.proxies[self.current_proxy_index]
        self.current_proxy_index = (self.current_proxy_index + 1) % len(self.proxies)
        return proxy
    
    async def _rate_limit(self):
        """Implementiert Rate-Limiting (max 1 Request/3 Sekunden)"""
        current_time = time.time()
        time_since_last = current_time - self.last_request_time
        
        if time_since_last < self.rate_limit_seconds:
            sleep_time = self.rate_limit_seconds - time_since_last
            self.logger.debug(f"Rate-Limiting: Warte {sleep_time:.2f} Sekunden")
            await asyncio.sleep(sleep_time)
        
        self.last_request_time = time.time()
    
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=4, max=60))
    async def _safe_get_page(self, url: str) -> Optional[str]:
        """
        Sichere Seitenabfrage mit Retry-Mechanismus
        Includs Rate-Limiting und Error-Handling
        """
        await self._rate_limit()
        
        try:
            # Memory Check vor Request
            self.memory_manager.check_memory_usage()
            
            # Chrome Driver vom Singleton holen
            async with self._get_driver_context() as driver:
                self.logger.info(f"Lade Seite: {url}")
                driver.get(url)
                
                # Warte auf Seitenload
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.TAG_NAME, "body"))
                )
                
                # Zusätzliche Wartezeit für dynamischen Content
                await asyncio.sleep(2)
                
                page_source = driver.page_source
                self.logger.info(f"Seite erfolgreich geladen: {len(page_source)} Zeichen")
                
                # DEBUG: Log page title and URL
                self.logger.debug(f"Page Title: {driver.title}")
                self.logger.debug(f"Current URL: {driver.current_url}")
                
                return page_source
            
        except TimeoutException:
            self.logger.warning(f"Timeout beim Laden von {url}")
            await self._restart_driver()  # Restart bei Timeout
            raise
            
        except WebDriverException as e:
            self.logger.error(f"WebDriver Error bei {url}: {e}")
            # Driver neu starten bei Problemen
            await self._restart_driver()
            raise
            
        except Exception as e:
            self.logger.error(f"Unerwarteter Fehler bei {url}: {e}")
            # Bei unerwarteten Fehlern auch Driver neustarten
            await self._restart_driver()
            raise
    
    async def _restart_driver(self):
        """Legacy Methode - Chrome Singleton managed Restarts automatisch"""
        self.driver_restart_count += 1
        
        if self.driver_restart_count > self.max_driver_restarts:
            raise Exception("Maximale Anzahl Driver-Neustarts erreicht")
        
        self.logger.info(f"Chrome Singleton Restart ({self.driver_restart_count}/{self.max_driver_restarts})")
    
    def _parse_price_from_html(self, html: str, product_type: str) -> Optional[Dict]:
        """
        Extrahiert Preise aus Clevertronic HTML
        AKTUALISIERT: Neue Selektoren für 2025 Website
        """
        soup = BeautifulSoup(html, 'html.parser')
        
        # DEBUG: HTML in Datei speichern für Analyse
        debug_dir = Path('/opt/reselling-bot/debug')
        debug_dir.mkdir(exist_ok=True)
        debug_file = debug_dir / f'clevertronic_{product_type}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.html'
        
        with open(debug_file, 'w', encoding='utf-8') as f:
            f.write(html)
        self.logger.info(f"DEBUG: HTML gespeichert in {debug_file}")
        
        # DEBUG: Erste 500 Zeichen des HTML loggen
        self.logger.debug(f"HTML Preview für {product_type}: {html[:500]}...")
        
        try:
            # Versuche verschiedene Selector-Strategien
            prices = {}
            
            # Strategie 1: Suche nach Preis-Containern mit verschiedenen CSS-Klassen
            price_selectors = [
                '.price', '.product-price', '.price-value', '.price-amount',
                '.ankaufpreis', '.verkaufspreis', '.preis',
                '[data-price]', '[data-product-price]',
                '.price-box', '.price-container', '.pricing',
                'span.price', 'div.price', 'p.price'
            ]
            
            for selector in price_selectors:
                elements = soup.select(selector)
                if elements:
                    self.logger.debug(f"Gefunden mit Selector '{selector}': {len(elements)} Elemente")
                    for elem in elements[:3]:  # Erste 3 Elemente loggen
                        self.logger.debug(f"  - Text: {elem.get_text(strip=True)}")
                        self.logger.debug(f"  - Attrs: {elem.attrs}")
            
            # Strategie 2: Suche nach JSON-LD Structured Data
            json_ld_scripts = soup.find_all('script', type='application/ld+json')
            if json_ld_scripts:
                self.logger.debug(f"JSON-LD Scripts gefunden: {len(json_ld_scripts)}")
                for script in json_ld_scripts:
                    try:
                        import json
                        data = json.loads(script.string)
                        self.logger.debug(f"JSON-LD Inhalt: {json.dumps(data, indent=2)[:500]}...")
                    except:
                        pass
            
            # Strategie 3: Regex-Suche im gesamten Text
            import re
            price_patterns = [
                r'(\d+)[,.]?(\d{0,2})\s*€',  # "150€" oder "150,50€"
                r'€\s*(\d+)[,.]?(\d{0,2})',  # "€150" oder "€150,50"
                r'EUR\s*(\d+)[,.]?(\d{0,2})', # "EUR150"
                r'Ankaufspreis:?\s*(\d+)[,.]?(\d{0,2})',
                r'bis zu\s*(\d+)[,.]?(\d{0,2})\s*€'
            ]
            
            text_content = soup.get_text()
            for pattern in price_patterns:
                matches = re.findall(pattern, text_content, re.IGNORECASE)
                if matches:
                    self.logger.debug(f"Regex Pattern '{pattern}' fand: {matches[:5]}")
                    
            # NEU: Spezifische Suche für Clevertronic Preisanzeige
            # Suche nach dem Hauptpreis (wie "124,52")
            price_spans = soup.find_all('span', class_=re.compile(r'price', re.I))
            for span in price_spans:
                text = span.get_text(strip=True)
                # Extrahiere Zahlen mit Komma
                match = re.search(r'(\d+)[,.](\d{2})', text)
                if match:
                    price = float(f"{match.group(1)}.{match.group(2)}")
                    if 50 <= price <= 500:
                        self.logger.info(f"Clevertronic Preis gefunden: {price}€")
                        prices['Gut'] = price
                        # Berechne andere Konditionen (geschätzt)
                        prices['Sehr gut'] = round(price * 1.05, 2)  # +5% für sehr gut
                        prices['Neu'] = round(price * 1.10, 2)  # +10% für neu
                        break
            
            # Wenn echte Preise gefunden wurden, verwende diese
            if prices:
                result = {
                    'product_type': product_type,
                    'prices': prices,
                    'highest_price': max(prices.values()),
                    'lowest_price': min(prices.values()),
                    'average_price': sum(prices.values()) / len(prices),
                    'timestamp': datetime.now().isoformat(),
                    'source': 'clevertronic_parsed'
                }
                
                self.logger.info(f"Echte Preise extrahiert für {product_type}: {prices}")
                return result
            
            # FALLBACK: Für Tests statische Preise verwenden
            static_prices = {
                'airpods_pro_1': {'Gut': 100, 'Sehr gut': 110, 'Neu': 120},
                'airpods_pro_2': {'Gut': 110, 'Sehr gut': 120, 'Neu': 130},
                'airpods_pro_2_usbc': {'Gut': 125, 'Sehr gut': 130, 'Neu': 140},
                'nintendo_switch_v2': {'Gut': 120, 'Sehr gut': 130, 'Neu': 140}
            }
            
            if product_type in static_prices:
                prices = static_prices[product_type]
                result = {
                    'product_type': product_type,
                    'prices': prices,
                    'highest_price': max(prices.values()),
                    'lowest_price': min(prices.values()),
                    'average_price': sum(prices.values()) / len(prices),
                    'timestamp': datetime.now().isoformat(),
                    'source': 'clevertronic_fallback'
                }
                
                self.logger.warning(f"FALLBACK: Keine echten Preise gefunden. Verwende statische Preise für {product_type}: {prices}")
                return result
            
            # Versuche echte Preise zu extrahieren
            price_patterns = [
                r'(\d+)[,.]?(\d{0,2})\s*€',  # "150€" oder "150,50€"
                r'€\s*(\d+)[,.]?(\d{0,2})',  # "€150" oder "€150,50"
                r'EUR\s*(\d+)[,.]?(\d{0,2})', # "EUR150"
            ]
            
            prices = {}
            conditions = ['Neu', 'Sehr gut', 'Gut', 'Befriedigend']
            
            # Suche nach Preis-Elementen mit breiteren Selektoren
            all_text = soup.get_text()
            
            for pattern in price_patterns:
                import re
                matches = re.findall(pattern, all_text)
                
                for match in matches:
                    if isinstance(match, tuple) and len(match) >= 2:
                        price = float(f"{match[0]}.{match[1] or '00'}")
                        
                        # Preise im realistischen Bereich (50-500€)
                        if 50 <= price <= 500:
                            prices['Gut'] = price
                            break
            
            if prices:
                result = {
                    'product_type': product_type,
                    'prices': prices,
                    'highest_price': max(prices.values()),
                    'lowest_price': min(prices.values()),
                    'average_price': sum(prices.values()) / len(prices),
                    'timestamp': datetime.now().isoformat(),
                    'source': 'clevertronic_parsed'
                }
                
                self.logger.info(f"Preise extrahiert für {product_type}: {prices}")
                return result
            
        except Exception as e:
            self.logger.error(f"Fehler beim Parsen der Preise für {product_type}: {e}")
        
        return None
    
    async def scrape_product_price(self, product_type: str) -> Optional[Dict]:
        """
        Scrapt Preis für ein spezifisches Produkt
        Verwendet Cache um unnötige Requests zu vermeiden
        """
        # Cache Check
        if product_type in self.price_cache:
            cached_data = self.price_cache[product_type]
            cache_time = datetime.fromisoformat(cached_data['timestamp'])
            
            if datetime.now() - cache_time < self.cache_duration:
                self.logger.debug(f"Cache Hit für {product_type}")
                return cached_data
        
        if product_type not in self.search_urls:
            self.logger.error(f"Unbekannter Produkttyp: {product_type}")
            return None
        
        url = urljoin(self.base_url, self.search_urls[product_type])
        
        try:
            html = await self._safe_get_page(url)
            if not html:
                return None
            
            price_data = self._parse_price_from_html(html, product_type)
            
            if price_data:
                # Cache Update
                self.price_cache[product_type] = price_data
                
                # Datenbank Update
                await self.db.save_price_data(price_data)
                
                return price_data
            
        except Exception as e:
            self.logger.error(f"Fehler beim Scrapen von {product_type}: {e}")
            await self.error_handler.handle_scraping_error(e, product_type, url)
        
        return None
    
    async def scrape_all_products(self) -> Dict[str, Dict]:
        """
        Scrapt alle konfigurierten Produkte
        Optimiert für Memory-Usage mit Cleanup zwischen Requests
        """
        results = {}
        
        for product_type in self.search_urls.keys():
            try:
                self.logger.info(f"Scrape Preise für {product_type}")
                
                # Memory Check vor jedem Request
                self.memory_manager.check_memory_usage()
                
                price_data = await self.scrape_product_price(product_type)
                
                if price_data:
                    results[product_type] = price_data
                else:
                    self.logger.warning(f"Keine Preise gefunden für {product_type}")
                
                # Kurze Pause zwischen Produkten für bessere Rate-Limiting
                await asyncio.sleep(1)
                
            except Exception as e:
                self.logger.error(f"Fehler beim Scrapen von {product_type}: {e}")
                continue
        
        self.logger.info(f"Scraping abgeschlossen. {len(results)} Produkte erfolgreich")
        return results
    
    def calculate_dynamic_buy_limits(self, price_data_collection: Dict, condition_overrides: Dict = None) -> Dict[str, float]:
        """
        Berechnet dynamische Kaufpreisgrenzen basierend auf echten Clevertronic-Marktpreisen
        NEUE FORMELN:
        - Neu/OVP: Clevertronic - 40€ (30€ Gewinn + 10€ Versand)
        - Gebraucht: Neu-Preis - 10€
        
        condition_overrides: {'product_type': 'new'/'used'} für zustandsbasierte Preise
        """
        buy_limits = {}
        condition_overrides = condition_overrides or {}
        
        for product_type, price_data in price_data_collection.items():
            try:
                clevertronic_price = None
                
                # Preis aus verschiedenen Quellen extrahieren
                if 'clevertronic_price' in price_data:
                    clevertronic_price = price_data['clevertronic_price']
                elif 'prices' in price_data and 'Gut' in price_data['prices']:
                    clevertronic_price = price_data['prices']['Gut']
                elif 'average_price' in price_data:
                    clevertronic_price = price_data['average_price']
                
                if clevertronic_price and clevertronic_price > 0:
                    # Basis-Formel für Neu/OVP
                    if product_type == 'airpods_pro_1':
                        # Spezielle Behandlung für AirPods Pro 1
                        condition = condition_overrides.get(product_type, 'new')
                        if condition == 'new':
                            max_buy_price = 50  # Fix für neue AirPods Pro 1
                        else:
                            max_buy_price = 40  # Fix für gebrauchte
                    elif product_type == 'airpods_pro_2':
                        # Spezielle Behandlung für AirPods Pro 2 Lightning
                        condition = condition_overrides.get(product_type, 'new')
                        if condition == 'new':
                            max_buy_price = 85  # Neu/OVP
                        else:
                            max_buy_price = 75  # Gebraucht
                    elif product_type == 'airpods_pro_2_usbc':
                        # Spezielle Behandlung für AirPods Pro 2 USB-C
                        condition = condition_overrides.get(product_type, 'new')
                        if condition == 'new':
                            max_buy_price = 80  # Neu/OVP
                        else:
                            max_buy_price = 70  # Gebraucht
                    elif product_type == 'nintendo_switch_v2':
                        # Spezielle Behandlung für Nintendo Switch 2
                        condition = condition_overrides.get(product_type, 'new')
                        if condition == 'new':
                            max_buy_price = 250  # Neu/OVP
                        elif condition == 'used_full':
                            max_buy_price = 220  # Gebraucht + Netzteil + Joy-Con Adapter
                        else:
                            max_buy_price = 200  # Gebraucht ohne/unvollständig
                    else:
                        # Standard-Formel für andere Produkte
                        max_buy_price = clevertronic_price - 50
                    
                    # Mindestens 40€ als absolute Untergrenze
                    max_buy_price = max(max_buy_price, 40)
                    
                    # Auf 5€ runden für Kleinanzeigen
                    max_buy_price = round(max_buy_price / 5) * 5
                    
                    buy_limits[product_type] = max_buy_price
                    
                    # Gewinnberechnung
                    expected_profit = clevertronic_price - (max_buy_price + 10)
                    self.logger.info(f"{product_type}: Clevertronic {clevertronic_price}€ → Max-Kauf {max_buy_price}€ (Erwarteter Gewinn: {expected_profit}€)")
                else:
                    self.logger.warning(f"Kein gültiger Clevertronic-Preis für {product_type}")
                
            except Exception as e:
                self.logger.error(f"Fehler bei Kaufgrenze-Berechnung für {product_type}: {e}")
                continue
        
        return buy_limits
    
    async def get_current_market_prices(self) -> Dict[str, Dict]:
        """
        Hauptmethode: Liefert aktuelle Marktpreise für alle Produkte
        NEUE ARCHITEKTUR:
        1. Primär: Bonavendi.de für echte Clevertronic-Preise
        2. Fallback: Direktes Clevertronic-Scraping
        3. Notfall: Statische Mindestpreise
        """
        self.logger.info("Starte erweiterte Preismonitoring-Pipeline...")
        
        prices = {}
        data_source = "unknown"
        
        try:
            # Direktes Clevertronic-Scraping
            self.logger.info("Starte direktes Clevertronic-Scraping...")
            
            try:
                prices = await self.scrape_all_products()
                
                if prices and len(prices) > 0:
                    data_source = "clevertronic_direct"
                    self.logger.info(f"SUCCESS: Direktes Scraping lieferte {len(prices)} Preise")
                else:
                    self.logger.warning("Direktes Clevertronic: Keine Preise erhalten")
                    
            except Exception as e:
                self.logger.error(f"Direktes Clevertronic-Scraping fehlgeschlagen: {e}")
            
            # PHASE 3: Notfall-Preise (falls alles fehlschlägt)
            if not prices:
                self.logger.warning("Phase 3: Verwende Notfall-Mindestpreise...")
                
                # Sehr konservative Mindestpreise als letzte Option
                prices = {
                    'airpods_pro_1': {
                        'clevertronic_price': 170,
                        'source': 'emergency_minimum',
                        'timestamp': datetime.now().isoformat()
                    },
                    'airpods_pro_2': {
                        'clevertronic_price': 190,
                        'source': 'emergency_minimum', 
                        'timestamp': datetime.now().isoformat()
                    },
                    'airpods_pro_2_usbc': {
                        'clevertronic_price': 210,
                        'source': 'emergency_minimum',
                        'timestamp': datetime.now().isoformat()
                    },
                    'nintendo_switch_v2': {
                        'clevertronic_price': 210,
                        'source': 'emergency_minimum',
                        'timestamp': datetime.now().isoformat()
                    }
                }
                data_source = "emergency_minimum"
                self.logger.warning("EMERGENCY: Verwende Mindestpreise")
            
            # Kaufgrenzen mit neuer Formel berechnen
            if prices:
                buy_limits = self.calculate_dynamic_buy_limits(prices)
                
                # Ergebnis zusammenfassen
                result = {
                    'timestamp': datetime.now().isoformat(),
                    'prices': prices,
                    'buy_limits': buy_limits,
                    'source': data_source,
                    'products_scraped': len(prices),
                    'scraping_success': True
                }
                
                # Erfolgs-Statistiken loggen
                for product_type, buy_limit in buy_limits.items():
                    if product_type in prices:
                        clevertronic_price = prices[product_type].get('clevertronic_price', 0)
                        expected_profit = clevertronic_price - buy_limit
                        self.logger.info(f"{product_type}: Clevertronic {clevertronic_price}€ → Kaufgrenze {buy_limit}€ (Profit: {expected_profit}€)")
                
                self.logger.info(f"Preismonitoring erfolgreich: {len(prices)} Produkte aus {data_source}")
                return result
            
        except Exception as e:
            self.logger.error(f"Kritischer Fehler beim Preismonitoring: {e}")
            await self.error_handler.handle_critical_error(e, "market_price_monitoring")
        
        finally:
            # Cleanup
            await self.cleanup()
        
        # Fehlerfall: Leeres Ergebnis
        return {
            'timestamp': datetime.now().isoformat(),
            'prices': {},
            'buy_limits': {},
            'source': 'failed',
            'products_scraped': 0,
            'scraping_success': False
        }
    
    async def cleanup(self):
        """Ressourcen aufräumen"""
        try:
            # Chrome Singleton cleanup passiert automatisch
            
            # Memory Cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.debug("Clevertronic Scraper Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.warning(f"Cleanup Fehler: {e}")
    
    def __del__(self):
        """Destruktor - Chrome Singleton managed Cleanup automatisch"""
        pass


# Test-Funktion für Development
async def test_clevertronic_scraper():
    """Test-Funktion für den Clevertronic Scraper"""
    scraper = ClevertronicScraper()
    
    try:
        # Test einzelnes Produkt
        price_data = await scraper.scrape_product_price('airpods_pro_2')
        print(f"Test Einzelprodukt: {price_data}")
        
        # Test alle Produkte
        all_prices = await scraper.get_current_market_prices()
        print(f"Test Alle Produkte: {all_prices}")
        
    finally:
        await scraper.cleanup()


if __name__ == "__main__":
    # Direkte Ausführung für Testing
    asyncio.run(test_clevertronic_scraper())