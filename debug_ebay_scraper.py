#!/usr/bin/env python3
"""
Debug-Skript für eBay Kleinanzeigen Scraper
Analysiert die aktuelle HTML-Struktur
"""

import asyncio
import logging
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from bs4 import BeautifulSoup
import json

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def setup_chrome_driver():
    """Chrome Driver mit optimierten Einstellungen"""
    options = Options()
    options.add_argument('--headless')
    options.add_argument('--no-sandbox')
    options.add_argument('--disable-dev-shm-usage')
    options.add_argument('--disable-gpu')
    options.add_argument('--disable-javascript')  # Test ohne JS
    options.add_argument('--window-size=1366,768')
    options.add_argument('--user-agent=Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    
    driver = webdriver.Chrome(options=options)
    return driver

async def analyze_page_structure():
    """Analysiert die HTML-Struktur von eBay Kleinanzeigen"""
    driver = None
    try:
        driver = setup_chrome_driver()
        
        # Test-Suche nach AirPods
        search_url = "https://www.kleinanzeigen.de/s-elektronik/deutschland/airpods/k0c161"
        logger.info(f"Lade URL: {search_url}")
        
        driver.get(search_url)
        
        # Warte auf Seite
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.TAG_NAME, "body"))
        )
        
        # HTML abrufen
        html = driver.page_source
        soup = BeautifulSoup(html, 'html.parser')
        
        # Debug: Speichere HTML
        with open('/opt/reselling-bot/debug_page.html', 'w', encoding='utf-8') as f:
            f.write(soup.prettify())
        logger.info("HTML gespeichert in debug_page.html")
        
        # Analysiere verschiedene Selektoren
        selectors_to_test = [
            # Alte Selektoren
            {'name': 'article.aditem', 'selector': 'article.aditem'},
            {'name': 'div.ad-listitem', 'selector': 'div.ad-listitem'},
            {'name': 'div.srp-item', 'selector': 'div.srp-item'},
            {'name': 'div[data-adid]', 'selector': 'div[data-adid]'},
            
            # Neue potentielle Selektoren
            {'name': 'li[data-testid]', 'selector': 'li[data-testid]'},
            {'name': 'article[data-testid]', 'selector': 'article[data-testid]'},
            {'name': 'div.ad-list-item', 'selector': 'div.ad-list-item'},
            {'name': 'div[class*="aditem"]', 'selector': 'div[class*="aditem"]'},
            {'name': 'div[class*="listing"]', 'selector': 'div[class*="listing"]'},
            {'name': 'a[href*="/s-anzeige/"]', 'selector': 'a[href*="/s-anzeige/"]'},
        ]
        
        results = {}
        for selector_info in selectors_to_test:
            elements = soup.select(selector_info['selector'])
            results[selector_info['name']] = len(elements)
            logger.info(f"{selector_info['name']}: {len(elements)} Elemente gefunden")
        
        # Suche nach Anzeigen-Links
        all_links = soup.find_all('a', href=True)
        anzeige_links = [link for link in all_links if '/s-anzeige/' in link.get('href', '')]
        logger.info(f"Anzeigen-Links gefunden: {len(anzeige_links)}")
        
        # Analysiere erstes Anzeigen-Element genauer
        if anzeige_links:
            first_link = anzeige_links[0]
            parent = first_link.parent
            
            # Gehe mehrere Ebenen nach oben
            for i in range(5):
                if parent:
                    logger.info(f"Parent Level {i}: {parent.name} - Classes: {parent.get('class', [])}")
                    parent = parent.parent
        
        # Suche nach Preis-Elementen
        price_patterns = ['€', 'EUR', 'VB']
        price_elements = []
        for pattern in price_patterns:
            elements = soup.find_all(text=lambda t: t and pattern in t)
            price_elements.extend(elements)
        logger.info(f"Preis-Elemente gefunden: {len(price_elements)}")
        
        # Analysiere Container-Struktur
        main_containers = soup.find_all(['main', 'section', 'div'], id=True)
        logger.info(f"\nHauptcontainer mit IDs:")
        for container in main_containers[:10]:
            logger.info(f"  {container.name}#{container.get('id')}")
        
        # Suche nach Listen-Strukturen
        lists = soup.find_all(['ul', 'ol'])
        logger.info(f"\nListen gefunden: {len(lists)}")
        for i, lst in enumerate(lists[:5]):
            items = lst.find_all(['li'])
            logger.info(f"  Liste {i}: {len(items)} Einträge, Classes: {lst.get('class', [])}")
        
        return results
        
    except Exception as e:
        logger.error(f"Fehler bei der Analyse: {e}")
        import traceback
        traceback.print_exc()
    finally:
        if driver:
            driver.quit()

async def main():
    """Hauptfunktion"""
    logger.info("Starte eBay Kleinanzeigen Struktur-Analyse...")
    
    results = await analyze_page_structure()
    
    logger.info("\n=== ZUSAMMENFASSUNG ===")
    if results:
        for selector, count in results.items():
            if count > 0:
                logger.info(f"✓ {selector}: {count} Elemente")
    
    logger.info("\nAnalyse abgeschlossen. Prüfe debug_page.html für Details.")

if __name__ == "__main__":
    asyncio.run(main())