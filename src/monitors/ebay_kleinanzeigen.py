"""
eBay Kleinanzeigen Scraper mit Memory-Optimierung
Hauptplattform für Reselling-Bot, überwacht alle 5 Minuten neue Inserate
"""

import asyncio
import random
import time
import json
import logging
import hashlib
import subprocess
import psutil
from typing import Dict, List, Optional, Set
from datetime import datetime, timedelta
from urllib.parse import urljoin, quote, parse_qs, urlparse

import requests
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


class EbayKleinanzeigenScraper:
    """
    eBay Kleinanzeigen Scraper optimiert für:
    - Memory-effizientes Scraping (1GB VPS)
    - Duplikat-Erkennung und Vermeidung
    - Structured Data Extraction
    - Anti-Detection Maßnahmen
    - Geografische Filterung
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        
        self.logger = logging.getLogger(__name__)
        
        # eBay Kleinanzeigen URLs
        self.base_url = "https://www.kleinanzeigen.de"
        self.search_base = "/s-"
        
        # Search Configuration  
        self.search_radius = self.config.get('ebay_kleinanzeigen.search_radius', 50)
        self.max_results_per_search = self.config.get('ebay_kleinanzeigen.max_results_per_search', 100)
        self.rate_limit_seconds = self.config.get('ebay_kleinanzeigen.rate_limit_seconds', 5)
        
        # User-Agent Rotation
        self.user_agents = self._load_user_agents()
        self.current_agent_index = 0
        
        # Memory & Performance
        self.chrome_singleton = get_chrome_singleton()
        self.last_request_time = 0
        self.session_start_time = time.time()
        self.max_session_duration = 3600  # 1 Stunde
        
        # Driver wird bei Bedarf initialisiert (lazy loading)
        
        # Duplicate Detection
        self.seen_listings = set()
        self.listing_hashes = {}
        
        # Geografische Filter
        self.preferred_cities = ["Berlin", "Hamburg", "München", "Köln", "Frankfurt"]
        self.max_distance = 100  # km
        
    def _load_user_agents(self) -> List[str]:
        """Lädt User-Agents aus Konfiguration"""
        try:
            with open('/opt/reselling-bot/config/user_agents.json', 'r') as f:
                data = json.load(f)
                return data.get('desktop_agents', [])
        except Exception:
            return [
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            ]
    
    def _get_next_user_agent(self) -> str:
        """Rotiert User-Agents"""
        agent = self.user_agents[self.current_agent_index]
        self.current_agent_index = (self.current_agent_index + 1) % len(self.user_agents)
        return agent
    
    def _setup_driver_session(self):
        """Legacy Methode - nutzt jetzt Chrome Singleton"""
        self.logger.info("Chrome Singleton Mode aktiv")
        self.session_start_time = time.time()
    
    def _get_driver_context(self):
        """Gibt Chrome Driver Context vom Singleton zurück"""
        return self.chrome_singleton.get_driver("ebay_kleinanzeigen_monitor")
    
    async def _rate_limit(self):
        """Rate-Limiting für eBay Kleinanzeigen (alle 5 Sekunden)"""
        current_time = time.time()
        time_since_last = current_time - self.last_request_time
        
        if time_since_last < self.rate_limit_seconds:
            sleep_time = self.rate_limit_seconds - time_since_last
            await asyncio.sleep(sleep_time)
        
        self.last_request_time = time.time()
    
    def _build_search_url(self, product_config: Dict, location: str = "deutschland") -> str:
        """
        Erstellt Such-URLs für eBay Kleinanzeigen im korrekten kleinanzeigen.de Format
        Berücksichtigt Suchbegriffe, Preisfilter und Standort
        Format: https://www.kleinanzeigen.de/s-{category}/{location}/{search_term}/k0c{category_id}
        """
        search_terms = product_config.get('search_terms', [])
        max_price = product_config.get('price_limits', {}).get('max_buy_price', 999)
        
        # Hauptsuchbegriff
        main_term = search_terms[0] if search_terms else product_config['name']
        # URL-freundlicher Suchbegriff (Leerzeichen durch + ersetzen)
        encoded_term = quote(main_term.replace(' ', '+'))
        
        # Kategorie und Category-ID bestimmen (kleinanzeigen.de Format)
        category_path = "elektronik"  # Standard
        category_id = "161"  # Standard Elektronik
        
        if product_config.get('category') == 'audio':
            category_path = "elektronik"
            category_id = "161"  # Elektronik > Audio
        elif product_config.get('category') == 'gaming':
            category_path = "konsolen"
            category_id = "279"  # Elektronik > Konsolen
        
        # Korrekte kleinanzeigen.de URL zusammenbauen
        # Format: /s-{category}/{location}/{search_term}/k0c{category_id}
        search_path = f"/s-{category_path}/{location}/{encoded_term}/k0c{category_id}"
        
        # Basis URL ohne Parameter (kleinanzeigen.de verwendet keine URL Parameter für Basis-Suche)
        full_url = f"{self.base_url}{search_path}"
        
        # Query Parameter für Preisfilter und andere Optionen hinzufügen
        params = []
        
        # Preisfilter (kleinanzeigen.de Format)
        if max_price < 999:
            params.append(f"priceMax={max_price}")
        
        # Sortierung: neueste zuerst
        params.append("sortingField=SORTING_DATE")
        params.append("sortingOrder=DESCENDING")
        
        # Parameter anhängen falls vorhanden
        if params:
            query_string = "&".join(params)
            full_url = f"{full_url}?{query_string}"
        
        self.logger.debug(f"Such-URL erstellt: {full_url}")
        return full_url
    
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=30))
    async def _safe_get_page(self, url: str) -> Optional[str]:
        """Sichere Seitenabfrage mit Retry und Memory-Check"""
        await self._rate_limit()
        
        try:
            # Memory Check
            self.memory_manager.check_memory_usage()
            
            self.logger.debug(f"Lade eBay Kleinanzeigen Seite: {url}")
            
            # Chrome Singleton Context Manager verwenden
            async with self._get_driver_context() as driver:
                driver.get(url)
                
                # Warte auf Content
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.TAG_NAME, "main"))
                )
                
                # Kurze Wartezeit für dynamischen Content
                await asyncio.sleep(1)
                
                page_source = driver.page_source
                self.logger.debug(f"Seite geladen: {len(page_source)} Zeichen")
                
                return page_source
            
        except TimeoutException:
            self.logger.warning(f"Timeout bei: {url}")
            raise
            
        except WebDriverException as e:
            self.logger.error(f"WebDriver Error: {e}")
            raise
    
    async def _restart_driver_session(self):
        """Legacy Methode - Chrome Singleton managed Sessions automatisch"""
        self.logger.info("Chrome Singleton managed Sessions automatisch")
        self.session_start_time = time.time()
    
    def _extract_listings_from_html(self, html: str, product_config: Dict) -> List[Dict]:
        """
        Extrahiert Anzeigen aus eBay Kleinanzeigen HTML
        Optimiert für aktuelle Seitenstruktur 2025
        """
        soup = BeautifulSoup(html, 'html.parser')
        listings = []
        
        try:
            # eBay Kleinanzeigen verwendet article.aditem
            listing_elements = soup.find_all('article', class_='aditem')
            
            self.logger.info(f"Gefundene Anzeigen-Elemente: {len(listing_elements)}")
            
            for element in listing_elements:
                try:
                    listing_data = self._parse_single_listing(element, product_config)
                    if listing_data and self._is_valid_listing(listing_data, product_config):
                        listings.append(listing_data)
                        
                except Exception as e:
                    self.logger.debug(f"Fehler beim Parsen einer Anzeige: {e}")
                    continue
            
        except Exception as e:
            self.logger.error(f"Fehler beim Extrahieren der Anzeigen: {e}")
        
        self.logger.info(f"Erfolgreich extrahierte Anzeigen: {len(listings)}")
        return listings
    
    def _parse_single_listing(self, element, product_config: Dict) -> Optional[Dict]:
        """Parst eine einzelne Anzeige aus dem HTML-Element"""
        try:
            # ID und data-href aus article-Element
            ad_id = element.get('data-adid', '')
            data_href = element.get('data-href', '')
            
            # Titel - in h2.text-module-begin > a.ellipsis
            title_elem = element.find('h2', class_='text-module-begin')
            if title_elem:
                title_elem = title_elem.find('a', class_='ellipsis')
            
            title = title_elem.get_text(strip=True) if title_elem else ""
            
            # URL
            if title_elem and title_elem.get('href'):
                relative_url = title_elem.get('href')
            elif data_href:
                relative_url = data_href
            else:
                link_elem = element.find('a', href=True)
                relative_url = link_elem.get('href', '') if link_elem else ""
                
            full_url = urljoin(self.base_url, relative_url) if relative_url else ""
            
            # Preis - in p.aditem-main--middle--price-shipping--price
            price_elem = element.find('p', class_='aditem-main--middle--price-shipping--price')
            price_text = price_elem.get_text(strip=True) if price_elem else ""
            price = self._extract_price_from_text(price_text)
            
            # Standort - in div.aditem-main--top--left
            location_elem = element.find('div', class_='aditem-main--top--left')
            location = location_elem.get_text(strip=True) if location_elem else ""
            # Entferne Icon-Text
            location = location.replace('\n', ' ').strip()
            
            # Datum - in div.aditem-main--top--right
            date_elem = element.find('div', class_='aditem-main--top--right')
            date_text = date_elem.get_text(strip=True) if date_elem else ""
            
            # Bilder
            img_elem = element.find('img')
            image_url = img_elem.get('src', '') if img_elem else ""
            
            # Beschreibung - optional
            desc_elem = element.find('p', class_='aditem-main--middle--description')
            description = desc_elem.get_text(strip=True) if desc_elem else ""
            
            # Anzeigen-ID fallback
            if not ad_id:
                ad_id = self._extract_id_from_url(full_url)
            
            # Validierung
            if not title or not ad_id:
                return None
            
            # Duplikat-Check
            listing_hash = self._create_listing_hash(title, price, location)
            if listing_hash in self.listing_hashes:
                return None  # Duplikat
            
            listing_data = {
                'id': ad_id,
                'title': title,
                'price': price,
                'url': full_url,
                'location': location,
                'date_text': date_text,
                'description': description[:200] if description else "",  # Erste 200 Zeichen
                'image_url': image_url,
                'platform': 'ebay_kleinanzeigen',
                'product_type': product_config['id'],
                'scraped_at': datetime.now().isoformat(),
                'hash': listing_hash
            }
            
            # Hash speichern
            self.listing_hashes[listing_hash] = ad_id
            
            return listing_data
            
        except Exception as e:
            self.logger.debug(f"Fehler beim Parsen einer Anzeige: {e}")
            return None
    
    def _extract_price_from_text(self, price_text: str) -> Optional[float]:
        """Extrahiert Preis aus Text"""
        if not price_text:
            return None
        
        import re
        
        # VB (Verhandlungsbasis) entfernen
        clean_text = price_text.replace('VB', '').replace('€', '').strip()
        
        # Preis extrahieren
        price_match = re.search(r'(\d+(?:[.,]\d{1,2})?)', clean_text)
        if price_match:
            price_str = price_match.group(1).replace(',', '.')
            try:
                return float(price_str)
            except:
                pass
        
        return None
    
    def _extract_id_from_url(self, url: str) -> str:
        """Extrahiert Anzeigen-ID aus URL"""
        import re
        match = re.search(r'(\d+)$', url)
        return match.group(1) if match else ""
    
    def _create_listing_hash(self, title: str, price: Optional[float], location: str) -> str:
        """Erstellt Hash für Duplikat-Erkennung"""
        hash_string = f"{title}{price}{location}".lower()
        return hashlib.md5(hash_string.encode()).hexdigest()[:12]
    
    def _is_valid_listing(self, listing: Dict, product_config: Dict) -> bool:
        """
        Validiert Anzeige basierend auf Produktkonfiguration
        Filtert ungeeignete Anzeigen aus
        """
        try:
            # Titel-Check
            title = listing.get('title', '').lower()
            
            # Ausschlussbegriffe prüfen
            exclusion_terms = product_config.get('exclusion_terms', [])
            for term in exclusion_terms:
                if term.lower() in title:
                    self.logger.debug(f"Anzeige ausgeschlossen wegen: {term}")
                    return False
            
            # Suchbegriffe prüfen (mindestens einer muss vorkommen)
            search_terms = product_config.get('search_terms', [])
            if search_terms:
                found_term = False
                for term in search_terms:
                    if term.lower() in title:
                        found_term = True
                        break
                
                if not found_term:
                    self.logger.debug(f"Kein Suchbegriff gefunden in: {title}")
                    return False
            
            # Preis-Check mit Verhandlungsspielraum
            price = listing.get('price')
            if price:
                max_price = product_config.get('price_limits', {}).get('max_buy_price', 999)
                negotiation_tolerance = product_config.get('negotiation_tolerance', 1.2)  # 20% Toleranz
                max_negotiation_price = max_price * negotiation_tolerance
                
                if price > max_negotiation_price:
                    self.logger.debug(f"Preis zu hoch für Verhandlung: {price}€ > {max_negotiation_price:.0f}€ (Toleranz: {negotiation_tolerance})")
                    return False
                elif price > max_price:
                    self.logger.debug(f"Preis über Maximum, aber verhandelbar: {price}€ (Max: {max_price}€, Verhandlung bis: {max_negotiation_price:.0f}€)")
                    # Markiere als verhandlungswürdig
                    listing['needs_aggressive_negotiation'] = True
                
                # Unrealistisch niedrige Preise (potentielle Betrüger)
                if price < 10:
                    self.logger.debug(f"Preis unrealistisch niedrig: {price}€")
                    return False
            
            # URL-Check
            if not listing.get('url'):
                return False
            
            # Duplikat-Check
            if listing.get('id') in self.seen_listings:
                return False
            
            return True
            
        except Exception as e:
            self.logger.error(f"Fehler bei Anzeigen-Validierung: {e}")
            return False
    
    async def search_product(self, product_config: Dict, location: str = "deutschland") -> List[Dict]:
        """
        Sucht nach Anzeigen für ein spezifisches Produkt
        Memory-optimiert für 1GB VPS
        """
        self.logger.info(f"Suche nach {product_config['name']} in {location}")
        
        search_url = self._build_search_url(product_config, location)
        
        try:
            html = await self._safe_get_page(search_url)
            if not html:
                return []
            
            listings = self._extract_listings_from_html(html, product_config)
            
            # Memory Cleanup nach Suche
            self.memory_manager.check_memory_usage()
            
            # Neue Anzeigen markieren
            new_listings = []
            for listing in listings:
                if listing['id'] not in self.seen_listings:
                    self.seen_listings.add(listing['id'])
                    new_listings.append(listing)
            
            self.logger.info(f"Neue Anzeigen gefunden: {len(new_listings)}")
            return new_listings
            
        except Exception as e:
            self.logger.error(f"Fehler bei Produktsuche {product_config['id']}: {e}")
            return []
    
    async def search_all_products(self, products: List[Dict]) -> Dict[str, List[Dict]]:
        """
        Sucht nach allen konfigurierten Produkten
        Optimiert für Memory-Usage und Performance
        """
        all_results = {}
        
        for product_config in products:
            try:
                product_id = product_config['id']
                self.logger.info(f"Starte Suche für {product_id}")
                
                # Memory Check vor jeder Suche
                self.memory_manager.check_memory_usage()
                
                # Hauptsuche
                listings = await self.search_product(product_config)
                
                if listings:
                    all_results[product_id] = listings
                    
                    # In Datenbank speichern
                    for listing in listings:
                        await self.db.save_listing(listing)
                
                # Kurze Pause zwischen Produkten
                await asyncio.sleep(2)
                
            except Exception as e:
                self.logger.error(f"Fehler bei Suche nach {product_config.get('id', 'unknown')}: {e}")
                continue
        
        total_listings = sum(len(listings) for listings in all_results.values())
        self.logger.info(f"eBay Kleinanzeigen Suche abgeschlossen: {total_listings} neue Anzeigen")
        
        return all_results
    
    async def get_listing_details(self, listing_url: str) -> Optional[Dict]:
        """
        Holt detaillierte Informationen zu einer Anzeige
        Für GPT-4o Analyse benötigt
        """
        try:
            html = await self._safe_get_page(listing_url)
            if not html:
                return None
            
            soup = BeautifulSoup(html, 'html.parser')
            
            details = {
                'url': listing_url,
                'scraped_at': datetime.now().isoformat()
            }
            
            # Beschreibung
            desc_elem = soup.find(['div', 'section'], class_=['aditem-main--description', 'text-force-linebreak'])
            if desc_elem:
                details['description'] = desc_elem.get_text(strip=True)
            
            # Alle Bilder
            img_elements = soup.find_all('img', src=True)
            image_urls = []
            for img in img_elements:
                src = img.get('src', '')
                if 'ebay-kleinanzeigen' in src and 'jpg' in src:
                    image_urls.append(src)
            details['images'] = image_urls[:10]  # Max 10 Bilder
            
            # Verkäufer-Info
            seller_elem = soup.find(['div', 'span'], class_=['user-item', 'iconuser'])
            if seller_elem:
                details['seller_name'] = seller_elem.get_text(strip=True)
            
            # Anzeigendatum
            date_elem = soup.find(['div', 'span'], text=lambda t: t and 'Heute' in t or 'Gestern' in t or '.' in t)
            if date_elem:
                details['listing_date'] = date_elem.get_text(strip=True)
            
            # Standort detailliert
            location_elem = soup.find(['div'], class_=['user-address'])
            if location_elem:
                details['detailed_location'] = location_elem.get_text(strip=True)
            
            return details
            
        except Exception as e:
            self.logger.error(f"Fehler beim Laden der Anzeigendetails {listing_url}: {e}")
            return None
    
    async def cleanup(self):
        """Ressourcen cleanup"""
        try:
            # Chrome Singleton cleanup passiert automatisch
            
            # Cache leeren
            self.seen_listings.clear()
            self.listing_hashes.clear()
            
            # Memory Cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("eBay Kleinanzeigen Scraper Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.warning(f"Cleanup Fehler: {e}")
    
    def __del__(self):
        """Destruktor - Chrome Singleton managed Cleanup automatisch"""
        pass


# Test-Funktion
async def test_ebay_kleinanzeigen_scraper():
    """Test-Funktion für eBay Kleinanzeigen Scraper"""
    scraper = EbayKleinanzeigenScraper()
    
    # Test-Produktkonfiguration
    test_product = {
        'id': 'test_airpods',
        'name': 'AirPods Pro',
        'search_terms': ['AirPods Pro', 'Apple AirPods'],
        'exclusion_terms': ['defekt', 'kaputt'],
        'price_limits': {'max_buy_price': 200}
    }
    
    try:
        listings = await scraper.search_product(test_product)
        print(f"Test erfolgreich: {len(listings)} Anzeigen gefunden")
        
        # Erste Anzeige im Detail
        if listings:
            details = await scraper.get_listing_details(listings[0]['url'])
            print(f"Anzeigendetails: {details}")
        
    finally:
        await scraper.cleanup()


if __name__ == "__main__":
    asyncio.run(test_ebay_kleinanzeigen_scraper())