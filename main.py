"""
Reselling-Bot Hauptprogramm
Orchestrator für alle Komponenten mit automatischer Überwachung und Scheduling
"""

import asyncio
import logging
import signal
import sys
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
import schedule
from pathlib import Path

# Projekt-Imports
from src.utils.config import get_config
from src.utils.database import DatabaseManager
from src.utils.memory_manager import get_memory_manager
from src.utils.error_handler import ErrorHandler
from src.utils.account_manager import AccountManager

from src.monitors.clevertronic import ClevertronicScraper
from src.monitors.ebay_kleinanzeigen import EbayKleinanzeigenScraper

from src.intelligence.gpt_communicator import GPTCommunicator
from src.intelligence.negotiation_ai import NegotiationAI

from src.automation.negotiation_controller import AutomatedNegotiationController
from src.services.response_monitor import ResponseMonitorService
from src.services.deal_completion_service import DealCompletionService

from src.notifications.telegram_bot import TelegramBot


class ResellingBotOrchestrator:
    """
    Hauptorchestrator für den Reselling-Bot
    Features:
    - Automatisches Scheduling aller Komponenten
    - Health Monitoring und Recovery
    - Graceful Shutdown
    - Performance-Optimierung
    - Error Recovery
    - Daily Statistics
    """
    
    def __init__(self):
        # Setup Logging
        self._setup_logging()
        self.logger = logging.getLogger(__name__)
        
        # Core Components
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        self.account_manager = AccountManager()
        
        # Scrapers
        self.clevertronic_scraper = None
        self.ebay_kleinanzeigen_scraper = None
        
        # AI Components
        self.gpt_communicator = None
        self.negotiation_ai = None
        
        # Automation Components (NEW)
        self.negotiation_controller = None
        self.response_monitor = None
        self.deal_completion_service = None
        
        # Notifications
        self.telegram_bot = None
        
        # State Management
        self.running = False
        self.shutdown_requested = False
        self.last_clevertronic_run = None
        self.last_ebay_run = None
        self.last_daily_summary = None
        self.automation_enabled = True  # NEW: Full automation flag
        
        # Performance Tracking
        self.start_time = None
        self.total_listings_processed = 0
        self.total_negotiations_started = 0
        self.total_deals_completed = 0
        self.total_automated_messages = 0  # NEW
        self.total_deals_ready = 0  # NEW
        
        # Health Monitoring
        self.component_health = {}
        self.last_health_check = None
        
        self.logger.info("Reselling-Bot Orchestrator initialisiert (Full Automation Mode)")
    
    def _setup_logging(self):
        """Konfiguriert zentrales Logging System"""
        try:
            # Log Directory erstellen
            log_dir = Path("/opt/reselling-bot/logs")
            log_dir.mkdir(parents=True, exist_ok=True)
            
            # Log-Konfiguration
            log_level = logging.INFO
            log_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
            
            # Root Logger konfigurieren
            logging.basicConfig(
                level=log_level,
                format=log_format,
                handlers=[
                    logging.FileHandler(log_dir / "reselling_bot.log"),
                    logging.StreamHandler(sys.stdout)
                ]
            )
            
            # Rotating File Handler für bessere Log-Verwaltung
            from logging.handlers import RotatingFileHandler
            file_handler = RotatingFileHandler(
                log_dir / "reselling_bot.log",
                maxBytes=10*1024*1024,  # 10MB
                backupCount=5
            )
            file_handler.setFormatter(logging.Formatter(log_format))
            
            # Root Logger aktualisieren
            root_logger = logging.getLogger()
            root_logger.handlers.clear()
            root_logger.addHandler(file_handler)
            root_logger.addHandler(logging.StreamHandler(sys.stdout))
            
        except Exception as e:
            print(f"Logging Setup fehlgeschlagen: {e}")
            # Fallback zu Basic Logging
            logging.basicConfig(level=logging.INFO, format=log_format)
    
    async def initialize_components(self):
        """Initialisiert alle Bot-Komponenten"""
        try:
            self.logger.info("Initialisiere Bot-Komponenten...")
            
            # Account Manager mit Master-Passwort initialisieren
            self.logger.info("Initialisiere Account Manager...")
            master_password = os.getenv('MASTER_PASSWORD')
            if not master_password:
                self.logger.error("MASTER_PASSWORD nicht in Umgebungsvariablen gefunden!")
                raise ValueError("MASTER_PASSWORD muss in .env gesetzt werden")
            await self.account_manager.initialize_with_password(master_password)
            
            # Telegram Bot zuerst (für Benachrichtigungen)
            self.logger.info("Starte Telegram Bot...")
            self.telegram_bot = TelegramBot()
            await self.telegram_bot.start_bot()
            
            # Scrapers initialisieren
            self.logger.info("Initialisiere Scrapers...")
            self.clevertronic_scraper = ClevertronicScraper()
            self.ebay_kleinanzeigen_scraper = EbayKleinanzeigenScraper()
            
            # AI Components initialisieren
            self.logger.info("Initialisiere AI-Komponenten...")
            self.gpt_communicator = GPTCommunicator()
            self.negotiation_ai = NegotiationAI()
            
            # Automation Components initialisieren (NEW)
            if self.automation_enabled:
                self.logger.info("Initialisiere Automation-Pipeline...")
                
                # Negotiation Controller
                self.negotiation_controller = AutomatedNegotiationController()
                await self.negotiation_controller.initialize(master_password)
                
                # Response Monitor
                self.response_monitor = ResponseMonitorService()
                await self.response_monitor.initialize(master_password)
                
                # Deal Completion Service
                self.deal_completion_service = DealCompletionService()
                await self.deal_completion_service.initialize()
                
                # Automatischer Login für eBay Kleinanzeigen (mit Timeout)
                self.logger.info("🔐 Führe automatischen eBay Kleinanzeigen Login durch...")
                try:
                    if self.negotiation_controller.messenger:
                        # Login mit 60 Sekunden Timeout
                        try:
                            login_success = await asyncio.wait_for(
                                self.negotiation_controller.messenger.login(),
                                timeout=60.0
                            )
                            if login_success:
                                self.logger.info("✅ eBay Kleinanzeigen Login erfolgreich!")
                                await self.telegram_bot.notify_system_alert(
                                    "login_success",
                                    "✅ eBay Kleinanzeigen Login erfolgreich!\n\nBot kann jetzt Nachrichten senden.",
                                    "low"
                                )
                            else:
                                self.logger.error("❌ eBay Kleinanzeigen Login fehlgeschlagen!")
                                await self.telegram_bot.notify_system_alert(
                                    "login_failed",
                                    "❌ eBay Kleinanzeigen Login fehlgeschlagen!\n\nBot läuft trotzdem weiter im Monitor-Modus.",
                                    "medium"
                                )
                                # Login-Fehler soll Bot nicht blockieren
                                self.logger.info("Bot läuft ohne Login weiter (nur Monitoring)")
                        except asyncio.TimeoutError:
                            self.logger.error("❌ Login Timeout nach 60 Sekunden!")
                            await self.telegram_bot.notify_system_alert(
                                "login_timeout",
                                "⏱️ eBay Kleinanzeigen Login Timeout!\n\nBot läuft trotzdem weiter im Monitor-Modus.",
                                "medium"
                            )
                            self.logger.info("Bot läuft nach Login-Timeout weiter")
                except Exception as e:
                    self.logger.error(f"Login-Fehler: {e}")
                    await self.error_handler.handle_error(e, "auto_login")
                    # Fehler soll Bot nicht blockieren
                    self.logger.info("Bot läuft trotz Login-Fehler weiter")
                
                # Response Monitor starten
                await self.response_monitor.start_monitoring()
                
                self.logger.info("✅ Vollautomatische Pipeline bereit!")
            
            # Initial Health Check
            await self._health_check()
            
            # System Ready Notification
            automation_status = "🤖 VOLLAUTOMATISCH" if self.automation_enabled else "📋 MONITORING ONLY"
            await self.telegram_bot.notify_system_alert(
                "system_startup",
                f"🚀 Reselling-Bot erfolgreich gestartet!\n\n"
                f"⚙️ Modus: {automation_status}\n"
                f"⏰ Zeit: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}\n"
                f"🖥️ Memory: {self.memory_manager.get_memory_info()['process']['rss_mb']}MB\n"
                f"💾 Database: {(await self.db.get_health_status())['status']}\n"
                f"🤖 GPT-4o: Bereit\n"
                f"📱 Telegram: Aktiv\n"
                f"🔄 Automation: {'Aktiv' if self.automation_enabled else 'Deaktiviert'}",
                "low"
            )
            
            self.logger.info("Alle Komponenten erfolgreich initialisiert")
            
        except Exception as e:
            self.logger.critical(f"Komponenten-Initialisierung fehlgeschlagen: {e}")
            await self.error_handler.handle_critical_error(e, "component_initialization")
            raise
    
    async def _health_check(self):
        """Führt Health-Check aller Komponenten durch"""
        try:
            health_status = {}
            
            # Database Health
            if self.db:
                health_status['database'] = await self.db.get_health_status()
            
            # Memory Health
            if self.memory_manager:
                health_status['memory'] = self.memory_manager.get_health_status()
            
            # Account Manager Health
            if self.account_manager:
                health_status['account_manager'] = self.account_manager.get_health_status()
            
            # Telegram Health
            if self.telegram_bot:
                health_status['telegram'] = self.telegram_bot.get_health_status()
            
            # GPT Communicator Health
            if self.gpt_communicator:
                health_status['gpt_communicator'] = self.gpt_communicator.get_health_status()
            
            # Negotiation AI Health
            if self.negotiation_ai:
                health_status['negotiation_ai'] = self.negotiation_ai.get_health_status()
            
            # Automation Components Health (NEW)
            if self.automation_enabled:
                if self.negotiation_controller:
                    health_status['negotiation_controller'] = self.negotiation_controller.get_health_status()
                
                if self.response_monitor:
                    health_status['response_monitor'] = self.response_monitor.get_health_status()
                
                if self.deal_completion_service:
                    health_status['deal_completion_service'] = self.deal_completion_service.get_health_status()
            
            self.component_health = health_status
            self.last_health_check = datetime.now()
            
            # Critical Health Issues prüfen
            critical_issues = []
            warning_issues = []
            
            for component, health in health_status.items():
                if health.get('status') == 'critical':
                    critical_issues.append(component)
                elif health.get('status') == 'warning':
                    warning_issues.append(component)
            
            # Critical Issues Notification
            if critical_issues:
                await self.telegram_bot.notify_system_alert(
                    "health_critical",
                    f"🚨 Kritische Health-Issues:\n" + '\n'.join(f"• {comp}" for comp in critical_issues),
                    "critical"
                )
            
            # Warning Issues (nur bei mehr als 3 Warnings)
            elif len(warning_issues) > 3:
                await self.telegram_bot.notify_system_alert(
                    "health_warning",
                    f"⚠️ Mehrere Komponenten-Warnungen:\n" + '\n'.join(f"• {comp}" for comp in warning_issues[:5]),
                    "medium"
                )
            
            self.logger.debug(f"Health Check abgeschlossen: {len(health_status)} Komponenten geprüft")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "health_check")
    
    async def run_clevertronic_monitoring(self):
        """Führt Clevertronic Preismonitoring aus"""
        try:
            self.logger.info("Starte Clevertronic Preismonitoring...")
            
            # Memory Check vor Scraping
            self.memory_manager.check_memory_usage()
            
            # Clevertronic Preise scrapen
            price_data = await self.clevertronic_scraper.get_current_market_prices()
            
            if price_data:
                self.logger.info(f"Clevertronic: {price_data.get('products_scraped', 0)} Produkte gescrapt")
                
                # Benachrichtigung über aktualisierte Preise
                await self.telegram_bot.notify_system_alert(
                    "price_update",
                    f"📊 Clevertronic Preise aktualisiert\n\n"
                    f"🔍 Produkte: {price_data.get('products_scraped', 0)}\n"
                    f"⏰ Zeit: {datetime.now().strftime('%H:%M:%S')}\n\n"
                    f"Neue Kauflimits wurden berechnet.",
                    "low"
                )
            
            self.last_clevertronic_run = datetime.now()
            
        except Exception as e:
            await self.error_handler.handle_error(e, "clevertronic_monitoring")
    
    async def run_ebay_kleinanzeigen_monitoring(self):
        """Führt eBay Kleinanzeigen Monitoring aus"""
        try:
            self.logger.info("Starte eBay Kleinanzeigen Monitoring...")
            
            # Memory Check
            self.memory_manager.check_memory_usage()
            
            # Produktkonfigurationen laden
            products = self.config.get_products()
            
            if not products:
                self.logger.warning("Keine Produktkonfigurationen gefunden")
                return
            
            # Alle Produkte scrapen
            all_results = await self.ebay_kleinanzeigen_scraper.search_all_products(products)
            
            total_new_listings = sum(len(listings) for listings in all_results.values())
            self.total_listings_processed += total_new_listings
            
            if total_new_listings > 0:
                self.logger.info(f"eBay Kleinanzeigen: {total_new_listings} neue Anzeigen gefunden")
                
                # Debug logging
                self.logger.info(f"Verarbeite {len(all_results)} Produktkategorien mit Anzeigen")
                
                # Neue Anzeigen verarbeiten
                await self._process_new_listings(all_results)
            
            self.last_ebay_run = datetime.now()
            
        except Exception as e:
            await self.error_handler.handle_error(e, "ebay_kleinanzeigen_monitoring")
    
    async def _process_new_listings(self, listings_by_product: Dict[str, List[Dict]]):
        """Verarbeitet neue Anzeigen mit GPT-4o Analyse und startet Automation"""
        try:
            self.logger.info(f"Starte Verarbeitung von {sum(len(l) for l in listings_by_product.values())} Anzeigen")
            
            for product_type, listings in listings_by_product.items():
                self.logger.info(f"Verarbeite {len(listings)} Anzeigen für Produkt: {product_type}")
                
                for listing in listings:
                    try:
                        # GPT-4o Analyse durchführen
                        self.logger.info(f"Analysiere Anzeige: {listing.get('title', 'Unknown')}")
                        
                        # Verkäufer-Analyse
                        seller_analysis = await self.gpt_communicator.analyze_seller_profile(listing)
                        
                        # Authentizitäts-Analyse
                        authenticity_analysis = await self.gpt_communicator.analyze_product_authenticity(listing)
                        
                        # Risiko-Bewertung
                        overall_risk = authenticity_analysis.get('overall_risk', 'medium')
                        authenticity_score = authenticity_analysis.get('authenticity_score', 5)
                        
                        # Filter: Nur sehr schlechte Deals rausfiltern
                        if overall_risk == 'high' and authenticity_score < 3:
                            self.logger.info(f"Anzeige gefiltert (Risk: {overall_risk}, Auth: {authenticity_score})")
                            await self.db.update_listing_status(listing['id'], 'filtered_high_risk')
                            continue
                        
                        # Preisberechnung mit Verhandlungsspielraum
                        product_config = self.config.get_product(product_type)
                        listing_price = listing.get('price', 0)
                        max_buy_price = product_config.get('price_limits', {}).get('max_buy_price', 999)
                        negotiation_tolerance = product_config.get('negotiation_tolerance', 1.2)  # 20% Toleranz
                        max_negotiation_price = max_buy_price * negotiation_tolerance
                        
                        # Preis deutlich über Verhandlungsgrenze
                        if listing_price > max_negotiation_price:
                            self.logger.info(f"Anzeige zu teuer für Verhandlung: {listing_price}€ > {max_negotiation_price:.0f}€")
                            await self.db.update_listing_status(listing['id'], 'filtered_price')
                            continue
                        
                        # Preis über Maximum aber verhandelbar
                        if listing_price > max_buy_price:
                            self.logger.info(f"Anzeige über Maximum, starte aggressive Verhandlung: {listing_price}€ (Max: {max_buy_price}€)")
                            listing['needs_aggressive_negotiation'] = True
                        
                        # Potentieller Gewinn berechnen
                        min_sell_price = product_config.get('price_limits', {}).get('min_sell_price', 0)
                        
                        # Bei aggressiver Verhandlung rechnen wir mit max_buy_price als Ziel
                        if listing.get('needs_aggressive_negotiation'):
                            potential_profit = min_sell_price - max_buy_price
                            self.logger.info(f"Aggressive Verhandlung - Zielgewinn bei {max_buy_price}€: {potential_profit}€")
                        else:
                            potential_profit = min_sell_price - listing_price
                        
                        # Bei aggressiver Verhandlung akzeptieren wir niedrigeren Gewinn
                        min_acceptable_profit = product_config.get('target_profit', 50) * 0.7 if listing.get('needs_aggressive_negotiation') else product_config.get('target_profit', 50)
                        
                        if potential_profit < min_acceptable_profit:
                            self.logger.info(f"Gewinn zu niedrig: {potential_profit}€ < {min_acceptable_profit}€")
                            await self.db.update_listing_status(listing['id'], 'filtered_profit')
                            continue
                        
                        # Guter Deal gefunden!
                        self.logger.info(f"GUTER DEAL: {listing.get('title')} - Profit: {potential_profit}€")
                        
                        combined_analysis = {
                            **authenticity_analysis,
                            **seller_analysis,
                            'potential_profit': potential_profit
                        }
                        
                        # AUTOMATION: Automatische Verhandlung starten (NEW)
                        if self.automation_enabled and self.negotiation_controller:
                            self.logger.info(f"🤖 Starte automatische Verhandlung für: {listing.get('title')}")
                            
                            # Listing-Daten für Automation erweitern
                            enhanced_listing = {
                                **listing,
                                'analysis': combined_analysis,
                                'product_config': product_config,
                                'profit_calculation': {
                                    'potential_profit': potential_profit,
                                    'listing_price': listing_price,
                                    'max_buy_price': max_buy_price,
                                    'min_sell_price': min_sell_price
                                }
                            }
                            
                            # Automatische Verhandlung starten
                            negotiation_started = await self.negotiation_controller.start_automated_negotiation(enhanced_listing)
                            
                            if negotiation_started:
                                self.total_negotiations_started += 1
                                await self.db.update_listing_status(listing['id'], 'negotiation_started')
                                self.logger.info(f"✅ Automatische Verhandlung erfolgreich gestartet")
                            else:
                                self.logger.warning(f"❌ Automatische Verhandlung konnte nicht gestartet werden")
                                # Fallback: Normale Benachrichtigung
                                await self.telegram_bot.notify_new_deal(listing, combined_analysis)
                        else:
                            # Fallback: Normale Deal-Benachrichtigung (wenn Automation deaktiviert)
                            await self.telegram_bot.notify_new_deal(listing, combined_analysis)
                        
                        # Kurze Pause zwischen Analysen
                        await asyncio.sleep(2)
                        
                    except Exception as e:
                        self.logger.error(f"Fehler bei Verarbeitung von {listing.get('title', 'Unknown')}: {str(e)}")
                        await self.error_handler.handle_error(e, f"process_listing_{listing.get('id', 'unknown')}")
                        continue
                
        except Exception as e:
            self.logger.error(f"Kritischer Fehler in _process_new_listings: {str(e)}")
            await self.error_handler.handle_error(e, "process_new_listings")
    
    async def run_daily_summary(self):
        """Erstellt und sendet tägliche Zusammenfassung"""
        try:
            self.logger.info("Erstelle tägliche Zusammenfassung...")
            
            # Statistiken sammeln
            bot_stats = await self.db.get_bot_statistics()
            
            # Performance-Metriken
            uptime_hours = (datetime.now() - self.start_time).total_seconds() / 3600 if self.start_time else 0
            
            # Memory-Status
            memory_info = self.memory_manager.get_memory_info()
            
            # Zusammenfassung erstellen
            summary_stats = {
                'scraping': {
                    'listings_found': self.total_listings_processed,
                    'new_listings': bot_stats.get('listings', {}).get('total', 0)
                },
                'negotiations': {
                    'active': len(await self.negotiation_ai.get_active_negotiations()) if self.negotiation_ai else 0,
                    'successful': bot_stats.get('communications', {}).get('total_messages', 0),
                    'success_rate': bot_stats.get('communications', {}).get('success_rate', 0)
                },
                'system': {
                    'uptime_hours': round(uptime_hours, 1),
                    'memory_usage_mb': memory_info.get('process', {}).get('rss_mb', 0),
                    'error_count': self.error_handler.error_count
                },
                'profit': {
                    'average': 0,  # TODO: Aus abgeschlossenen Deals berechnen
                    'total': 0
                }
            }
            
            # Daily Summary senden
            await self.telegram_bot.send_daily_summary(summary_stats)
            
            # Database Cleanup
            await self.db.cleanup_old_data(days=30)
            
            self.last_daily_summary = datetime.now()
            self.logger.info("Tägliche Zusammenfassung versendet")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "daily_summary")
    
    async def _run_automation_maintenance(self):
        """Führt Wartungsarbeiten für Automation-Komponenten aus"""
        try:
            self.logger.debug("Starte Automation-Maintenance...")
            
            # Response Monitor Maintenance
            if self.response_monitor:
                await self.response_monitor.run_monitoring_cycle()
            
            # Negotiation Controller Maintenance
            if self.negotiation_controller:
                await self.negotiation_controller.run_monitoring_cycle()
            
            # Deal Completion Service Maintenance
            if self.deal_completion_service:
                await self.deal_completion_service.run_maintenance_cycle()
            
            # Statistics aktualisieren
            self._update_automation_statistics()
            
            self.logger.debug("Automation-Maintenance abgeschlossen")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "automation_maintenance")
    
    def _update_automation_statistics(self):
        """Aktualisiert Automation-Statistiken"""
        try:
            if self.negotiation_controller:
                controller_stats = self.negotiation_controller.get_statistics()
                self.total_automated_messages = controller_stats.get('messages_sent', 0)
                
            if self.deal_completion_service:
                deal_stats = self.deal_completion_service.get_statistics()
                self.total_deals_ready = deal_stats.get('deals_approved', 0)
                
        except Exception as e:
            self.logger.error(f"Update Automation Statistics Fehler: {e}")
    
    async def _setup_scheduler(self):
        """Konfiguriert Scheduling für alle wiederkehrenden Tasks"""
        try:
            # Clevertronic Monitoring (einmal pro Woche)
            clevertronic_interval = self.config.get('monitoring.clevertronic.check_interval', 604800)  # 7 Tage
            
            # eBay Kleinanzeigen Monitoring (alle 5 Minuten)
            ebay_interval = self.config.get('monitoring.ebay_kleinanzeigen.check_interval', 300)  # 5min
            
            # Health Check (alle 5 Minuten)
            health_interval = 300
            
            # Daily Summary (jeden Tag um 20:00)
            daily_summary_time = "20:00"
            
            self.logger.info(f"Scheduler konfiguriert:")
            self.logger.info(f"- Clevertronic: alle {clevertronic_interval}s")
            self.logger.info(f"- eBay Kleinanzeigen: alle {ebay_interval}s") 
            self.logger.info(f"- Health Check: alle {health_interval}s")
            self.logger.info(f"- Daily Summary: {daily_summary_time}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "setup_scheduler")
    
    async def _run_scheduled_tasks(self):
        """Hauptloop für geplante Tasks"""
        # Initiale Delays für bessere Verteilung
        last_clevertronic = datetime.now() - timedelta(hours=3)
        last_ebay = datetime.now() - timedelta(minutes=5)
        last_health = datetime.now() - timedelta(minutes=5)
        last_daily = datetime.now() - timedelta(days=1)
        last_automation_maintenance = datetime.now() - timedelta(minutes=10)  # NEW
        
        while self.running and not self.shutdown_requested:
            try:
                current_time = datetime.now()
                
                # Clevertronic Monitoring (einmal pro Woche)
                if (current_time - last_clevertronic).total_seconds() >= 604800:
                    await self.run_clevertronic_monitoring()
                    last_clevertronic = current_time
                
                # eBay Kleinanzeigen Monitoring (alle 5 Minuten)
                if (current_time - last_ebay).total_seconds() >= 300:
                    await self.run_ebay_kleinanzeigen_monitoring()
                    last_ebay = current_time
                
                # Health Check (alle 5 Minuten)
                if (current_time - last_health).total_seconds() >= 300:
                    await self._health_check()
                    last_health = current_time
                
                # Automation Maintenance (alle 10 Minuten) - NEW
                if self.automation_enabled and (current_time - last_automation_maintenance).total_seconds() >= 600:
                    await self._run_automation_maintenance()
                    last_automation_maintenance = current_time
                
                # Daily Summary (einmal pro Tag um 20:00)
                if (current_time.hour == 20 and current_time.minute < 5 and 
                    (current_time - last_daily).total_seconds() >= 86400):
                    await self.run_daily_summary()
                    last_daily = current_time
                
                # Telegram Queue verarbeiten
                if self.telegram_bot:
                    await self.telegram_bot.process_queued_notifications()
                
                # Memory Management
                self.memory_manager.check_memory_usage()
                
                # Kurze Pause
                await asyncio.sleep(10)  # 10 Sekunden zwischen Checks
                
            except Exception as e:
                await self.error_handler.handle_critical_error(e, "scheduled_tasks_loop")
                await asyncio.sleep(60)  # Längere Pause bei Fehlern
    
    async def start(self):
        """Startet den Reselling-Bot"""
        try:
            self.logger.info("🚀 Starte Reselling-Bot...")
            self.start_time = datetime.now()
            self.running = True
            
            # Komponenten initialisieren
            await self.initialize_components()
            
            # Scheduler konfigurieren
            await self._setup_scheduler()
            
            self.logger.info("✅ Reselling-Bot erfolgreich gestartet!")
            
            # Initial eBay Run für sofortige Ergebnisse (mit Timeout)
            self.logger.info("Führe initialen eBay Kleinanzeigen Scan durch...")
            try:
                # 5 Minuten Timeout für initialen Scan
                await asyncio.wait_for(
                    self.run_ebay_kleinanzeigen_monitoring(),
                    timeout=300.0
                )
            except asyncio.TimeoutError:
                self.logger.error("Initialer eBay Scan Timeout nach 5 Minuten!")
            except Exception as e:
                self.logger.error(f"Fehler beim initialen eBay Scan: {e}")
            
            # Hauptloop starten
            self.logger.info("Starte Hauptloop für regelmäßige Tasks...")
            await self._run_scheduled_tasks()
            
        except KeyboardInterrupt:
            self.logger.info("Shutdown durch User-Interrupt...")
            await self.shutdown()
        except Exception as e:
            self.logger.critical(f"Kritischer Fehler beim Start: {e}")
            await self.error_handler.handle_critical_error(e, "bot_startup")
            raise
    
    async def shutdown(self, signal_num=None):
        """Graceful Shutdown des Bots"""
        try:
            signal_name = signal.Signals(signal_num).name if signal_num else "MANUAL"
            self.logger.info(f"🛑 Shutdown eingeleitet (Signal: {signal_name})")
            
            self.shutdown_requested = True
            self.running = False
            
            # Shutdown Notification
            if self.telegram_bot:
                await self.telegram_bot.notify_system_alert(
                    "system_shutdown",
                    f"🛑 Reselling-Bot wird heruntergefahren...\n\n"
                    f"⏰ Uptime: {(datetime.now() - self.start_time).total_seconds() / 3600:.1f}h\n"
                    f"📊 Anzeigen verarbeitet: {self.total_listings_processed}\n"
                    f"💬 Verhandlungen gestartet: {self.total_negotiations_started}\n"
                    f"✅ Deals abgeschlossen: {self.total_deals_completed}",
                    "medium"
                )
            
            # Komponenten sauber herunterfahren
            cleanup_tasks = []
            
            # Automation Components zuerst (NEW)
            if self.automation_enabled:
                if self.response_monitor:
                    cleanup_tasks.append(self.response_monitor.cleanup())
                
                if self.negotiation_controller:
                    cleanup_tasks.append(self.negotiation_controller.cleanup())
                
                if self.deal_completion_service:
                    cleanup_tasks.append(self.deal_completion_service.cleanup())
            
            # Core Components
            if self.clevertronic_scraper:
                cleanup_tasks.append(self.clevertronic_scraper.cleanup())
            
            if self.ebay_kleinanzeigen_scraper:
                cleanup_tasks.append(self.ebay_kleinanzeigen_scraper.cleanup())
            
            if self.gpt_communicator:
                cleanup_tasks.append(self.gpt_communicator.cleanup())
            
            if self.negotiation_ai:
                cleanup_tasks.append(self.negotiation_ai.cleanup())
            
            if self.telegram_bot:
                cleanup_tasks.append(self.telegram_bot.cleanup())
            
            # Alle Cleanup-Tasks parallel ausführen
            if cleanup_tasks:
                await asyncio.gather(*cleanup_tasks, return_exceptions=True)
            
            # Memory Cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("✅ Reselling-Bot sauber heruntergefahren")
            
        except Exception as e:
            self.logger.error(f"Fehler beim Shutdown: {e}")
    
    def get_status(self) -> Dict:
        """Gibt aktuellen Bot-Status zurück"""
        uptime = (datetime.now() - self.start_time).total_seconds() if self.start_time else 0
        
        status = {
            'running': self.running,
            'automation_enabled': self.automation_enabled,
            'uptime_seconds': uptime,
            'start_time': self.start_time.isoformat() if self.start_time else None,
            'last_clevertronic_run': self.last_clevertronic_run.isoformat() if self.last_clevertronic_run else None,
            'last_ebay_run': self.last_ebay_run.isoformat() if self.last_ebay_run else None,
            'last_health_check': self.last_health_check.isoformat() if self.last_health_check else None,
            'component_health': self.component_health,
            'performance': {
                'total_listings_processed': self.total_listings_processed,
                'total_negotiations_started': self.total_negotiations_started,
                'total_deals_completed': self.total_deals_completed,
                'total_automated_messages': self.total_automated_messages,
                'total_deals_ready': self.total_deals_ready
            }
        }
        
        # Automation-spezifische Statistiken hinzufügen
        if self.automation_enabled:
            automation_stats = {}
            
            if self.negotiation_controller:
                automation_stats['negotiation_controller'] = self.negotiation_controller.get_statistics()
            
            if self.response_monitor:
                automation_stats['response_monitor'] = self.response_monitor.get_statistics()
            
            if self.deal_completion_service:
                automation_stats['deal_completion_service'] = self.deal_completion_service.get_statistics()
            
            status['automation_statistics'] = automation_stats
        
        return status


async def main():
    """Hauptfunktion"""
    try:
        # Working Directory setzen
        os.chdir("/opt/reselling-bot")
        
        # Bot-Orchestrator erstellen
        bot = ResellingBotOrchestrator()
        
        # Signal Handlers für graceful shutdown
        def signal_handler(sig_num, frame):
            """Signal Handler für SIGINT/SIGTERM"""
            print(f"\nSignal {sig_num} empfangen. Starte Shutdown...")
            asyncio.create_task(bot.shutdown(sig_num))
        
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
        
        # Bot starten
        await bot.start()
        
    except KeyboardInterrupt:
        print("\nProgramm durch User beendet")
    except Exception as e:
        print(f"Kritischer Fehler: {e}")
        sys.exit(1)


if __name__ == "__main__":
    """
    Reselling-Bot Startpunkt
    
    Environment Variables erforderlich:
    - OPENAI_API_KEY
    - TELEGRAM_BOT_TOKEN
    - TELEGRAM_CHAT_ID
    
    Optional:
    - EMAIL_* für Email-Alerts
    """
    
    # Python Version Check
    if sys.version_info < (3, 8):
        print("❌ Python 3.8+ erforderlich")
        sys.exit(1)
    
    # Environment Check
    required_env_vars = ['OPENAI_API_KEY', 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID']
    missing_vars = [var for var in required_env_vars if not os.getenv(var)]
    
    if missing_vars:
        print(f"❌ Fehlende Environment Variables: {', '.join(missing_vars)}")
        print("💡 Siehe .env.example für Konfiguration")
        sys.exit(1)
    
    print("🤖 Reselling-Bot v1.0.0")
    print("=" * 50)
    
    # Async Event Loop starten
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Auf Wiedersehen!")
    except Exception as e:
        print(f"💥 Unerwarteter Fehler: {e}")
        sys.exit(1)