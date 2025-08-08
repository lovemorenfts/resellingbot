"""
eBay Kleinanzeigen Auto-Messenger
Vollautomatische Kommunikation mit Verkäufern über Selenium
"""

import asyncio
import logging
import time
import random
import json
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from selenium.common.exceptions import TimeoutException, WebDriverException, NoSuchElementException

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..utils.account_manager import AccountManager
from ..utils.chrome_singleton import get_chrome_singleton


class EbayKleinanzeigenMessenger:
    """
    Automatischer Messenger für eBay Kleinanzeigen
    Features:
    - Automatisches Login mit Session-Management
    - Realistische Browser-Simulation für Anti-Detection
    - Automatische Nachrichtensendung an Verkäufer
    - Response-Monitoring für eingehende Antworten
    - Rate-Limiting für natürliches Verhalten
    - Persistent Sessions für 24/7 Betrieb
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        self.account_manager = AccountManager()
        
        self.logger = logging.getLogger(__name__)
        
        # URLs und Selektoren
        self.base_url = "https://www.kleinanzeigen.de"
        self.login_url = "https://www.kleinanzeigen.de/m-einloggen.html"
        self.messages_url = "https://www.kleinanzeigen.de/m-nachrichten.html"
        
        # Selenium Configuration
        self.chrome_singleton = get_chrome_singleton()
        self.current_account = None
        self.session_data = {}
        
        # Anti-Detection Configuration
        self.user_agents = self._load_user_agents()
        self.typing_delay_range = (0.1, 0.3)
        self.action_delay_range = (1, 3)
        self.human_scroll_enabled = True
        
        # State Management
        self.is_logged_in = False
        self.last_activity = None
        self.session_start_time = None
        self.message_count = 0
        
        # Rate Limiting
        self.messages_per_hour = 15  # Konservativ für Anti-Detection
        self.last_message_time = None
        self.message_timestamps = []
        
        # Debug Configuration
        self.debug_screenshots = True
        self.screenshot_dir = Path("/opt/reselling-bot/debug/screenshots")
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        
        self.logger.info("eBay Kleinanzeigen Messenger initialisiert")
    
    def _load_user_agents(self) -> List[str]:
        """Lädt realistische User-Agents"""
        try:
            user_agents = self.config.get_user_agents('desktop_agents')
            if user_agents:
                return user_agents
        except:
            pass
        
        # Fallback User-Agents
        return [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ]
    
    def _get_driver_context(self):
        """
        Gibt Chrome Driver Context vom Singleton zurück
        """
        return self.chrome_singleton.get_driver(f"messenger_{self.current_account['id'] if self.current_account else 'default'}")
    
    async def _human_type(self, element, text: str):
        """Simuliert menschliches Tippen mit realistischen Verzögerungen"""
        try:
            # Stelle sicher dass Element fokussiert ist
            element.click()
            await asyncio.sleep(0.1)
            
            for char in text:
                element.send_keys(char)
                # Zufällige Verzögerung zwischen Zeichen
                delay = random.uniform(*self.typing_delay_range)
                await asyncio.sleep(delay)
        except Exception as e:
            self.logger.warning(f"Human typing fehlgeschlagen: {e}")
            # Fallback: Normales Tippen
            try:
                element.clear()
                element.send_keys(text)
            except Exception as e2:
                self.logger.error(f"Auch Fallback typing fehlgeschlagen: {e2}")
    
    async def _human_scroll(self, driver):
        """Simuliert menschliches Scrollen für natürliches Verhalten"""
        if not self.human_scroll_enabled:
            return
        
        try:
            # Zufälliges Scrollen
            scroll_direction = random.choice([-1, 1])
            scroll_amount = random.randint(100, 500)
            
            driver.execute_script(f"window.scrollBy(0, {scroll_direction * scroll_amount});")
            await asyncio.sleep(random.uniform(0.5, 1.5))
            
        except Exception as e:
            self.logger.debug(f"Human scroll fehler: {e}")
    
    async def _random_delay(self, min_seconds: float = None, max_seconds: float = None):
        """Zufällige Verzögerung für natürliches Verhalten"""
        if min_seconds is None:
            min_seconds, max_seconds = self.action_delay_range
        
        delay = random.uniform(min_seconds, max_seconds)
        await asyncio.sleep(delay)
    
    async def _take_screenshot(self, driver, name: str):
        """Macht Screenshot für Debug-Zwecke"""
        if not self.debug_screenshots:
            return
            
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"kleinanzeigen_{name}_{timestamp}.png"
            filepath = self.screenshot_dir / filename
            
            driver.save_screenshot(str(filepath))
            self.logger.debug(f"Screenshot gespeichert: {filepath}")
            
            # HTML auch speichern für weitere Analyse
            html_filename = f"kleinanzeigen_{name}_{timestamp}.html"
            html_filepath = self.screenshot_dir / html_filename
            
            with open(html_filepath, 'w', encoding='utf-8') as f:
                f.write(driver.page_source)
            
            self.logger.debug(f"HTML gespeichert: {html_filepath}")
            
        except Exception as e:
            self.logger.warning(f"Screenshot-Fehler: {e}")
    
    async def _rate_limit_check(self) -> bool:
        """Prüft Rate-Limiting für Nachrichten"""
        try:
            current_time = time.time()
            
            # Alte Timestamps entfernen (älter als 1 Stunde)
            cutoff_time = current_time - 3600
            self.message_timestamps = [ts for ts in self.message_timestamps if ts > cutoff_time]
            
            # Rate-Limit prüfen
            if len(self.message_timestamps) >= self.messages_per_hour:
                wait_time = 3600 - (current_time - self.message_timestamps[0])
                self.logger.warning(f"Rate-Limit erreicht. Warte {wait_time:.0f} Sekunden")
                return False
            
            return True
            
        except Exception as e:
            self.logger.error(f"Rate-Limit Check fehler: {e}")
            return True  # Im Zweifel erlauben
    
    async def login(self, account_id: str = None) -> bool:
        """
        Loggt in eBay Kleinanzeigen ein
        
        Args:
            account_id: Spezifische Account-ID oder None für ersten verfügbaren
            
        Returns:
            True wenn Login erfolgreich
        """
        try:
            # Account-Daten laden
            account = await self.account_manager.get_account('ebay_kleinanzeigen', account_id)
            if not account:
                self.logger.error("Kein eBay Kleinanzeigen Account gefunden")
                return False
            
            self.current_account = account
            
            # Prüfe ob bereits eingeloggt mit gültiger Session
            if await self._check_existing_session():
                self.logger.info("Bereits eingeloggt mit gültiger Session")
                return True
            
            # Chrome Driver vom Singleton holen
            async with self._get_driver_context() as driver:
                self.logger.info(f"Starte Login für {account['username']}")
                
                # Login-Seite aufrufen
                driver.get(self.login_url)
                await self._random_delay(3, 5)
                
                # Screenshot vor Cookie-Banner
                await self._take_screenshot(driver, "before_cookie_banner")
                
                # Cookies akzeptieren - kritisch für Login
                cookie_handled = await self._handle_cookie_banner(driver)
                if cookie_handled:
                    self.logger.debug("Cookie-Banner erfolgreich behandelt")
                else:
                    self.logger.warning("Cookie-Banner nicht behandelt - versuche trotzdem Login")
                
                # Screenshot nach Cookie-Banner
                await self._take_screenshot(driver, "after_cookie_banner")
                
                # Login-Formular ausfüllen
                success = await self._fill_login_form(account, driver)
                if not success:
                    return False
                
                # Login-Success prüfen
                if await self._verify_login(driver):
                    self.is_logged_in = True
                    self.session_start_time = datetime.now()
                    
                    # Session-Daten speichern
                    await self._save_session(driver)
                    
                    # Account-Status aktualisieren
                    await self.account_manager.update_account_status(
                        account['id'], 
                        'active',
                        datetime.now().isoformat()
                    )
                    
                    self.logger.info(f"Login erfolgreich für {account['username']}")
                    return True
                else:
                    self.logger.error("Login-Verifizierung fehlgeschlagen")
                    await self.account_manager.increment_login_attempts(account['id'])
                    return False
            
        except Exception as e:
            self.logger.error(f"Login-Fehler: {str(e)}")
            await self.error_handler.handle_error(e, f"login_{account_id}")
            
            if account and account.get('id'):
                await self.account_manager.increment_login_attempts(account['id'])
            
            return False
    
    async def _check_existing_session(self) -> bool:
        """Prüft ob eine gültige Session existiert"""
        try:
            if not self.current_account:
                return False
            
            # Session-Daten laden
            session_data = await self.account_manager.get_session_data(self.current_account['id'])
            if not session_data:
                return False
            
            # Chrome Driver vom Singleton holen
            async with self._get_driver_context() as driver:
                # Session-Cookies setzen
                driver.get(self.base_url)
                
                for cookie in session_data.get('cookies', []):
                    try:
                        driver.add_cookie(cookie)
                    except Exception as e:
                        self.logger.debug(f"Cookie konnte nicht gesetzt werden: {e}")
                
                # Refresh und testen
                driver.refresh()
                await self._random_delay(2, 4)
                
                # Prüfen ob eingeloggt
                if await self._verify_login(driver):
                    self.is_logged_in = True
                    self.session_start_time = datetime.now()
                    return True
                
                return False
            
        except Exception as e:
            self.logger.debug(f"Session-Check fehlgeschlagen: {e}")
            return False
    
    async def _handle_cookie_banner(self, driver):
        """Einfache Cookie-Banner-Behandlung - nur Einverstanden klicken"""
        try:
            self.logger.debug("Suche Cookie-Banner...")
            
            # Kurz warten auf Banner
            await asyncio.sleep(2)
            
            # Nur den "Einverstanden" Button suchen (einfach & schnell)
            try:
                cookie_button = WebDriverWait(driver, 15).until(
                    EC.element_to_be_clickable((By.XPATH, "//button[text()='Einverstanden']"))
                )
                
                if cookie_button.is_displayed():
                    self.logger.debug("✅ Einverstanden-Button gefunden")
                    
                    # Einfacher Click
                    cookie_button.click()
                    self.logger.debug("✅ Cookie-Banner akzeptiert")
                    
                    await asyncio.sleep(2)
                    return True
                    
            except TimeoutException:
                self.logger.debug("Kein Cookie-Banner gefunden (Timeout)")
                return True  # Kein Banner = OK
                
            except Exception as e:
                self.logger.debug(f"Cookie-Button Click fehlgeschlagen: {e}")
                # Fallback: JavaScript-Click
                try:
                    driver.execute_script("""
                        const btn = document.evaluate("//button[text()='Einverstanden']", 
                            document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue;
                        if (btn) btn.click();
                    """)
                    self.logger.debug("✅ Cookie-Banner via JavaScript akzeptiert")
                    await asyncio.sleep(2)
                    return True
                except:
                    pass
            
            self.logger.warning("Cookie-Banner nicht gefunden oder nicht klickbar")
            return False
            
        except Exception as e:
            self.logger.error(f"Cookie-Banner Fehler: {e}")
            return False
    
    async def _fill_login_form(self, account: Dict, driver) -> bool:
        """Füllt Login-Formular aus"""
        try:
            self.logger.debug("Fülle Login-Formular aus...")
            
            # Screenshot bei Fehler
            await self._take_screenshot(driver, "login_page")
            
            # Email/Username Feld - aktualisierte Selektoren für 2025
            email_selectors = [
                "input#email",  # Neuer Hauptselektor
                "input[name='email']",
                "input[data-testid='login-email']",
                "input[type='email']",
                "input[id='login-email']",
                "input[name='loginMail']",
                "#login-email",
                "[data-qa='login-email']"
            ]
            
            email_field = None
            for selector in email_selectors:
                try:
                    # Warte bis Element sichtbar und interaktierbar ist
                    email_field = WebDriverWait(driver, 20).until(
                        EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
                    )
                    self.logger.debug(f"Email-Feld gefunden mit Selektor: {selector}")
                    break
                except TimeoutException:
                    continue
            
            if not email_field:
                self.logger.error("Email-Feld nicht gefunden")
                await self._take_screenshot(driver, "email_field_not_found")
                # Debug: Alle input Felder loggen
                inputs = driver.find_elements(By.TAG_NAME, "input")
                for inp in inputs:
                    self.logger.debug(f"Input gefunden: type={inp.get_attribute('type')}, id={inp.get_attribute('id')}, name={inp.get_attribute('name')}")
                return False
            
            # Scroll zum Element falls nötig
            driver.execute_script("arguments[0].scrollIntoView(true);", email_field)
            await asyncio.sleep(0.5)
            
            # Click vor clear/type
            email_field.click()
            await asyncio.sleep(0.2)
            
            # Email eingeben
            email_field.clear()
            await self._human_type(email_field, account['email'])
            await self._random_delay(1, 2)
            
            # Passwort-Feld - aktualisierte Selektoren
            password_selectors = [
                "input#password",  # Neuer Hauptselektor
                "input[name='password']",
                "input[data-testid='login-password']",
                "input[type='password']",
                "input[id='login-password']",
                "input[name='loginPassword']",
                "#login-password",
                "[data-qa='login-password']"
            ]
            
            password_field = None
            for selector in password_selectors:
                try:
                    password_field = WebDriverWait(driver, 5).until(
                        EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
                    )
                    self.logger.debug(f"Passwort-Feld gefunden mit Selektor: {selector}")
                    break
                except TimeoutException:
                    continue
            
            if not password_field:
                self.logger.error("Passwort-Feld nicht gefunden")
                await self._take_screenshot(driver, "password_field_not_found")
                return False
            
            # Scroll zum Element
            driver.execute_script("arguments[0].scrollIntoView(true);", password_field)
            await asyncio.sleep(0.5)
            
            # Click vor clear/type
            password_field.click()
            await asyncio.sleep(0.2)
            
            # Passwort eingeben
            password_field.clear()
            await self._human_type(password_field, account['password'])
            await self._random_delay(1, 2)
            
            # Login-Button - aktualisierte Selektoren
            login_selectors = [
                "button[type='submit']",  # Generischer Submit
                "button[data-testid='login-submit']",
                "button[data-qa='login-submit']",
                "button:contains('Einloggen')",
                "button:contains('Anmelden')",
                "button[id='login-submit']",
                "#login-submit",
                "input[type='submit']",
                "button.button-secondary",
                "form button[type='submit']"
            ]
            
            login_button = None
            for selector in login_selectors:
                try:
                    if ':contains(' in selector:
                        # XPath für Text-basierte Selektion
                        text = selector.split("'")[1]
                        xpath = f"//button[contains(text(), '{text}')]"
                        login_button = driver.find_element(By.XPATH, xpath)
                    else:
                        login_button = driver.find_element(By.CSS_SELECTOR, selector)
                    
                    if login_button.is_displayed() and login_button.is_enabled():
                        self.logger.debug(f"Login-Button gefunden mit Selektor: {selector}")
                        break
                except NoSuchElementException:
                    continue
            
            if not login_button:
                self.logger.warning("Login-Button nicht gefunden, verwende Enter-Taste")
                # Fallback: Enter-Taste
                password_field.send_keys(Keys.RETURN)
            else:
                # Scroll zum Button
                driver.execute_script("arguments[0].scrollIntoView(true);", login_button)
                await asyncio.sleep(0.5)
                
                # Menschliches Klicken simulieren
                ActionChains(driver).move_to_element(login_button).pause(0.5).click().perform()
            
            await self._random_delay(3, 5)
            return True
            
        except Exception as e:
            self.logger.error(f"Login-Formular Fehler: {e}")
            await self._take_screenshot(driver, "login_error")
            return False
    
    async def _verify_login(self, driver) -> bool:
        """Verifiziert erfolgreichen Login"""
        try:
            # Warte kurz nach Login
            await asyncio.sleep(2)
            
            # Nach Login-Indikatoren suchen - spezifisch für kleinanzeigen.de
            success_indicators = [
                "a[href*='/m-nachrichten.html']",  # Nachrichten-Link
                "a[href*='nachrichten']",
                "button[aria-label*='Mein Konto']",  # Account-Button
                ".user-menu",
                "a[href*='/m-meine-anzeigen.html']",  # Meine Anzeigen
                "[data-testid='user-menu']",
                ".header-user"
            ]
            
            for indicator in success_indicators:
                try:
                    element = WebDriverWait(driver, 5).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, indicator))
                    )
                    if element:
                        return True
                except TimeoutException:
                    continue
            
            # URL-Check als Fallback
            current_url = driver.current_url
            if 'einloggen' not in current_url and 'login' not in current_url:
                return True
            
            return False
            
        except Exception as e:
            self.logger.error(f"Login-Verifizierung Fehler: {e}")
            return False
    
    async def _save_session(self, driver):
        """Speichert Session-Daten für persistenten Login"""
        try:
            if not self.current_account:
                return
            
            # Cookies sammeln
            cookies = driver.get_cookies()
            
            # Session-Daten strukturieren
            session_data = {
                'cookies': cookies,
                'user_agent': driver.execute_script("return navigator.userAgent;"),
                'window_size': driver.get_window_size(),
                'last_activity': datetime.now().isoformat()
            }
            
            # Session speichern
            await self.account_manager.save_session_data(
                self.current_account['id'],
                session_data
            )
            
            self.logger.debug("Session-Daten gespeichert")
            
        except Exception as e:
            self.logger.warning(f"Session-Save Fehler: {e}")
    
    async def send_message_to_listing(self, listing_url: str, message: str) -> bool:
        """
        Sendet Nachricht an Verkäufer einer spezifischen Anzeige
        
        Args:
            listing_url: URL der Anzeige
            message: Nachricht-Text
            
        Returns:
            True wenn Nachricht gesendet
        """
        try:
            # Rate-Limiting prüfen
            if not await self._rate_limit_check():
                return False
            
            # Login prüfen
            if not self.is_logged_in:
                if not await self.login():
                    return False
            
            self.logger.info(f"Sende Nachricht an: {listing_url}")
            
            # Chrome Driver vom Singleton holen
            async with self._get_driver_context() as driver:
                # Anzeige öffnen
                driver.get(listing_url)
                await self._random_delay(2, 4)
                
                # Human-like browsing
                await self._human_scroll(driver)
                
                # Nachricht-Button finden
                message_selectors = [
                    "button[data-testid='send-message']",
                    "a[href*='nachricht']",
                    "button[class*='message']",
                    ".contact-button",
                    "button:contains('Nachricht')",
                    "a:contains('Nachricht')"
                ]
                
                message_button = None
                for selector in message_selectors:
                    try:
                        if ':contains(' in selector:
                            # XPath für Text-basierte Selektion
                            xpath = f"//button[contains(text(), 'Nachricht')] | //a[contains(text(), 'Nachricht')]"
                            message_button = WebDriverWait(driver, 5).until(
                                EC.element_to_be_clickable((By.XPATH, xpath))
                            )
                        else:
                            message_button = WebDriverWait(driver, 5).until(
                                EC.element_to_be_clickable((By.CSS_SELECTOR, selector))
                            )
                        break
                    except TimeoutException:
                        continue
                
                if not message_button:
                    self.logger.error("Nachricht-Button nicht gefunden")
                    return False
                
                # Button klicken
                ActionChains(driver).move_to_element(message_button).pause(0.5).click().perform()
                await self._random_delay(2, 3)
                
                # Nachricht-Formular ausfüllen
                success = await self._fill_message_form(message, driver)
                if success:
                    # Timestamp für Rate-Limiting
                    self.message_timestamps.append(time.time())
                    self.message_count += 1
                    self.last_message_time = datetime.now()
                    
                    self.logger.info("Nachricht erfolgreich gesendet")
                    return True
                
                return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"send_message_{listing_url}")
            return False
    
    async def _fill_message_form(self, message: str, driver) -> bool:
        """Füllt Nachricht-Formular aus und sendet"""
        try:
            # Textarea finden
            message_selectors = [
                "textarea[name='message']",
                "textarea[placeholder*='Nachricht']",
                "textarea[class*='message']",
                ".message-textarea",
                "textarea"
            ]
            
            message_field = None
            for selector in message_selectors:
                try:
                    message_field = WebDriverWait(driver, 5).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, selector))
                    )
                    break
                except TimeoutException:
                    continue
            
            if not message_field:
                self.logger.error("Nachricht-Feld nicht gefunden")
                return False
            
            # Nachricht eingeben
            message_field.clear()
            await self._human_type(message_field, message)
            await self._random_delay(1, 2)
            
            # Senden-Button
            send_selectors = [
                "button[type='submit']",
                "button[data-testid='send-message']",
                "button:contains('Senden')",
                "input[type='submit']",
                ".send-button"
            ]
            
            send_button = None
            for selector in send_selectors:
                try:
                    if ':contains(' in selector:
                        xpath = "//button[contains(text(), 'Senden')] | //input[@value='Senden']"
                        send_button = driver.find_element(By.XPATH, xpath)
                    else:
                        send_button = driver.find_element(By.CSS_SELECTOR, selector)
                    
                    if send_button.is_enabled():
                        break
                except NoSuchElementException:
                    continue
            
            if not send_button:
                # Fallback: Enter-Taste
                message_field.send_keys(Keys.RETURN)
            else:
                ActionChains(driver).move_to_element(send_button).pause(0.5).click().perform()
            
            await self._random_delay(2, 4)
            
            # Success-Check
            return await self._verify_message_sent(driver)
            
        except Exception as e:
            self.logger.error(f"Message-Form Fehler: {e}")
            return False
    
    async def _verify_message_sent(self, driver) -> bool:
        """Verifiziert dass Nachricht gesendet wurde"""
        try:
            # Success-Indikatoren
            success_indicators = [
                ".success-message",
                ".message-sent",
                "[data-testid='message-success']",
                "div:contains('Nachricht gesendet')",
                "div:contains('erfolgreich')"
            ]
            
            for indicator in success_indicators:
                try:
                    if ':contains(' in indicator:
                        xpath = "//div[contains(text(), 'gesendet') or contains(text(), 'erfolgreich')]"
                        element = WebDriverWait(driver, 3).until(
                            EC.presence_of_element_located((By.XPATH, xpath))
                        )
                    else:
                        element = WebDriverWait(driver, 3).until(
                            EC.presence_of_element_located((By.CSS_SELECTOR, indicator))
                        )
                    
                    if element:
                        return True
                except TimeoutException:
                    continue
            
            # URL-Check als Fallback
            current_url = driver.current_url
            if 'success' in current_url or 'nachrichten' in current_url:
                return True
            
            return False
            
        except Exception as e:
            self.logger.debug(f"Message-Send Verification: {e}")
            return True  # Im Zweifel als erfolgreich werten
    
    async def check_for_responses(self) -> List[Dict]:
        """
        Prüft auf neue Nachrichten/Antworten
        
        Returns:
            Liste von neuen Nachrichten
        """
        try:
            if not self.is_logged_in:
                if not await self.login():
                    return []
            
            # Chrome Driver vom Singleton holen
            async with self._get_driver_context() as driver:
                # Nachrichten-Seite aufrufen
                driver.get(self.messages_url)
                await self._random_delay(2, 4)
                
                # Nachrichtenliste parsen
                messages = await self._parse_message_list(driver)
            
            # Nur neue Nachrichten zurückgeben
            new_messages = []
            for message in messages:
                # Check ob bereits verarbeitet (könnte in DB gespeichert werden)
                if await self._is_new_message(message):
                    new_messages.append(message)
            
            self.logger.info(f"Neue Nachrichten gefunden: {len(new_messages)}")
            return new_messages
            
        except Exception as e:
            await self.error_handler.handle_error(e, "check_for_responses")
            return []
    
    async def _parse_message_list(self, driver) -> List[Dict]:
        """Parst Nachrichtenliste von eBay Kleinanzeigen"""
        try:
            messages = []
            
            # Message-Container finden
            message_selectors = [
                ".message-thread",
                ".conversation-item",
                "[data-testid='message-thread']",
                ".message-list-item"
            ]
            
            message_elements = []
            for selector in message_selectors:
                try:
                    message_elements = driver.find_elements(By.CSS_SELECTOR, selector)
                    if message_elements:
                        break
                except:
                    continue
            
            for element in message_elements:
                try:
                    message_data = await self._extract_message_data(element, driver)
                    if message_data:
                        messages.append(message_data)
                except Exception as e:
                    self.logger.debug(f"Message extraction error: {e}")
                    continue
            
            return messages
            
        except Exception as e:
            self.logger.error(f"Message parsing error: {e}")
            return []
    
    async def _extract_message_data(self, element, driver) -> Optional[Dict]:
        """Extrahiert Daten aus Nachrichten-Element"""
        try:
            # Basis-Daten extrahieren
            message_data = {
                'id': element.get_attribute('data-id') or f"msg_{int(time.time())}",
                'timestamp': datetime.now().isoformat(),
                'sender': 'unknown',
                'subject': '',
                'preview': '',
                'listing_url': '',
                'is_unread': False
            }
            
            # Sender extrahieren
            sender_selectors = ['.sender-name', '.user-name', '[data-testid="sender"]']
            for selector in sender_selectors:
                try:
                    sender_elem = element.find_element(By.CSS_SELECTOR, selector)
                    message_data['sender'] = sender_elem.text.strip()
                    break
                except:
                    continue
            
            # Betreff/Titel extrahieren
            subject_selectors = ['.message-subject', '.conversation-title', 'h3', 'h4']
            for selector in subject_selectors:
                try:
                    subject_elem = element.find_element(By.CSS_SELECTOR, selector)
                    message_data['subject'] = subject_elem.text.strip()
                    break
                except:
                    continue
            
            # Preview/letzte Nachricht
            preview_selectors = ['.message-preview', '.last-message', '.message-text']
            for selector in preview_selectors:
                try:
                    preview_elem = element.find_element(By.CSS_SELECTOR, selector)
                    message_data['preview'] = preview_elem.text.strip()
                    break
                except:
                    continue
            
            # Unread-Status
            unread_selectors = ['.unread', '[data-unread="true"]', '.new-message']
            for selector in unread_selectors:
                try:
                    element.find_element(By.CSS_SELECTOR, selector)
                    message_data['is_unread'] = True
                    break
                except:
                    continue
            
            # Link zur Konversation
            try:
                link_elem = element.find_element(By.CSS_SELECTOR, 'a')
                href = link_elem.get_attribute('href')
                if href:
                    message_data['conversation_url'] = urljoin(self.base_url, href)
            except:
                pass
            
            return message_data
            
        except Exception as e:
            self.logger.debug(f"Message data extraction error: {e}")
            return None
    
    async def _is_new_message(self, message: Dict) -> bool:
        """Prüft ob Nachricht neu ist (könnte gegen DB prüfen)"""
        # Einfache Implementierung: Nur ungelesene Nachrichten
        return message.get('is_unread', False)
    
    def get_statistics(self) -> Dict:
        """Gibt Messenger-Statistiken zurück"""
        uptime = (datetime.now() - self.session_start_time).total_seconds() if self.session_start_time else 0
        
        return {
            'is_logged_in': self.is_logged_in,
            'current_account': self.current_account['username'] if self.current_account else None,
            'session_uptime_hours': round(uptime / 3600, 1),
            'messages_sent': self.message_count,
            'last_message_time': self.last_message_time.isoformat() if self.last_message_time else None,
            'rate_limit_remaining': self.messages_per_hour - len(self.message_timestamps)
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health-Status zurück"""
        if not self.current_account:
            status = 'critical'
            message = 'Kein Account konfiguriert'
        elif not self.is_logged_in:
            status = 'warning'
            message = 'Nicht eingeloggt'
        else:
            status = 'healthy'
            message = 'Bereit für Nachrichten'
        
        return {
            'status': status,
            'message': message,
            'is_logged_in': self.is_logged_in,
            'messages_sent': self.message_count
        }
    
    async def cleanup(self):
        """Cleanup Ressourcen"""
        try:
            # Status zurücksetzen
            self.is_logged_in = False
            self.session_start_time = None
            
            # Memory Cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("eBay Kleinanzeigen Messenger Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Cleanup Fehler: {e}")


# Test-Funktion
async def test_messenger():
    """Test-Funktion für Messenger"""
    messenger = EbayKleinanzeigenMessenger()
    
    try:
        # Test-Account erstellen (würde normalerweise über Account Manager gemacht)
        print("Messenger initialisiert")
        
        # Login-Test (braucht echte Credentials)
        # success = await messenger.login()
        # print(f"Login Success: {success}")
        
        # Statistiken
        stats = messenger.get_statistics()
        print(f"Statistiken: {stats}")
        
        # Health Status
        health = messenger.get_health_status()
        print(f"Health: {health}")
        
    finally:
        await messenger.cleanup()


if __name__ == "__main__":
    asyncio.run(test_messenger())