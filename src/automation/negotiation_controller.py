"""
Vollautomatischer Negotiation Controller
Orchestriert komplette Verkäufer-Kommunikation ohne manuelle Eingriffe
"""

import asyncio
import json
import logging
import random
import time
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from enum import Enum

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..utils.account_manager import AccountManager
from ..intelligence.gpt_communicator import GPTCommunicator
from ..intelligence.negotiation_ai import NegotiationAI, CommunicationPhase
from ..automation.ebay_kleinanzeigen_messenger import EbayKleinanzeigenMessenger
from ..notifications.telegram_bot import TelegramBot


class NegotiationStatus(Enum):
    PENDING = "pending"
    ANALYZING = "analyzing"
    MESSAGING = "messaging"
    WAITING_RESPONSE = "waiting_response"
    NEGOTIATING = "negotiating"
    DEAL_READY = "deal_ready"
    REJECTED = "rejected"
    FAILED = "failed"
    COMPLETED = "completed"


class AutomatedNegotiationController:
    """
    Vollautomatischer Controller für Verkäufer-Verhandlungen
    Features:
    - Vollständige Automatisierung ohne manuelle Eingriffe
    - GPT-4o powered Verkäufer-Analyse und Kommunikation
    - 3-Phasen Verhandlungssystem
    - Response-Monitoring und automatische Antworten
    - Deal-Completion Detection mit Telegram-Alerts
    - Account-Rotation für Skalierung
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        self.account_manager = AccountManager()
        
        # AI Components
        self.gpt_communicator = GPTCommunicator()
        self.negotiation_ai = NegotiationAI()
        
        # Communication Components
        self.messenger = EbayKleinanzeigenMessenger()
        # Der Messenger bekommt den gleichen Account Manager
        self.messenger.account_manager = self.account_manager
        self.telegram_bot = TelegramBot()
        
        self.logger = logging.getLogger(__name__)
        
        # Configuration
        self.max_concurrent_negotiations = self.config.get('negotiation.max_concurrent', 5)
        self.response_check_interval = self.config.get('negotiation.response_check_interval', 300)  # 5min
        self.max_message_delay = self.config.get('negotiation.max_message_delay', 3600)  # 1h
        self.negotiation_timeout_hours = self.config.get('negotiation.timeout_hours', 48)
        
        # State Management
        self.active_negotiations = {}
        self.last_response_check = {}
        self.message_queue = []
        self.is_running = False
        
        # Statistics
        self.stats = {
            'negotiations_started': 0,
            'deals_completed': 0,
            'success_rate': 0.0,
            'avg_negotiation_time': 0.0,
            'messages_sent': 0,
            'responses_received': 0
        }
        
        self.logger.info("Automated Negotiation Controller initialisiert")
    
    async def initialize(self, master_password: str = None):
        """Initialisiert Controller mit Account-Management"""
        try:
            # Account Manager mit Master-Passwort initialisieren
            if master_password:
                await self.account_manager.initialize_with_password(master_password)
            
            # Komponenten initialisieren
            await self.gpt_communicator.initialize()
            await self.negotiation_ai.initialize()
            await self.telegram_bot.initialize()
            
            # Aktive Verhandlungen aus DB laden
            await self._load_active_negotiations()
            
            self.logger.info("Negotiation Controller vollständig initialisiert")
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, "controller_initialization")
            return False
    
    async def start_automated_negotiation(self, listing_data: Dict) -> bool:
        """
        Startet vollautomatische Verhandlung für eine Anzeige
        
        Args:
            listing_data: Anzeigen-Daten vom Monitor
            
        Returns:
            True wenn Verhandlung gestartet
        """
        try:
            listing_url = listing_data.get('url', '')
            listing_id = listing_data.get('id', listing_url.split('/')[-1])
            
            # Prüfen ob bereits in Verhandlung
            if listing_id in self.active_negotiations:
                self.logger.debug(f"Verhandlung bereits aktiv: {listing_id}")
                return False
            
            # Concurrent-Limit prüfen
            if len(self.active_negotiations) >= self.max_concurrent_negotiations:
                self.logger.warning("Maximum concurrent negotiations erreicht")
                return False
            
            self.logger.info(f"Starte automatische Verhandlung: {listing_data.get('title', 'Unknown')}")
            
            # Verhandlungs-Session erstellen
            negotiation_session = {
                'listing_id': listing_id,
                'listing_data': listing_data,
                'status': NegotiationStatus.ANALYZING,
                'created_at': datetime.now(),
                'last_activity': datetime.now(),
                'current_phase': CommunicationPhase.INTEREST,
                'messages_sent': 0,
                'responses_received': 0,
                'seller_profile': None,
                'negotiation_strategy': None,
                'conversation_history': [],
                'deal_terms': {},
                'telegram_message_id': None
            }
            
            # In aktive Verhandlungen aufnehmen
            self.active_negotiations[listing_id] = negotiation_session
            
            # In Datenbank speichern
            await self._save_negotiation_session(negotiation_session)
            
            # Asynchrone Verhandlung starten
            asyncio.create_task(self._process_negotiation(listing_id))
            
            self.stats['negotiations_started'] += 1
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"start_negotiation_{listing_data.get('id', 'unknown')}")
            return False
    
    async def _process_negotiation(self, listing_id: str):
        """Verarbeitet vollständige Verhandlung automatisch"""
        try:
            session = self.active_negotiations.get(listing_id)
            if not session:
                return
            
            listing_data = session['listing_data']
            
            # Phase 1: Verkäufer und Anzeige analysieren
            analysis_result = await self._analyze_listing_and_seller(session)
            if not analysis_result:
                await self._end_negotiation(listing_id, NegotiationStatus.FAILED, "Analyse fehlgeschlagen")
                return
            
            # Phase 2: Initiale Nachricht senden
            if not await self._send_initial_message(session):
                await self._end_negotiation(listing_id, NegotiationStatus.FAILED, "Initiale Nachricht fehlgeschlagen")
                return
            
            # Phase 3: Response-Monitoring starten
            await self._start_response_monitoring(listing_id)
            
            # Telegram Notification für gestartete Verhandlung
            await self.telegram_bot.notify_negotiation_started(listing_data, session['seller_profile'])
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"process_negotiation_{listing_id}")
            await self._end_negotiation(listing_id, NegotiationStatus.FAILED, str(e))
    
    async def _analyze_listing_and_seller(self, session: Dict) -> bool:
        """Analysiert Anzeige und Verkäufer mit GPT-4o"""
        try:
            session['status'] = NegotiationStatus.ANALYZING
            listing_data = session['listing_data']
            
            # Verkäufer-Profil analysieren
            seller_analysis = await self.gpt_communicator.analyze_seller_profile(listing_data)
            if not seller_analysis:
                return False
            
            session['seller_profile'] = seller_analysis
            
            # Authentizitäts-Prüfung
            authenticity_check = await self.gpt_communicator.analyze_product_authenticity(listing_data)
            
            # Red-Flag Check
            red_flags = await self.gpt_communicator.detect_red_flags(listing_data)
            
            # Zu viele Red-Flags = Verhandlung ablehnen
            if red_flags.get('risk_score', 0) > 0.7:
                self.logger.warning(f"Hohe Red-Flag Score: {red_flags.get('risk_score')}")
                return False
            
            # Verhandlungsstrategie wählen
            strategy = await self.negotiation_ai.select_strategy(
                seller_analysis, 
                listing_data,
                authenticity_check
            )
            
            session['negotiation_strategy'] = strategy
            session['authenticity_check'] = authenticity_check
            session['red_flags'] = red_flags
            
            self.logger.info(f"Analyse abgeschlossen - Strategie: {strategy.get('type', 'unknown')}")
            return True
            
        except Exception as e:
            self.logger.error(f"Listing-Analyse Fehler: {e}")
            return False
    
    async def _send_initial_message(self, session: Dict) -> bool:
        """Sendet erste automatische Nachricht"""
        try:
            session['status'] = NegotiationStatus.MESSAGING
            
            # Initiale Nachricht von Negotiation AI generieren
            initial_message = await self.negotiation_ai.generate_message(
                session['current_phase'],
                session['listing_data'],
                session['seller_profile'],
                session['negotiation_strategy'],
                session['conversation_history']
            )
            
            if not initial_message:
                return False
            
            # Login und Nachricht senden
            login_success = await self.messenger.login()
            if not login_success:
                self.logger.error("Login zu eBay Kleinanzeigen fehlgeschlagen")
                return False
            
            # Nachricht senden
            message_sent = await self.messenger.send_message_to_listing(
                session['listing_data']['url'],
                initial_message['text']
            )
            
            if message_sent:
                # Conversation History aktualisieren
                session['conversation_history'].append({
                    'timestamp': datetime.now().isoformat(),
                    'sender': 'bot',
                    'message': initial_message['text'],
                    'phase': session['current_phase'].value,
                    'strategy': session['negotiation_strategy']['type']
                })
                
                session['messages_sent'] += 1
                session['last_activity'] = datetime.now()
                session['status'] = NegotiationStatus.WAITING_RESPONSE
                
                # Statistics aktualisieren
                self.stats['messages_sent'] += 1
                
                self.logger.info(f"Initiale Nachricht gesendet: {session['listing_id']}")
                return True
            
            return False
            
        except Exception as e:
            self.logger.error(f"Initial Message Fehler: {e}")
            return False
    
    async def _start_response_monitoring(self, listing_id: str):
        """Startet kontinuierliches Response-Monitoring"""
        try:
            session = self.active_negotiations.get(listing_id)
            if not session:
                return
            
            # Response-Check Timer setzen
            self.last_response_check[listing_id] = time.time()
            
            self.logger.debug(f"Response-Monitoring gestartet: {listing_id}")
            
        except Exception as e:
            self.logger.error(f"Response-Monitoring Start Fehler: {e}")
    
    async def check_for_responses(self):
        """Prüft auf Verkäufer-Antworten und reagiert automatisch"""
        try:
            if not self.active_negotiations:
                return
            
            # Neue Nachrichten von eBay Kleinanzeigen abrufen
            new_messages = await self.messenger.check_for_responses()
            
            for message in new_messages:
                await self._process_seller_response(message)
            
        except Exception as e:
            await self.error_handler.handle_error(e, "check_for_responses")
    
    async def _process_seller_response(self, message: Dict):
        """Verarbeitet Verkäufer-Antwort automatisch"""
        try:
            # Zugehörige Verhandlung finden
            listing_id = self._match_message_to_negotiation(message)
            if not listing_id:
                return
            
            session = self.active_negotiations.get(listing_id)
            if not session:
                return
            
            self.logger.info(f"Verkäufer-Antwort erhalten: {listing_id}")
            
            # Nachricht zur Conversation History hinzufügen
            session['conversation_history'].append({
                'timestamp': datetime.now().isoformat(),
                'sender': 'seller',
                'message': message.get('preview', ''),
                'raw_data': message
            })
            
            session['responses_received'] += 1
            session['last_activity'] = datetime.now()
            session['status'] = NegotiationStatus.NEGOTIATING
            
            # GPT-4o Antwort analysieren lassen
            response_analysis = await self.gpt_communicator.analyze_seller_response(
                message,
                session['conversation_history'],
                session['seller_profile']
            )
            
            # Automatische Antwort generieren
            auto_response = await self._generate_auto_response(session, response_analysis)
            
            if auto_response:
                # Antwort senden
                await self._send_auto_response(session, auto_response)
            
            # Deal-Completion prüfen
            await self._check_deal_completion(session, response_analysis)
            
            # Statistics aktualisieren
            self.stats['responses_received'] += 1
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"process_seller_response")
    
    def _match_message_to_negotiation(self, message: Dict) -> Optional[str]:
        """Matched eingehende Nachricht zu aktiver Verhandlung"""
        try:
            # Einfache Implementierung: Subject/Sender matching
            message_subject = message.get('subject', '').lower()
            
            for listing_id, session in self.active_negotiations.items():
                listing_title = session['listing_data'].get('title', '').lower()
                
                # Title-Match
                if any(word in message_subject for word in listing_title.split()[:3]):
                    return listing_id
            
            return None
            
        except Exception as e:
            self.logger.error(f"Message matching error: {e}")
            return None
    
    async def _generate_auto_response(self, session: Dict, response_analysis: Dict) -> Optional[Dict]:
        """Generiert automatische Antwort basierend auf Verkäufer-Response"""
        try:
            # Aktuelle Phase und Strategie ermitteln
            current_phase = session['current_phase']
            next_phase = self._determine_next_phase(session, response_analysis)
            
            if next_phase != current_phase:
                session['current_phase'] = next_phase
                self.logger.info(f"Phase-Wechsel: {current_phase.value} → {next_phase.value}")
            
            # Automatische Antwort generieren
            auto_message = await self.negotiation_ai.generate_message(
                session['current_phase'],
                session['listing_data'],
                session['seller_profile'],
                session['negotiation_strategy'],
                session['conversation_history'],
                response_analysis
            )
            
            return auto_message
            
        except Exception as e:
            self.logger.error(f"Auto-Response Generation Fehler: {e}")
            return None
    
    def _determine_next_phase(self, session: Dict, response_analysis: Dict) -> CommunicationPhase:
        """Bestimmt nächste Verhandlungsphase basierend auf Verkäufer-Response"""
        try:
            current_phase = session['current_phase']
            seller_intent = response_analysis.get('intent', 'neutral')
            
            # Phase-Logik
            if current_phase == CommunicationPhase.INTEREST:
                if seller_intent in ['positive', 'interested']:
                    return CommunicationPhase.VERIFICATION
                elif seller_intent == 'price_question':
                    return CommunicationPhase.NEGOTIATION
            
            elif current_phase == CommunicationPhase.VERIFICATION:
                if response_analysis.get('authenticity_confirmed', False):
                    return CommunicationPhase.NEGOTIATION
            
            elif current_phase == CommunicationPhase.NEGOTIATION:
                if response_analysis.get('deal_accepted', False):
                    return CommunicationPhase.FOLLOW_UP
            
            return current_phase
            
        except Exception as e:
            self.logger.error(f"Phase determination error: {e}")
            return session['current_phase']
    
    async def _send_auto_response(self, session: Dict, auto_response: Dict):
        """Sendet automatische Antwort"""
        try:
            # Rate-Limiting respektieren
            await asyncio.sleep(random.uniform(30, 90))  # 30-90 Sekunden Delay
            
            # Nachricht senden
            message_sent = await self.messenger.send_message_to_listing(
                session['listing_data']['url'],
                auto_response['text']
            )
            
            if message_sent:
                # Conversation History aktualisieren
                session['conversation_history'].append({
                    'timestamp': datetime.now().isoformat(),
                    'sender': 'bot',
                    'message': auto_response['text'],
                    'phase': session['current_phase'].value,
                    'auto_response': True
                })
                
                session['messages_sent'] += 1
                session['last_activity'] = datetime.now()
                session['status'] = NegotiationStatus.WAITING_RESPONSE
                
                self.stats['messages_sent'] += 1
                
                self.logger.info(f"Auto-Response gesendet: {session['listing_id']}")
            
        except Exception as e:
            self.logger.error(f"Auto-Response Send Fehler: {e}")
    
    async def _check_deal_completion(self, session: Dict, response_analysis: Dict):
        """Prüft ob Deal abgeschlossen werden kann"""
        try:
            # Deal-Completion Indikatoren
            deal_indicators = [
                response_analysis.get('deal_accepted', False),
                response_analysis.get('price_agreed', False),
                response_analysis.get('meeting_suggested', False),
                'ja' in response_analysis.get('extracted_text', '').lower(),
                'deal' in response_analysis.get('extracted_text', '').lower()
            ]
            
            # Mindestens 2 positive Indikatoren erforderlich
            if sum(deal_indicators) >= 2:
                await self._finalize_deal(session, response_analysis)
            
        except Exception as e:
            self.logger.error(f"Deal Completion Check Fehler: {e}")
    
    async def _finalize_deal(self, session: Dict, response_analysis: Dict):
        """Finalisiert Deal und sendet Telegram-Alert"""
        try:
            listing_id = session['listing_id']
            
            # Deal-Terms extrahieren
            deal_terms = {
                'agreed_price': response_analysis.get('final_price'),
                'meeting_location': response_analysis.get('meeting_location'),
                'contact_info': response_analysis.get('contact_info'),
                'final_message': session['conversation_history'][-1]['message']
            }
            
            session['deal_terms'] = deal_terms
            session['status'] = NegotiationStatus.DEAL_READY
            
            # Telegram Alert für finalen Deal
            telegram_msg_id = await self.telegram_bot.notify_deal_ready(
                session['listing_data'],
                deal_terms,
                session['conversation_history']
            )
            
            session['telegram_message_id'] = telegram_msg_id
            
            # Aus aktiven Verhandlungen entfernen aber in DB behalten
            await self._end_negotiation(listing_id, NegotiationStatus.DEAL_READY, "Deal bereit für Abschluss")
            
            self.stats['deals_completed'] += 1
            self._update_success_rate()
            
            self.logger.info(f"Deal finalisiert: {listing_id}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"finalize_deal_{session.get('listing_id', 'unknown')}")
    
    async def _end_negotiation(self, listing_id: str, status: NegotiationStatus, reason: str = None):
        """Beendet Verhandlung und räumt auf"""
        try:
            session = self.active_negotiations.get(listing_id)
            if not session:
                return
            
            session['status'] = status
            session['end_reason'] = reason
            session['ended_at'] = datetime.now()
            
            # Negotiation-Time berechnen
            start_time = session['created_at']
            end_time = session['ended_at']
            duration = (end_time - start_time).total_seconds() / 3600  # Stunden
            
            # Finale DB-Speicherung
            await self._save_negotiation_session(session)
            
            # Aus aktiven Verhandlungen entfernen
            del self.active_negotiations[listing_id]
            
            # Cleanup
            if listing_id in self.last_response_check:
                del self.last_response_check[listing_id]
            
            self.logger.info(f"Verhandlung beendet: {listing_id} - Status: {status.value} - Dauer: {duration:.1f}h")
            
        except Exception as e:
            self.logger.error(f"End Negotiation Fehler: {e}")
    
    async def _save_negotiation_session(self, session: Dict):
        """Speichert Verhandlungs-Session in Datenbank"""
        try:
            # Erweiterte Session-Daten für DB
            db_data = {
                'listing_id': session['listing_id'],
                'listing_url': session['listing_data'].get('url'),
                'listing_title': session['listing_data'].get('title'),
                'seller_name': session['listing_data'].get('seller_name'),
                'status': session['status'].value if isinstance(session['status'], NegotiationStatus) else session['status'],
                'created_at': session['created_at'].isoformat() if isinstance(session['created_at'], datetime) else session['created_at'],
                'last_activity': session['last_activity'].isoformat() if isinstance(session['last_activity'], datetime) else session['last_activity'],
                'messages_sent': session['messages_sent'],
                'responses_received': session['responses_received'],
                'conversation_history': json.dumps(session['conversation_history']),
                'seller_profile': json.dumps(session.get('seller_profile', {})),
                'deal_terms': json.dumps(session.get('deal_terms', {})),
                'telegram_message_id': session.get('telegram_message_id')
            }
            
            # Upsert in negotiations Tabelle
            await self.db.execute("""
                INSERT OR REPLACE INTO negotiations 
                (listing_id, listing_url, listing_title, seller_name, status, created_at, 
                 last_activity, messages_sent, responses_received, conversation_history, 
                 seller_profile, deal_terms, telegram_message_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                db_data['listing_id'], db_data['listing_url'], db_data['listing_title'],
                db_data['seller_name'], db_data['status'], db_data['created_at'],
                db_data['last_activity'], db_data['messages_sent'], db_data['responses_received'],
                db_data['conversation_history'], db_data['seller_profile'], 
                db_data['deal_terms'], db_data['telegram_message_id']
            ))
            
        except Exception as e:
            self.logger.error(f"Save Negotiation Session Fehler: {e}")
    
    async def _load_active_negotiations(self):
        """Lädt aktive Verhandlungen aus Datenbank"""
        try:
            # Nur aktive Verhandlungen laden
            active_statuses = [
                NegotiationStatus.ANALYZING.value,
                NegotiationStatus.MESSAGING.value,
                NegotiationStatus.WAITING_RESPONSE.value,
                NegotiationStatus.NEGOTIATING.value
            ]
            
            results = await self.db.fetchall("""
                SELECT * FROM negotiations 
                WHERE status IN ({})
                AND datetime(last_activity) > datetime('now', '-48 hours')
            """.format(','.join('?' * len(active_statuses))), tuple(active_statuses))
            
            for row in results:
                session = self._db_row_to_session(row)
                if session:
                    self.active_negotiations[session['listing_id']] = session
            
            self.logger.info(f"Aktive Verhandlungen geladen: {len(self.active_negotiations)}")
            
        except Exception as e:
            self.logger.error(f"Load Active Negotiations Fehler: {e}")
    
    def _db_row_to_session(self, row) -> Optional[Dict]:
        """Konvertiert DB-Row zu Session-Dictionary"""
        try:
            session = {
                'listing_id': row['listing_id'],
                'listing_data': {
                    'url': row['listing_url'],
                    'title': row['listing_title'],
                    'seller_name': row['seller_name']
                },
                'status': NegotiationStatus(row['status']),
                'created_at': datetime.fromisoformat(row['created_at']),
                'last_activity': datetime.fromisoformat(row['last_activity']),
                'messages_sent': row['messages_sent'],
                'responses_received': row['responses_received'],
                'conversation_history': json.loads(row['conversation_history']) if row['conversation_history'] else [],
                'seller_profile': json.loads(row['seller_profile']) if row['seller_profile'] else {},
                'deal_terms': json.loads(row['deal_terms']) if row['deal_terms'] else {},
                'telegram_message_id': row['telegram_message_id'],
                'current_phase': CommunicationPhase.INTEREST  # Default
            }
            
            return session
            
        except Exception as e:
            self.logger.error(f"DB Row Conversion Fehler: {e}")
            return None
    
    def _update_success_rate(self):
        """Aktualisiert Success-Rate Statistiken"""
        try:
            if self.stats['negotiations_started'] > 0:
                self.stats['success_rate'] = (
                    self.stats['deals_completed'] / self.stats['negotiations_started']
                ) * 100
        except:
            pass
    
    async def run_monitoring_cycle(self):
        """Führt einen Monitoring-Zyklus für alle aktiven Verhandlungen aus"""
        try:
            if not self.active_negotiations:
                return
            
            current_time = time.time()
            
            # Response-Checks für alle aktiven Verhandlungen
            for listing_id in list(self.active_negotiations.keys()):
                last_check = self.last_response_check.get(listing_id, 0)
                
                # Response-Check alle 5 Minuten
                if current_time - last_check >= self.response_check_interval:
                    await self.check_for_responses()
                    self.last_response_check[listing_id] = current_time
            
            # Timeout-Check für Verhandlungen
            await self._check_negotiation_timeouts()
            
            # Memory Cleanup
            self.memory_manager.cleanup_if_needed()
            
        except Exception as e:
            await self.error_handler.handle_error(e, "monitoring_cycle")
    
    async def _check_negotiation_timeouts(self):
        """Prüft auf Verhandlungs-Timeouts"""
        try:
            current_time = datetime.now()
            timeout_threshold = timedelta(hours=self.negotiation_timeout_hours)
            
            for listing_id in list(self.active_negotiations.keys()):
                session = self.active_negotiations[listing_id]
                
                # Timeout prüfen
                if current_time - session['last_activity'] > timeout_threshold:
                    await self._end_negotiation(
                        listing_id, 
                        NegotiationStatus.FAILED, 
                        f"Timeout nach {self.negotiation_timeout_hours}h"
                    )
                    
                    # Telegram-Benachrichtigung
                    await self.telegram_bot.notify_negotiation_timeout(
                        session['listing_data'],
                        session['last_activity']
                    )
            
        except Exception as e:
            self.logger.error(f"Timeout Check Fehler: {e}")
    
    def get_statistics(self) -> Dict:
        """Gibt Controller-Statistiken zurück"""
        return {
            **self.stats,
            'active_negotiations': len(self.active_negotiations),
            'queue_size': len(self.message_queue),
            'is_running': self.is_running
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health-Status zurück"""
        active_count = len(self.active_negotiations)
        
        if active_count > self.max_concurrent_negotiations:
            status = 'warning'
            message = f'Zu viele aktive Verhandlungen: {active_count}'
        elif not self.messenger.get_health_status()['status'] == 'healthy':
            status = 'warning'  
            message = 'Messenger nicht bereit'
        else:
            status = 'healthy'
            message = f'{active_count} aktive Verhandlungen'
        
        return {
            'status': status,
            'message': message,
            'active_negotiations': active_count,
            'success_rate': self.stats['success_rate']
        }
    
    async def cleanup(self):
        """Cleanup Controller-Ressourcen"""
        try:
            # Alle aktiven Sessions speichern
            for session in self.active_negotiations.values():
                await self._save_negotiation_session(session)
            
            # Komponenten cleanup
            await self.messenger.cleanup()
            await self.telegram_bot.cleanup()
            
            # Memory cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("Negotiation Controller Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Controller Cleanup Fehler: {e}")


# Test-Funktion
async def test_negotiation_controller():
    """Test-Funktion für Negotiation Controller"""
    controller = AutomatedNegotiationController()
    
    try:
        # Initialisierung
        await controller.initialize("test_master_password")
        
        # Test-Listing
        test_listing = {
            'id': 'test_123',
            'url': 'https://kleinanzeigen.de/test-listing',
            'title': 'Apple AirPods Pro 2. Generation',
            'price': 180,
            'seller_name': 'TestSeller',
            'description': 'Neuwertige AirPods Pro zu verkaufen',
            'images': []
        }
        
        # Negotiation starten
        success = await controller.start_automated_negotiation(test_listing)
        print(f"Negotiation gestartet: {success}")
        
        # Statistiken
        stats = controller.get_statistics()
        print(f"Statistiken: {stats}")
        
        # Health Status
        health = controller.get_health_status()
        print(f"Health: {health}")
        
    finally:
        await controller.cleanup()


if __name__ == "__main__":
    import random
    import json
    asyncio.run(test_negotiation_controller())