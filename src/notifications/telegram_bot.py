"""
Telegram Bot für Reselling-Bot
Rich Messages mit Inline-Buttons für Deal-Management und Notifications
"""

import asyncio
import logging
import time
from typing import Dict, List, Optional, Any, Callable
from datetime import datetime, timedelta
from io import BytesIO

import telegram
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update, Bot, InputMediaPhoto
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
from telegram.constants import ParseMode
import aiohttp

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..intelligence.negotiation_ai import NegotiationAI


class TelegramBot:
    """
    Telegram Bot für Reselling-Bot Notifications und Management
    Features:
    - Rich Messages mit Bildern und Formatierung
    - Inline-Buttons für interaktive Aktionen
    - Deal-Benachrichtigungen in Echtzeit
    - Verhandlungs-Management Interface
    - System-Monitoring und Alerts
    - Quiet Hours Support
    - Image Previews
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        
        self.logger = logging.getLogger(__name__)
        
        # Telegram Configuration
        self.telegram_config = self.config.get_telegram_config()
        self.bot_token = self.telegram_config.get('bot_token')
        self.chat_id = self.telegram_config.get('chat_id')
        
        if not self.bot_token or not self.chat_id:
            raise ValueError("Telegram Bot Token oder Chat ID fehlt in Environment")
        
        # Bot Setup
        self.bot = Bot(token=self.bot_token)
        self.application = Application.builder().token(self.bot_token).build()
        
        # Configuration
        self.rich_messages = self.telegram_config.get('rich_messages', True)
        self.inline_buttons = self.telegram_config.get('inline_buttons', True)
        self.image_preview = self.telegram_config.get('image_preview', True)
        
        # Notification Types
        self.notification_types = self.telegram_config.get('notification_types', {})
        self.quiet_hours = self.telegram_config.get('quiet_hours', {})
        
        # State Management
        self.pending_approvals = {}  # Callbacks für User-Entscheidungen
        self.active_deals = {}       # Aktive Deal-Nachrichten
        self.notification_queue = [] # Warteschlange für Benachrichtigungen
        
        # Statistics
        self.messages_sent = 0
        self.interactions_processed = 0
        self.errors_count = 0
        
        # Negotiation AI Integration
        self.negotiation_ai = None  # Wird bei Bedarf initialisiert
        
        # Setup Handlers
        self._setup_handlers()
        
        self.logger.info(f"Telegram Bot initialisiert (Chat ID: {self.chat_id})")
    
    def _setup_handlers(self):
        """Registriert Telegram Bot Handlers"""
        # Command Handlers
        self.application.add_handler(CommandHandler("start", self._handle_start))
        self.application.add_handler(CommandHandler("status", self._handle_status))
        self.application.add_handler(CommandHandler("stats", self._handle_stats))
        self.application.add_handler(CommandHandler("negotiations", self._handle_negotiations))
        self.application.add_handler(CommandHandler("help", self._handle_help))
        
        # Callback Query Handler für Inline-Buttons
        self.application.add_handler(CallbackQueryHandler(self._handle_callback_query))
    
    def _is_quiet_hours(self) -> bool:
        """Prüft ob aktuell Quiet Hours sind"""
        if not self.quiet_hours.get('enabled', False):
            return False
        
        now = datetime.now().time()
        start_time = datetime.strptime(self.quiet_hours.get('start', '22:00'), '%H:%M').time()
        end_time = datetime.strptime(self.quiet_hours.get('end', '08:00'), '%H:%M').time()
        
        if start_time <= end_time:
            return start_time <= now <= end_time
        else:
            # Overnight quiet hours
            return now >= start_time or now <= end_time
    
    async def _send_message(self, text: str, reply_markup=None, parse_mode=None, 
                           images: List[str] = None, silent: bool = False) -> Optional[int]:
        """
        Sendet Nachricht mit Rich Message Support
        
        Args:
            text: Nachrichtentext
            reply_markup: Inline Keyboard
            parse_mode: Markdown/HTML
            images: Liste von Bild-URLs
            silent: Stumme Benachrichtigung
            
        Returns:
            Message ID oder None bei Fehler
        """
        try:
            # Quiet Hours prüfen
            if not silent and self._is_quiet_hours():
                # In Queue einreihen für später
                self.notification_queue.append({
                    'text': text,
                    'reply_markup': reply_markup,
                    'parse_mode': parse_mode,
                    'images': images,
                    'timestamp': datetime.now().isoformat()
                })
                self.logger.info("Nachricht in Queue (Quiet Hours)")
                return None
            
            # Memory Check
            self.memory_manager.check_memory_usage()
            
            message_id = None
            
            # Bilder senden falls vorhanden
            if images and self.image_preview:
                try:
                    media_group = []
                    for i, image_url in enumerate(images[:10]):  # Max 10 Bilder
                        if await self._is_image_accessible(image_url):
                            media_group.append(InputMediaPhoto(
                                media=image_url,
                                caption=text if i == 0 else None,  # Caption nur beim ersten Bild
                                parse_mode=parse_mode
                            ))
                    
                    if media_group:
                        messages = await self.bot.send_media_group(
                            chat_id=self.chat_id,
                            media=media_group,
                            disable_notification=silent
                        )
                        message_id = messages[0].message_id if messages else None
                        
                        # Inline-Buttons separat senden falls vorhanden
                        if reply_markup:
                            button_msg = await self.bot.send_message(
                                chat_id=self.chat_id,
                                text="⬆️ Aktionen:",
                                reply_markup=reply_markup,
                                disable_notification=True
                            )
                            # Message ID des Button-Messages zurückgeben
                            message_id = button_msg.message_id
                        
                        self.messages_sent += 1
                        return message_id
                
                except Exception as e:
                    self.logger.warning(f"Fehler beim Senden der Bilder: {e}")
                    # Fallback zu Text-only
            
            # Text-Nachricht senden
            parse_mode_enum = None
            if parse_mode == 'markdown':
                parse_mode_enum = ParseMode.MARKDOWN_V2
            elif parse_mode == 'html':
                parse_mode_enum = ParseMode.HTML
            
            message = await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode_enum,
                disable_notification=silent,
                disable_web_page_preview=False
            )
            
            message_id = message.message_id
            self.messages_sent += 1
            
            return message_id
            
        except Exception as e:
            self.errors_count += 1
            await self.error_handler.handle_error(e, "telegram_send_message")
            return None
    
    async def _is_image_accessible(self, image_url: str) -> bool:
        """Prüft ob Bild erreichbar ist"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.head(image_url, timeout=5) as response:
                    return response.status == 200
        except:
            return False
    
    async def notify_new_deal(self, listing_data: Dict, analysis: Dict = None) -> Optional[int]:
        """
        Benachrichtigung über neuen interessanten Deal
        
        Args:
            listing_data: Anzeigendaten
            analysis: Optional GPT-4o Analyse
            
        Returns:
            Message ID
        """
        try:
            if not self.notification_types.get('new_deal', True):
                return None
            
            # Rich Message erstellen
            title = listing_data.get('title', 'Unbekanntes Produkt')
            price = listing_data.get('price', 0)
            location = listing_data.get('location', 'Unbekannt')
            platform = listing_data.get('platform', 'unknown')
            url = listing_data.get('url', '')
            
            # Produktkonfiguration für Profit-Berechnung
            product_config = self.config.get_product(listing_data.get('product_type', ''))
            potential_profit = 0
            
            if product_config:
                min_sell_price = product_config.get('price_limits', {}).get('min_sell_price', 0)
                if min_sell_price > price:
                    potential_profit = min_sell_price - price
            
            # Message Text zusammenstellen - OHNE MARKDOWN für bessere Kompatibilität
            text = f"🔥 NEUER DEAL GEFUNDEN\n\n"
            text += f"📱 {title}\n"
            text += f"💰 Preis: {price}€\n"
            text += f"📍 Ort: {location}\n"
            text += f"🌐 Plattform: {platform.replace('_', ' ').title()}\n"
            
            if potential_profit > 0:
                text += f"💸 Potentieller Gewinn: ~{potential_profit}€\n"
            
            if analysis:
                authenticity_score = analysis.get('authenticity_score', 0)
                overall_risk = analysis.get('overall_risk', 'medium')
                
                text += f"\n🔍 GPT-4o Analyse:\n"
                text += f"✅ Authentizität: {authenticity_score}/10\n"
                text += f"⚠️ Risiko: {overall_risk.upper()}\n"
            
            text += f"\n🔗 Link: {url}"
            
            # Inline-Buttons erstellen
            keyboard = []
            
            if self.inline_buttons:
                keyboard.append([
                    InlineKeyboardButton("✅ Verhandlung starten", callback_data=f"start_negotiation_{listing_data['id']}"),
                    InlineKeyboardButton("❌ Ignorieren", callback_data=f"ignore_deal_{listing_data['id']}")
                ])
                
                keyboard.append([
                    InlineKeyboardButton("🔍 Details", callback_data=f"deal_details_{listing_data['id']}"),
                    InlineKeyboardButton("📊 Analyse", callback_data=f"deal_analysis_{listing_data['id']}")
                ])
                
                keyboard.append([
                    InlineKeyboardButton("📱 App öffnen", url=url)
                ])
            
            reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
            
            # Bilder extrahieren
            images = listing_data.get('images', [])[:3]  # Max 3 Bilder für Preview
            
            # Nachricht senden - OHNE Parse-Mode
            message_id = await self._send_message(
                text=text,
                reply_markup=reply_markup,
                parse_mode=None,
                images=images
            )
            
            # Deal in aktive Liste aufnehmen
            if message_id:
                self.active_deals[listing_data['id']] = {
                    'message_id': message_id,
                    'listing_data': listing_data,
                    'analysis': analysis,
                    'created_at': datetime.now().isoformat()
                }
            
            self.logger.info(f"Neuer Deal benachrichtigt: {title}")
            return message_id
            
        except Exception as e:
            await self.error_handler.handle_error(e, "notify_new_deal")
            return None
    
    async def notify_negotiation_update(self, negotiation_id: str, phase: str, 
                                       message: str, success: bool = True) -> Optional[int]:
        """
        Benachrichtigung über Verhandlungs-Update
        
        Args:
            negotiation_id: Verhandlungs-ID
            phase: Aktuelle Phase
            message: Gesendete/Empfangene Nachricht
            success: Erfolgsstatus
            
        Returns:
            Message ID
        """
        try:
            if not self.notification_types.get('negotiation_success', True):
                return None
            
            # Phase Icons
            phase_icons = {
                'interest': '💌',
                'verification': '🔍',
                'negotiation': '💰',
                'follow_up': '📞'
            }
            
            icon = phase_icons.get(phase.lower(), '📩')
            status_emoji = '✅' if success else '❌'
            
            text = f"{icon} Verhandlungs-Update\n\n"
            text += f"🆔 ID: `{negotiation_id}`\n"
            text += f"📋 Phase: {phase.title()}\n"
            text += f"{status_emoji} Status: {'Erfolgreich' if success else 'Fehler'}\n\n"
            text += f"💬 Nachricht:\n```\n{message[:200]}{'...' if len(message) > 200 else ''}\n```"
            
            # Inline-Buttons
            keyboard = []
            if self.inline_buttons:
                keyboard.append([
                    InlineKeyboardButton("📊 Status", callback_data=f"negotiation_status_{negotiation_id}"),
                    InlineKeyboardButton("📋 Verlauf", callback_data=f"negotiation_history_{negotiation_id}")
                ])
            
            reply_markup = InlineKeyboardMarkup(keyboard) if keyboard else None
            
            return await self._send_message(
                text=text,
                reply_markup=reply_markup,
                parse_mode=None
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, "notify_negotiation_update")
            return None
    
    async def notify_system_alert(self, alert_type: str, message: str, severity: str = 'medium') -> Optional[int]:
        """
        System-Alert Benachrichtigung
        
        Args:
            alert_type: Typ des Alerts
            message: Alert-Nachricht
            severity: Schweregrad (low/medium/high/critical)
            
        Returns:
            Message ID
        """
        try:
            if not self.notification_types.get('system_alerts', True):
                return None
            
            # Severity Icons
            severity_icons = {
                'low': '🟡',
                'medium': '🟠',
                'high': '🔴',
                'critical': '🚨'
            }
            
            icon = severity_icons.get(severity, '🟠')
            
            text = f"{icon} SYSTEM ALERT\n\n"
            text += f"📋 Typ: {alert_type}\n"
            text += f"⚠️ Schweregrad: {severity.upper()}\n"
            text += f"🕐 Zeit: {datetime.now().strftime('%H:%M:%S')}\n\n"
            text += f"📝 Details:\n```\n{message}\n```"
            
            # Critical Alerts immer sofort senden
            silent = severity != 'critical'
            
            return await self._send_message(
                text=text,
                parse_mode=None,
                silent=silent
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, "notify_system_alert")
            return None
    
    async def send_daily_summary(self, stats: Dict) -> Optional[int]:
        """
        Tägliche Zusammenfassung
        
        Args:
            stats: Statistiken Dictionary
            
        Returns:
            Message ID
        """
        try:
            if not self.notification_types.get('daily_summary', True):
                return None
            
            date_str = datetime.now().strftime('%d.%m.%Y')
            
            text = f"📊 TAGESSTATISTIK - {date_str}\n\n"
            
            # Scraping Stats
            listings_found = stats.get('scraping', {}).get('listings_found', 0)
            new_listings = stats.get('scraping', {}).get('new_listings', 0)
            
            text += f"🔍 Scraping:\n"
            text += f"• Anzeigen gefunden: {listings_found}\n"
            text += f"• Neue Anzeigen: {new_listings}\n\n"
            
            # Negotiations Stats
            negotiations = stats.get('negotiations', {})
            active_negotiations = negotiations.get('active', 0)
            successful_negotiations = negotiations.get('successful', 0)
            
            text += f"💬 Verhandlungen:\n"
            text += f"• Aktiv: {active_negotiations}\n"
            text += f"• Erfolgreich heute: {successful_negotiations}\n\n"
            
            # System Health
            health = stats.get('system', {})
            memory_usage = health.get('memory_usage_mb', 0)
            error_count = health.get('error_count', 0)
            
            text += f"🖥️ System:\n"
            text += f"• Memory: {memory_usage}MB\n"
            text += f"• Fehler: {error_count}\n\n"
            
            # Performance
            success_rate = negotiations.get('success_rate', 0)
            avg_profit = stats.get('profit', {}).get('average', 0)
            
            text += f"📈 Performance:\n"
            text += f"• Erfolgsrate: {success_rate}%\n"
            text += f"• Ø Gewinn: {avg_profit}€\n"
            
            return await self._send_message(
                text=text,
                parse_mode=None
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, "send_daily_summary")
            return None
    
    async def _handle_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handler für /start Command"""
        welcome_text = """
🤖 *Reselling-Bot gestartet!*

Willkommen beim intelligenten Reselling-Bot. Ich überwache kontinuierlich eBay Kleinanzeigen und andere Plattformen nach profitablen Deals.

📋 *Verfügbare Commands:*
• /status - System-Status
• /stats - Statistiken
• /negotiations - Aktive Verhandlungen  
• /help - Hilfe

🔔 Du erhältst automatisch Benachrichtigungen über:
• Neue interessante Deals
• Verhandlungs-Updates
• System-Alerts
• Tägliche Zusammenfassungen

Viel Erfolg beim Reselling! 💰
        """
        
        await update.message.reply_text(
            welcome_text,
            parse_mode=ParseMode.MARKDOWN_V2
        )
    
    async def _handle_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handler für /status Command"""
        try:
            # System Health von verschiedenen Komponenten
            db_health = await self.db.get_health_status()
            memory_health = self.memory_manager.get_health_status()
            
            text = f"🖥️ *SYSTEM STATUS*\n\n"
            
            # Database
            db_status = db_health.get('status', 'unknown')
            db_emoji = '✅' if db_status == 'healthy' else '⚠️' if db_status == 'warning' else '❌'
            text += f"{db_emoji} Datenbank: {db_status}\n"
            
            # Memory
            memory_status = memory_health.get('status', 'unknown')
            memory_emoji = '✅' if memory_status == 'healthy' else '⚠️' if memory_status == 'warning' else '❌'
            memory_mb = memory_health.get('memory_mb', 0)
            text += f"{memory_emoji} Memory: {memory_status} ({memory_mb}MB)\n"
            
            # Active Negotiations
            active_negotiations = len(self.active_deals)
            text += f"💬 Aktive Deals: {active_negotiations}\n"
            
            # Telegram Stats
            text += f"📱 Nachrichten gesendet: {self.messages_sent}\n"
            text += f"🔧 Interaktionen: {self.interactions_processed}\n"
            
            if self.errors_count > 0:
                text += f"❌ Fehler: {self.errors_count}\n"
            
            await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN_V2)
            
        except Exception as e:
            await self.error_handler.handle_error(e, "telegram_status_command")
    
    async def _handle_stats(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handler für /stats Command"""
        try:
            # Statistiken von DB laden
            bot_stats = await self.db.get_bot_statistics()
            
            text = f"📊 *STATISTIKEN*\n\n"
            
            # Listings
            listings = bot_stats.get('listings', {})
            text += f"📋 *Anzeigen (7 Tage):*\n"
            text += f"• Total: {listings.get('total', 0)}\n"
            text += f"• Kontaktiert: {listings.get('contacted', 0)}\n"
            text += f"• Gekauft: {listings.get('purchased', 0)}\n"
            text += f"• Ø Preis: {listings.get('avg_price', 0)}€\n\n"
            
            # Communications
            communications = bot_stats.get('communications', {})
            text += f"💬 *Kommunikation:*\n"
            text += f"• Nachrichten: {communications.get('total_messages', 0)}\n"
            text += f"• Erfolgsrate: {communications.get('success_rate', 0)}%\n"
            text += f"• Ø Antwortzeit: {communications.get('avg_response_time', 0)}min\n\n"
            
            # Platforms
            platforms = bot_stats.get('platforms', {})
            text += f"🌐 *Plattformen:*\n"
            for platform, count in platforms.items():
                platform_name = platform.replace('_', ' ').title()
                text += f"• {platform_name}: {count}\n"
            
            await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN_V2)
            
        except Exception as e:
            await self.error_handler.handle_error(e, "telegram_stats_command")
    
    async def _handle_negotiations(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handler für /negotiations Command"""
        try:
            if not self.negotiation_ai:
                self.negotiation_ai = NegotiationAI()
            
            active_negotiations = await self.negotiation_ai.get_active_negotiations()
            
            if not active_negotiations:
                text = "💬 Aktuell keine aktiven Verhandlungen"
            else:
                text = f"💬 *AKTIVE VERHANDLUNGEN ({len(active_negotiations)})*\n\n"
                
                for i, neg in enumerate(active_negotiations[:5], 1):  # Max 5 anzeigen
                    listing_data = neg.get('listing_data', {})
                    title = listing_data.get('title', 'Unbekannt')[:30]
                    price = listing_data.get('price', 0)
                    phase = neg.get('current_phase', {}).name if hasattr(neg.get('current_phase', {}), 'name') else 'Unknown'
                    
                    text += f"{i}. *{title}*\n"
                    text += f"   💰 {price}€ | 📋 {phase}\n\n"
            
            await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN_V2)
            
        except Exception as e:
            await self.error_handler.handle_error(e, "telegram_negotiations_command")
    
    async def _handle_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handler für /help Command"""
        help_text = """
📚 *HILFE - RESELLING-BOT*

🤖 *Was macht der Bot?*
Der Bot überwacht automatisch eBay Kleinanzeigen und andere Plattformen nach profitablen Apple- und Gaming-Produkten. Bei interessanten Deals wirst du sofort benachrichtigt.

💬 *Wie funktioniert das?*
1. Bot findet interessante Anzeige
2. GPT-4o analysiert Authentizität & Gewinnpotential
3. Du erhältst Benachrichtigung mit Details
4. Per Klick startest du eine intelligente Verhandlung
5. KI führt 3-Phasen Kommunikation durch
6. Du wirst über Fortschritte informiert

📋 *Commands:*
• /start - Bot starten
• /status - System-Status prüfen
• /stats - Detaillierte Statistiken
• /negotiations - Aktive Verhandlungen
• /help - Diese Hilfe

🔔 *Benachrichtigungen:*
• 🔥 Neue Deals
• 💬 Verhandlungs-Updates  
• 🚨 System-Alerts
• 📊 Tägliche Zusammenfassung

⚙️ *Einstellungen:*
Quiet Hours: 22:00 - 08:00 (konfiguierbar)
Fokus auf: AirPods Pro, Nintendo Switch
Max. Kaufpreis: Dynamisch basierend auf Clevertronic

Bei Fragen oder Problemen check die Logs! 🔧
        """
        
        await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN_V2)
    
    async def _handle_callback_query(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Handler für Inline-Button Callbacks"""
        try:
            query = update.callback_query
            callback_data = query.data
            
            self.interactions_processed += 1
            
            # Callback Data parsen
            action, *params = callback_data.split('_', 2)
            
            if action == 'start' and params[0] == 'negotiation':
                listing_id = params[1]
                await self._handle_start_negotiation(query, listing_id)
                
            elif action == 'ignore' and params[0] == 'deal':
                listing_id = params[1]
                await self._handle_ignore_deal(query, listing_id)
                
            elif action == 'deal' and params[0] == 'details':
                listing_id = params[1]
                await self._handle_deal_details(query, listing_id)
                
            elif action == 'deal' and params[0] == 'analysis':
                listing_id = params[1]
                await self._handle_deal_analysis(query, listing_id)
                
            elif action == 'negotiation' and params[0] == 'status':
                negotiation_id = params[1]
                await self._handle_negotiation_status(query, negotiation_id)
                
            else:
                await query.answer("Unbekannte Aktion", show_alert=True)
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"telegram_callback_{callback_data}")
            await query.answer("Fehler bei der Verarbeitung", show_alert=True)
    
    async def _handle_start_negotiation(self, query, listing_id: str):
        """Startet Verhandlung für Deal"""
        try:
            # Listing-Daten aus aktiven Deals holen
            deal_data = self.active_deals.get(listing_id)
            if not deal_data:
                await query.answer("Deal nicht mehr verfügbar", show_alert=True)
                return
            
            # Negotiation AI initialisieren falls nötig
            if not self.negotiation_ai:
                self.negotiation_ai = NegotiationAI()
            
            # Verhandlung starten
            negotiation_id = await self.negotiation_ai.start_negotiation(deal_data['listing_data'])
            
            if negotiation_id:
                await query.answer("✅ Verhandlung gestartet!")
                
                # Nachricht aktualisieren
                new_text = f"✅ *VERHANDLUNG GESTARTET*\n\n"
                new_text += f"🆔 Negotiation ID: `{negotiation_id}`\n"
                new_text += f"📱 Produkt: {deal_data['listing_data'].get('title', 'Unknown')}\n"
                new_text += f"💰 Preis: {deal_data['listing_data'].get('price', 0)}€\n\n"
                new_text += f"Die KI führt jetzt eine intelligente 3-Phasen Verhandlung durch. Du erhältst Updates über den Fortschritt."
                
                await query.edit_message_text(
                    text=new_text,
                    parse_mode=ParseMode.MARKDOWN_V2
                )
            else:
                await query.answer("❌ Fehler beim Starten der Verhandlung", show_alert=True)
                
        except Exception as e:
            await self.error_handler.handle_error(e, f"start_negotiation_{listing_id}")
            await query.answer("❌ Fehler aufgetreten", show_alert=True)
    
    async def _handle_ignore_deal(self, query, listing_id: str):
        """Ignoriert Deal"""
        try:
            # Deal aus aktiven Deals entfernen
            if listing_id in self.active_deals:
                del self.active_deals[listing_id]
            
            # Listing als ignoriert markieren
            await self.db.update_listing_status(listing_id, 'ignored')
            
            await query.answer("✅ Deal ignoriert")
            
            # Nachricht aktualisieren
            await query.edit_message_text(
                text="❌ *DEAL IGNORIERT*\n\nDieser Deal wurde ignoriert und wird nicht mehr angezeigt.",
                parse_mode=ParseMode.MARKDOWN_V2
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"ignore_deal_{listing_id}")
            await query.answer("❌ Fehler aufgetreten", show_alert=True)
    
    async def _handle_deal_details(self, query, listing_id: str):
        """Zeigt Deal-Details"""
        try:
            deal_data = self.active_deals.get(listing_id)
            if not deal_data:
                await query.answer("Deal nicht verfügbar", show_alert=True)
                return
            
            listing = deal_data['listing_data']
            
            details_text = f"🔍 *DEAL DETAILS*\n\n"
            details_text += f"📱 *{listing.get('title', 'Unknown')}*\n\n"
            details_text += f"💰 Preis: {listing.get('price', 0)}€\n"
            details_text += f"📍 Standort: {listing.get('location', 'Unknown')}\n"
            details_text += f"🌐 Plattform: {listing.get('platform', 'unknown').replace('_', ' ').title()}\n"
            details_text += f"🕐 Gefunden: {listing.get('scraped_at', 'Unknown')}\n\n"
            
            if listing.get('description'):
                desc = listing['description'][:300]
                details_text += f"📝 Beschreibung:\n```\n{desc}{'...' if len(listing['description']) > 300 else ''}\n```\n\n"
            
            details_text += f"🔗 [Anzeige öffnen]({listing.get('url', '')})"
            
            await query.answer()
            await query.message.reply_text(
                details_text,
                parse_mode=ParseMode.MARKDOWN_V2
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"deal_details_{listing_id}")
            await query.answer("❌ Fehler beim Laden der Details", show_alert=True)
    
    async def _handle_deal_analysis(self, query, listing_id: str):
        """Zeigt GPT-4o Analyse"""
        try:
            deal_data = self.active_deals.get(listing_id)
            if not deal_data:
                await query.answer("Deal nicht verfügbar", show_alert=True)
                return
            
            analysis = deal_data.get('analysis', {})
            
            analysis_text = f"🤖 *GPT-4o ANALYSE*\n\n"
            
            # Authenticity
            auth_score = analysis.get('authenticity_score', 0)
            auth_emoji = '✅' if auth_score >= 7 else '⚠️' if auth_score >= 5 else '❌'
            analysis_text += f"{auth_emoji} Authentizität: {auth_score}/10\n"
            
            # Risk Assessment
            risk = analysis.get('overall_risk', 'medium')
            risk_emoji = '🟢' if risk == 'low' else '🟡' if risk == 'medium' else '🔴'
            analysis_text += f"{risk_emoji} Risiko: {risk.upper()}\n"
            
            # Photo Quality
            photo_quality = analysis.get('photo_quality', 'medium')
            analysis_text += f"📸 Foto-Qualität: {photo_quality}\n"
            
            # Suspicious Features
            suspicious = analysis.get('suspicious_features', [])
            if suspicious:
                analysis_text += f"\n⚠️ Verdächtige Merkmale:\n"
                for feature in suspicious[:3]:
                    analysis_text += f"• {feature}\n"
            
            # Price Realism
            price_realism = analysis.get('price_realism', 'medium')
            analysis_text += f"\n💰 Preis-Realismus: {price_realism}"
            
            await query.answer()
            await query.message.reply_text(
                analysis_text,
                parse_mode=ParseMode.MARKDOWN_V2
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"deal_analysis_{listing_id}")
            await query.answer("❌ Fehler beim Laden der Analyse", show_alert=True)
    
    async def _handle_negotiation_status(self, query, negotiation_id: str):
        """Zeigt Verhandlungs-Status"""
        # Placeholder - würde Negotiation AI Status abfragen
        await query.answer("Feature in Entwicklung", show_alert=True)
    
    async def process_queued_notifications(self):
        """Verarbeitet Warteschlange für Quiet Hours"""
        try:
            if self._is_quiet_hours() or not self.notification_queue:
                return
            
            # Alle Nachrichten aus Queue senden
            queue_copy = self.notification_queue.copy()
            self.notification_queue.clear()
            
            for notification in queue_copy:
                await self._send_message(
                    text=notification['text'],
                    reply_markup=notification.get('reply_markup'),
                    parse_mode=notification.get('parse_mode'),
                    images=notification.get('images'),
                    silent=True  # Quiet als catch-up
                )
                
                # Kurze Pause zwischen Nachrichten
                await asyncio.sleep(1)
            
            if queue_copy:
                self.logger.info(f"{len(queue_copy)} Nachrichten aus Queue versendet")
                
        except Exception as e:
            await self.error_handler.handle_error(e, "process_queued_notifications")
    
    def get_statistics(self) -> Dict:
        """Gibt Telegram Bot Statistiken zurück"""
        return {
            'messages_sent': self.messages_sent,
            'interactions_processed': self.interactions_processed,
            'errors_count': self.errors_count,
            'active_deals': len(self.active_deals),
            'queued_notifications': len(self.notification_queue),
            'chat_id': self.chat_id
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health Status zurück"""
        error_rate = (self.errors_count / max(self.messages_sent, 1)) * 100
        
        if error_rate <= 5:
            status = 'healthy'
        elif error_rate <= 15:
            status = 'warning'
        else:
            status = 'critical'
        
        return {
            'status': status,
            'error_rate': round(error_rate, 1),
            'bot_token_configured': bool(self.bot_token),
            'chat_id_configured': bool(self.chat_id),
            'messages_sent': self.messages_sent
        }
    
    async def start_bot(self):
        """Startet Telegram Bot"""
        try:
            await self.application.initialize()
            await self.application.start()
            
            # Bot Info laden
            bot_info = await self.bot.get_me()
            self.logger.info(f"Telegram Bot gestartet: @{bot_info.username}")
            
            # Test-Nachricht senden
            await self.notify_system_alert(
                "bot_startup",
                f"Reselling-Bot erfolgreich gestartet!\nBot: @{bot_info.username}\nZeit: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}",
                "low"
            )
            
        except Exception as e:
            await self.error_handler.handle_error(e, "telegram_bot_start")
            raise
    
    async def stop_bot(self):
        """Stoppt Telegram Bot"""
        try:
            await self.application.stop()
            await self.application.shutdown()
            
            self.logger.info("Telegram Bot gestoppt")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "telegram_bot_stop")
    
    async def cleanup(self):
        """Cleanup Ressourcen"""
        try:
            # Queue leeren
            self.notification_queue.clear()
            self.active_deals.clear()
            
            # Bot stoppen
            await self.stop_bot()
            
            # Memory Cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("Telegram Bot Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Cleanup Fehler: {e}")


# Test-Funktion
async def test_telegram_bot():
    """Test-Funktion für Telegram Bot"""
    try:
        bot = TelegramBot()
        
        # Test-Deal Benachrichtigung
        test_listing = {
            'id': 'test_telegram_123',
            'title': 'Apple AirPods Pro 2. Generation - Sehr gut erhalten',
            'price': 180,
            'location': 'Berlin',
            'platform': 'ebay_kleinanzeigen',
            'url': 'https://example.com/test',
            'product_type': 'airpods_pro_2',
            'images': []
        }
        
        test_analysis = {
            'authenticity_score': 8,
            'overall_risk': 'low',
            'photo_quality': 'high',
            'price_realism': 'high'
        }
        
        # Bot starten
        await bot.start_bot()
        
        # Test-Benachrichtigung
        await bot.notify_new_deal(test_listing, test_analysis)
        
        # System Alert Test
        await bot.notify_system_alert("test_alert", "Test Alert vom Telegram Bot", "low")
        
        # Statistiken
        stats = bot.get_statistics()
        print(f"Telegram Bot Statistiken: {stats}")
        
    except Exception as e:
        print(f"Telegram Bot Test fehlgeschlagen: {e}")
    
    finally:
        if 'bot' in locals():
            await bot.cleanup()


if __name__ == "__main__":
    asyncio.run(test_telegram_bot())