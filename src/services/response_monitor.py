"""
Response-Monitoring Service für kontinuierliche Verkäufer-Antworten Überwachung
Überwacht mehrere eBay Kleinanzeigen Accounts und verarbeitet Antworten intelligent
"""

import asyncio
import logging
import time
import re
from typing import Dict, List, Optional, Tuple, Set
from datetime import datetime, timedelta
from dataclasses import dataclass
from enum import Enum

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..utils.account_manager import AccountManager
from ..automation.ebay_kleinanzeigen_messenger import EbayKleinanzeigenMessenger
from ..intelligence.gpt_communicator import GPTCommunicator
from ..notifications.telegram_bot import TelegramBot


class MessageType(Enum):
    INITIAL_INTEREST = "initial_interest"
    PRICE_QUESTION = "price_question"
    MEETING_PROPOSAL = "meeting_proposal"
    DEAL_ACCEPTANCE = "deal_acceptance"
    DEAL_REJECTION = "deal_rejection"
    AUTHENTICITY_QUESTION = "authenticity_question"
    COUNTER_OFFER = "counter_offer"
    GENERAL_INQUIRY = "general_inquiry"
    SPAM = "spam"
    UNKNOWN = "unknown"


class ResponsePriority(Enum):
    CRITICAL = "critical"      # Deal-relevant, sofortige Antwort
    HIGH = "high"              # Preis-Verhandlung, schnelle Antwort
    MEDIUM = "medium"          # Allgemeine Fragen, normale Antwort
    LOW = "low"                # Informationsanfragen, verzögerte Antwort
    IGNORE = "ignore"          # Spam, keine Antwort


@dataclass
class ParsedMessage:
    """Struktur für geparste Nachricht"""
    message_id: str
    sender: str
    subject: str
    content: str
    timestamp: datetime
    conversation_url: str
    message_type: MessageType
    priority: ResponsePriority
    extracted_data: Dict
    requires_response: bool
    suggested_delay: int  # Sekunden bis Antwort


class ResponseMonitorService:
    """
    Kontinuierlicher Response-Monitoring Service
    Features:
    - Multi-Account Monitoring für skalierte Verhandlungen
    - Intelligente Message-Klassifizierung mit GPT-4o
    - Conversation-State Management
    - Prioritäts-basierte Response-Scheduling
    - Deal-Completion Detection
    - Anti-Detection durch menschliche Response-Timings
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        self.account_manager = AccountManager()
        
        # AI Components
        self.gpt_communicator = GPTCommunicator()
        self.telegram_bot = TelegramBot()
        
        self.logger = logging.getLogger(__name__)
        
        # Configuration
        self.check_interval = self.config.get('response_monitor.check_interval', 180)  # 3min
        self.max_accounts = self.config.get('response_monitor.max_accounts', 3)
        self.message_batch_size = self.config.get('response_monitor.batch_size', 20)
        self.human_response_delay_min = self.config.get('response_monitor.min_delay', 300)  # 5min
        self.human_response_delay_max = self.config.get('response_monitor.max_delay', 7200)  # 2h
        
        # State Management
        self.active_messengers = {}  # account_id -> messenger instance
        self.conversation_states = {}  # conversation_id -> state
        self.processed_messages = set()  # Bereits verarbeitete Message-IDs
        self.response_queue = []  # Priority-Queue für Antworten
        self.last_check_times = {}  # account_id -> timestamp
        
        # Statistics
        self.stats = {
            'messages_processed': 0,
            'responses_generated': 0,
            'deals_detected': 0,
            'spam_filtered': 0,
            'processing_errors': 0,
            'average_response_time': 0.0
        }
        
        # Pattern für Message-Klassifizierung
        self.message_patterns = self._init_message_patterns()
        
        self.is_running = False
        self.monitor_task = None
        
        self.logger.info("Response Monitor Service initialisiert")
    
    def _init_message_patterns(self) -> Dict:
        """Initialisiert Regex-Pattern für Message-Klassifizierung"""
        return {
            MessageType.PRICE_QUESTION: [
                r'was kostet|preis|wie viel|kosten|€|\$',
                r'letzte preis|verhandeln|angebot',
                r'budget|günstig|billiger'
            ],
            MessageType.MEETING_PROPOSAL: [
                r'treffen|abholen|besichtigen|anschauen',
                r'wann|wo|zeit|termin',
                r'kommen|fahren|ort|adresse'
            ],
            MessageType.DEAL_ACCEPTANCE: [
                r'nehme ich|kaufe|deal|einverstanden',
                r'ja.*nehmen|okay.*preis|passt',
                r'zusage|zugestimmt|akzeptiert'
            ],
            MessageType.DEAL_REJECTION: [
                r'zu teuer|zu hoch|nicht interessiert',
                r'nein.*danke|absage|kein interesse',
                r'andere|woanders|günstiger gefunden'
            ],
            MessageType.AUTHENTICITY_QUESTION: [
                r'original|echt|fake|gefälscht',
                r'rechnung|garantie|verpackung',
                r'seriennummer|model.*nummer'
            ],
            MessageType.COUNTER_OFFER: [
                r'biete|zahle.*würde|ginge.*auch',
                r'letzter preis|weniger|reduzieren',
                r'verhandlungsbasis|vhb'
            ],
            MessageType.SPAM: [
                r'gewinnspiel|rabatt|angebot.*begrenzt',
                r'klicken.*hier|link.*folgen',
                r'promotion|werbeaktion'
            ]
        }
    
    async def initialize(self, master_password: str = None):
        """Initialisiert Service mit Account-Management"""
        try:
            # Account Manager initialisieren
            if master_password:
                await self.account_manager.initialize_with_password(master_password)
            
            # GPT Communicator initialisieren
            await self.gpt_communicator.initialize()
            
            # Telegram Bot initialisieren
            await self.telegram_bot.initialize()
            
            # Aktive Messenger für verfügbare Accounts erstellen
            await self._initialize_messengers()
            
            # Conversation States aus DB laden
            await self._load_conversation_states()
            
            self.logger.info("Response Monitor Service vollständig initialisiert")
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, "response_monitor_initialization")
            return False
    
    async def _initialize_messengers(self):
        """Initialisiert Messenger für verfügbare eBay Kleinanzeigen Accounts"""
        try:
            # Alle eBay Kleinanzeigen Accounts holen
            accounts = await self.account_manager.get_all_accounts('ebay_kleinanzeigen')
            
            # Aktive Accounts filtern
            active_accounts = [acc for acc in accounts if acc['status'] == 'active'][:self.max_accounts]
            
            for account in active_accounts:
                try:
                    # Messenger für Account erstellen
                    messenger = EbayKleinanzeigenMessenger()
                    
                    # Login versuchen
                    login_success = await messenger.login(account['id'])
                    
                    if login_success:
                        self.active_messengers[account['id']] = messenger
                        self.last_check_times[account['id']] = 0
                        self.logger.info(f"Messenger für Account {account['username']} bereit")
                    else:
                        self.logger.warning(f"Login fehlgeschlagen für Account {account['username']}")
                        
                except Exception as e:
                    self.logger.error(f"Messenger Setup Fehler für Account {account.get('username', 'unknown')}: {e}")
            
            self.logger.info(f"Aktive Messenger: {len(self.active_messengers)}")
            
        except Exception as e:
            self.logger.error(f"Initialize Messengers Fehler: {e}")
    
    async def start_monitoring(self):
        """Startet kontinuierliches Response-Monitoring"""
        try:
            if self.is_running:
                self.logger.warning("Response Monitor bereits aktiv")
                return
            
            self.is_running = True
            self.monitor_task = asyncio.create_task(self._monitoring_loop())
            
            self.logger.info("Response Monitor Service gestartet")
            
        except Exception as e:
            await self.error_handler.handle_error(e, "start_monitoring")
    
    async def stop_monitoring(self):
        """Stoppt Response-Monitoring"""
        try:
            self.is_running = False
            
            if self.monitor_task:
                self.monitor_task.cancel()
                try:
                    await self.monitor_task
                except asyncio.CancelledError:
                    pass
            
            self.logger.info("Response Monitor Service gestoppt")
            
        except Exception as e:
            self.logger.error(f"Stop Monitoring Fehler: {e}")
    
    async def _monitoring_loop(self):
        """Haupt-Monitoring Loop"""
        try:
            while self.is_running:
                start_time = time.time()
                
                # Alle Accounts auf neue Nachrichten prüfen
                await self._check_all_accounts()
                
                # Response-Queue verarbeiten
                await self._process_response_queue()
                
                # Conversation-Timeouts prüfen
                await self._check_conversation_timeouts()
                
                # Memory Cleanup
                self.memory_manager.cleanup_if_needed()
                
                # Warten bis nächster Check
                elapsed = time.time() - start_time
                sleep_time = max(0, self.check_interval - elapsed)
                
                if sleep_time > 0:
                    await asyncio.sleep(sleep_time)
                
        except asyncio.CancelledError:
            self.logger.info("Monitoring Loop beendet")
        except Exception as e:
            await self.error_handler.handle_error(e, "monitoring_loop")
            # Restart nach Fehler
            if self.is_running:
                await asyncio.sleep(30)
                asyncio.create_task(self._monitoring_loop())
    
    async def _check_all_accounts(self):
        """Prüft alle aktiven Accounts auf neue Nachrichten"""
        try:
            current_time = time.time()
            
            for account_id, messenger in self.active_messengers.items():
                # Rate-Limiting zwischen Account-Checks
                last_check = self.last_check_times.get(account_id, 0)
                if current_time - last_check < self.check_interval:
                    continue
                
                try:
                    # Neue Nachrichten abrufen
                    new_messages = await messenger.check_for_responses()
                    
                    if new_messages:
                        self.logger.info(f"Neue Nachrichten gefunden: {len(new_messages)} (Account: {account_id})")
                        
                        # Nachrichten verarbeiten
                        for message in new_messages:
                            await self._process_new_message(message, account_id)
                    
                    self.last_check_times[account_id] = current_time
                    
                    # Kurze Pause zwischen Accounts
                    await asyncio.sleep(random.uniform(10, 30))
                    
                except Exception as e:
                    self.logger.error(f"Account Check Fehler ({account_id}): {e}")
                    self.stats['processing_errors'] += 1
                    continue
                    
        except Exception as e:
            self.logger.error(f"Check All Accounts Fehler: {e}")
    
    async def _process_new_message(self, message: Dict, account_id: str):
        """Verarbeitet neue Nachricht"""
        try:
            message_id = message.get('id', f"msg_{int(time.time())}")
            
            # Duplikat-Check
            if message_id in self.processed_messages:
                return
            
            # Message parsen und klassifizieren
            parsed_message = await self._parse_and_classify_message(message, account_id)
            
            if not parsed_message:
                return
            
            # Als verarbeitet markieren
            self.processed_messages.add(message_id)
            
            # Message in DB speichern
            await self._save_processed_message(parsed_message, account_id)
            
            # Response-Behandlung basierend auf Priorität
            await self._handle_message_response(parsed_message, account_id)
            
            self.stats['messages_processed'] += 1
            
        except Exception as e:
            self.logger.error(f"Process New Message Fehler: {e}")
            self.stats['processing_errors'] += 1
    
    async def _parse_and_classify_message(self, message: Dict, account_id: str) -> Optional[ParsedMessage]:
        """Parst und klassifiziert Nachricht mit Pattern-Matching und GPT-4o"""
        try:
            message_content = message.get('preview', '')
            message_subject = message.get('subject', '')
            combined_text = f"{message_subject} {message_content}".lower()
            
            # Basis-Klassifizierung mit Regex-Patterns
            message_type = self._classify_with_patterns(combined_text)
            
            # GPT-4o für erweiterte Analyse
            gpt_analysis = await self.gpt_communicator.analyze_seller_response(
                message, [], {}  # Simplified für initial classification
            )
            
            # Priorität bestimmen
            priority = self._determine_message_priority(message_type, gpt_analysis)
            
            # Response-Delay berechnen
            suggested_delay = self._calculate_response_delay(priority, message_type)
            
            # Extracted Data from GPT
            extracted_data = {
                'intent': gpt_analysis.get('intent', 'unknown'),
                'sentiment': gpt_analysis.get('sentiment', 'neutral'),
                'price_mentioned': gpt_analysis.get('price_mentioned'),
                'meeting_suggested': gpt_analysis.get('meeting_suggested', False),
                'deal_signals': gpt_analysis.get('deal_signals', []),
                'red_flags': gpt_analysis.get('red_flags', []),
                'authenticity_concerns': gpt_analysis.get('authenticity_concerns', False)
            }
            
            parsed_message = ParsedMessage(
                message_id=message.get('id', f"msg_{int(time.time())}"),
                sender=message.get('sender', 'unknown'),
                subject=message_subject,
                content=message_content,
                timestamp=datetime.now(),
                conversation_url=message.get('conversation_url', ''),
                message_type=message_type,
                priority=priority,
                extracted_data=extracted_data,
                requires_response=priority != ResponsePriority.IGNORE,
                suggested_delay=suggested_delay
            )
            
            return parsed_message
            
        except Exception as e:
            self.logger.error(f"Message Parse/Classify Fehler: {e}")
            return None
    
    def _classify_with_patterns(self, text: str) -> MessageType:
        """Klassifiziert Nachricht mit Regex-Patterns"""
        try:
            for message_type, patterns in self.message_patterns.items():
                for pattern in patterns:
                    if re.search(pattern, text, re.IGNORECASE):
                        return message_type
            
            return MessageType.GENERAL_INQUIRY
            
        except Exception as e:
            self.logger.error(f"Pattern Classification Fehler: {e}")
            return MessageType.UNKNOWN
    
    def _determine_message_priority(self, message_type: MessageType, gpt_analysis: Dict) -> ResponsePriority:
        """Bestimmt Nachrichtentpriorität"""
        try:
            # Deal-kritische Nachrichten
            if message_type == MessageType.DEAL_ACCEPTANCE:
                return ResponsePriority.CRITICAL
            
            if message_type == MessageType.DEAL_REJECTION:
                return ResponsePriority.HIGH
            
            # Verhandlungs-relevante Nachrichten
            if message_type in [MessageType.PRICE_QUESTION, MessageType.COUNTER_OFFER]:
                return ResponsePriority.HIGH
            
            if message_type == MessageType.MEETING_PROPOSAL:
                return ResponsePriority.HIGH
            
            # Spam und unerwünschte Nachrichten
            if message_type == MessageType.SPAM:
                return ResponsePriority.IGNORE
            
            # GPT-Analysis berücksichtigen
            sentiment = gpt_analysis.get('sentiment', 'neutral')
            if sentiment == 'positive' and gpt_analysis.get('deal_signals'):
                return ResponsePriority.HIGH
            
            if gpt_analysis.get('red_flags'):
                return ResponsePriority.LOW
            
            return ResponsePriority.MEDIUM
            
        except Exception as e:
            self.logger.error(f"Priority Determination Fehler: {e}")
            return ResponsePriority.MEDIUM
    
    def _calculate_response_delay(self, priority: ResponsePriority, message_type: MessageType) -> int:
        """Berechnet menschlichen Response-Delay"""
        try:
            import random
            
            if priority == ResponsePriority.CRITICAL:
                # Deal-Acceptance: 5-15 Minuten
                return random.randint(300, 900)
            
            elif priority == ResponsePriority.HIGH:
                # Preis-Verhandlungen: 15-60 Minuten
                return random.randint(900, 3600)
            
            elif priority == ResponsePriority.MEDIUM:
                # Allgemeine Fragen: 1-4 Stunden
                return random.randint(3600, 14400)
            
            elif priority == ResponsePriority.LOW:
                # Niedrige Priorität: 4-12 Stunden
                return random.randint(14400, 43200)
            
            else:  # IGNORE
                return 0
                
        except Exception as e:
            self.logger.error(f"Response Delay Calculation Fehler: {e}")
            return 3600  # Fallback: 1 Stunde
    
    async def _handle_message_response(self, parsed_message: ParsedMessage, account_id: str):
        """Behandelt Response-Logik für geparste Nachricht"""
        try:
            if not parsed_message.requires_response:
                return
            
            # Response-Item für Queue erstellen
            response_item = {
                'message': parsed_message,
                'account_id': account_id,
                'scheduled_time': time.time() + parsed_message.suggested_delay,
                'attempts': 0,
                'max_attempts': 3
            }
            
            # In Response-Queue einreihen
            self.response_queue.append(response_item)
            
            # Queue nach Priorität und Zeit sortieren
            self.response_queue.sort(key=lambda x: (
                x['message'].priority.value,
                x['scheduled_time']
            ))
            
            # Kritische Nachrichten sofort an Telegram weiterleiten
            if parsed_message.priority == ResponsePriority.CRITICAL:
                await self.telegram_bot.notify_critical_message(
                    parsed_message.sender,
                    parsed_message.content,
                    parsed_message.extracted_data
                )
            
            self.logger.debug(f"Response geplant: {parsed_message.message_type.value} in {parsed_message.suggested_delay}s")
            
        except Exception as e:
            self.logger.error(f"Handle Message Response Fehler: {e}")
    
    async def _process_response_queue(self):
        """Verarbeitet Response-Queue für fällige Antworten"""
        try:
            current_time = time.time()
            
            # Fällige Responses finden
            due_responses = [item for item in self.response_queue if item['scheduled_time'] <= current_time]
            
            for response_item in due_responses:
                try:
                    # Response verarbeiten
                    success = await self._send_automated_response(response_item)
                    
                    if success:
                        # Aus Queue entfernen
                        self.response_queue.remove(response_item)
                        self.stats['responses_generated'] += 1
                    else:
                        # Retry-Logic
                        response_item['attempts'] += 1
                        if response_item['attempts'] >= response_item['max_attempts']:
                            self.response_queue.remove(response_item)
                            self.logger.warning(f"Response nach {response_item['max_attempts']} Versuchen aufgegeben")
                        else:
                            # Retry mit exponential backoff
                            delay = 300 * (2 ** response_item['attempts'])  # 5min, 10min, 20min
                            response_item['scheduled_time'] = current_time + delay
                
                except Exception as e:
                    self.logger.error(f"Process Response Item Fehler: {e}")
                    response_item['attempts'] += 1
                    
                    if response_item['attempts'] >= response_item['max_attempts']:
                        self.response_queue.remove(response_item)
                
        except Exception as e:
            self.logger.error(f"Process Response Queue Fehler: {e}")
    
    async def _send_automated_response(self, response_item: Dict) -> bool:
        """Sendet automatische Antwort"""
        try:
            parsed_message = response_item['message']
            account_id = response_item['account_id']
            
            # Messenger für Account holen
            messenger = self.active_messengers.get(account_id)
            if not messenger:
                return False
            
            # Conversation-Context aufbauen
            conversation_id = self._extract_conversation_id(parsed_message.conversation_url)
            conversation_state = self.conversation_states.get(conversation_id, {})
            
            # Response mit GPT-4o generieren
            response_text = await self._generate_response_text(parsed_message, conversation_state)
            
            if not response_text:
                return False
            
            # Response senden
            success = await messenger.send_message_to_listing(
                parsed_message.conversation_url,
                response_text
            )
            
            if success:
                # Conversation State aktualisieren
                await self._update_conversation_state(conversation_id, parsed_message, response_text)
                
                # Deal-Completion prüfen
                await self._check_deal_completion(parsed_message, response_text, conversation_id)
                
                self.logger.info(f"Automated Response gesendet: {parsed_message.message_type.value}")
                return True
            
            return False
            
        except Exception as e:
            self.logger.error(f"Send Automated Response Fehler: {e}")
            return False
    
    async def _generate_response_text(self, parsed_message: ParsedMessage, conversation_state: Dict) -> Optional[str]:
        """Generiert Response-Text mit GPT-4o"""
        try:
            # Response-Template basierend auf Message-Type
            response_config = self.config.get_prompt('response_templates', parsed_message.message_type.value)
            
            if not response_config:
                response_config = self.config.get_prompt('response_templates', 'general_inquiry')
            
            # Context für GPT aufbauen
            context = {
                'message_type': parsed_message.message_type.value,
                'sender_message': parsed_message.content,
                'extracted_data': parsed_message.extracted_data,
                'conversation_history': conversation_state.get('history', []),
                'seller_profile': conversation_state.get('seller_profile', {}),
                'product_info': conversation_state.get('product_info', {})
            }
            
            # Response mit GPT generieren
            response = await self.gpt_communicator.generate_contextual_response(
                context,
                response_config.get('template', ''),
                response_config.get('style', 'professional')
            )
            
            return response.get('text', '')
            
        except Exception as e:
            self.logger.error(f"Generate Response Text Fehler: {e}")
            return None
    
    def _extract_conversation_id(self, conversation_url: str) -> str:
        """Extrahiert Conversation-ID aus URL"""
        try:
            # URL-Pattern für eBay Kleinanzeigen
            match = re.search(r'/nachrichten/(\d+)', conversation_url)
            if match:
                return match.group(1)
            
            # Fallback: Hash der URL
            import hashlib
            return hashlib.md5(conversation_url.encode()).hexdigest()[:10]
            
        except Exception as e:
            self.logger.error(f"Extract Conversation ID Fehler: {e}")
            return f"conv_{int(time.time())}"
    
    async def _update_conversation_state(self, conversation_id: str, message: ParsedMessage, response: str):
        """Aktualisiert Conversation-State"""
        try:
            if conversation_id not in self.conversation_states:
                self.conversation_states[conversation_id] = {
                    'history': [],
                    'last_activity': datetime.now(),
                    'message_count': 0,
                    'deal_stage': 'initial'
                }
            
            state = self.conversation_states[conversation_id]
            
            # Nachricht zur History hinzufügen
            state['history'].append({
                'timestamp': message.timestamp.isoformat(),
                'sender': 'seller',
                'content': message.content,
                'type': message.message_type.value
            })
            
            state['history'].append({
                'timestamp': datetime.now().isoformat(),
                'sender': 'bot',
                'content': response,
                'type': 'automated_response'
            })
            
            state['last_activity'] = datetime.now()
            state['message_count'] += 2
            
            # Deal-Stage aktualisieren
            if message.message_type == MessageType.DEAL_ACCEPTANCE:
                state['deal_stage'] = 'accepted'
            elif message.message_type == MessageType.PRICE_QUESTION:
                state['deal_stage'] = 'negotiating'
            elif message.message_type == MessageType.MEETING_PROPOSAL:
                state['deal_stage'] = 'meeting_planned'
            
            # State in DB speichern
            await self._save_conversation_state(conversation_id, state)
            
        except Exception as e:
            self.logger.error(f"Update Conversation State Fehler: {e}")
    
    async def _check_deal_completion(self, message: ParsedMessage, response: str, conversation_id: str):
        """Prüft auf Deal-Completion Signale"""
        try:
            deal_indicators = [
                message.message_type == MessageType.DEAL_ACCEPTANCE,
                message.extracted_data.get('meeting_suggested', False),
                'treffen' in response.lower(),
                'kaufen' in message.content.lower(),
                'nehme ich' in message.content.lower()
            ]
            
            # Deal-Completion bei mindestens 2 Indikatoren
            if sum(deal_indicators) >= 2:
                await self._handle_deal_completion(conversation_id, message)
                self.stats['deals_detected'] += 1
            
        except Exception as e:
            self.logger.error(f"Check Deal Completion Fehler: {e}")
    
    async def _handle_deal_completion(self, conversation_id: str, message: ParsedMessage):
        """Behandelt erkannten Deal-Abschluss"""
        try:
            conversation_state = self.conversation_states.get(conversation_id, {})
            
            # Deal-Details extrahieren
            deal_details = {
                'conversation_id': conversation_id,
                'seller': message.sender,
                'final_message': message.content,
                'conversation_history': conversation_state.get('history', []),
                'detected_at': datetime.now().isoformat(),
                'extracted_data': message.extracted_data
            }
            
            # Telegram-Alert für Deal-Completion
            await self.telegram_bot.notify_deal_completion_detected(
                deal_details,
                conversation_state.get('product_info', {})
            )
            
            # Deal in DB als completed markieren
            await self._mark_deal_completed(conversation_id, deal_details)
            
            self.logger.info(f"Deal-Completion erkannt: {conversation_id}")
            
        except Exception as e:
            self.logger.error(f"Handle Deal Completion Fehler: {e}")
    
    async def _save_processed_message(self, message: ParsedMessage, account_id: str):
        """Speichert verarbeitete Nachricht in DB"""
        try:
            await self.db.execute("""
                INSERT INTO processed_messages 
                (message_id, account_id, sender, subject, content, message_type, 
                 priority, extracted_data, timestamp, conversation_url)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                message.message_id, account_id, message.sender, message.subject,
                message.content, message.message_type.value, message.priority.value,
                json.dumps(message.extracted_data), message.timestamp.isoformat(),
                message.conversation_url
            ))
        except Exception as e:
            self.logger.error(f"Save Processed Message Fehler: {e}")
    
    async def _save_conversation_state(self, conversation_id: str, state: Dict):
        """Speichert Conversation-State in DB"""
        try:
            await self.db.execute("""
                INSERT OR REPLACE INTO conversation_states 
                (conversation_id, state_data, last_activity, message_count, deal_stage)
                VALUES (?, ?, ?, ?, ?)
            """, (
                conversation_id, 
                json.dumps(state, default=str),
                state['last_activity'].isoformat() if isinstance(state['last_activity'], datetime) else state['last_activity'],
                state['message_count'],
                state['deal_stage']
            ))
        except Exception as e:
            self.logger.error(f"Save Conversation State Fehler: {e}")
    
    async def _load_conversation_states(self):
        """Lädt Conversation-States aus DB"""
        try:
            results = await self.db.execute("""
                SELECT conversation_id, state_data, last_activity 
                FROM conversation_states 
                WHERE datetime(last_activity) > datetime('now', '-7 days')
            """)
            
            for row in results:
                conversation_id = row['conversation_id']
                state_data = json.loads(row['state_data'])
                
                # Datetime-Objects rekonstruieren
                if 'last_activity' in state_data:
                    state_data['last_activity'] = datetime.fromisoformat(state_data['last_activity'])
                
                self.conversation_states[conversation_id] = state_data
            
            self.logger.info(f"Conversation States geladen: {len(self.conversation_states)}")
            
        except Exception as e:
            self.logger.error(f"Load Conversation States Fehler: {e}")
    
    async def _check_conversation_timeouts(self):
        """Prüft auf Conversation-Timeouts"""
        try:
            current_time = datetime.now()
            timeout_threshold = timedelta(hours=48)
            
            expired_conversations = []
            
            for conv_id, state in self.conversation_states.items():
                last_activity = state.get('last_activity')
                if isinstance(last_activity, str):
                    last_activity = datetime.fromisoformat(last_activity)
                
                if current_time - last_activity > timeout_threshold:
                    expired_conversations.append(conv_id)
            
            # Expired Conversations cleanup
            for conv_id in expired_conversations:
                del self.conversation_states[conv_id]
                self.logger.debug(f"Conversation timeout: {conv_id}")
            
        except Exception as e:
            self.logger.error(f"Check Conversation Timeouts Fehler: {e}")
    
    async def _mark_deal_completed(self, conversation_id: str, deal_details: Dict):
        """Markiert Deal als completed in DB"""
        try:
            await self.db.execute("""
                INSERT INTO completed_deals 
                (conversation_id, seller, deal_details, completed_at)
                VALUES (?, ?, ?, ?)
            """, (
                conversation_id,
                deal_details.get('seller', 'unknown'),
                json.dumps(deal_details),
                datetime.now().isoformat()
            ))
        except Exception as e:
            self.logger.error(f"Mark Deal Completed Fehler: {e}")
    
    def get_statistics(self) -> Dict:
        """Gibt Service-Statistiken zurück"""
        return {
            **self.stats,
            'active_messengers': len(self.active_messengers),
            'conversation_states': len(self.conversation_states),
            'response_queue_size': len(self.response_queue),
            'processed_messages_cache': len(self.processed_messages),
            'is_running': self.is_running
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health-Status zurück"""
        if not self.active_messengers:
            status = 'critical'
            message = 'Keine aktiven Messenger'
        elif not self.is_running:
            status = 'warning'
            message = 'Service nicht aktiv'
        elif self.stats['processing_errors'] > 10:
            status = 'warning'
            message = f"Viele Verarbeitungsfehler: {self.stats['processing_errors']}"
        else:
            status = 'healthy'
            message = f"{len(self.active_messengers)} aktive Messenger"
        
        return {
            'status': status,
            'message': message,
            'active_messengers': len(self.active_messengers),
            'processing_errors': self.stats['processing_errors']
        }
    
    async def run_monitoring_cycle(self):
        """Führt einen Monitoring-Zyklus für Response-Service aus (wird alle 10min aufgerufen)"""
        try:
            if not self.active_messengers:
                return
            
            current_time = time.time()
            
            # Quick check für alle Accounts - weniger intensive Version von _check_all_accounts
            for account_id, messenger in self.active_messengers.items():
                last_check = self.last_check_times.get(account_id, 0)
                
                # Nur prüfen wenn letzter Check > 3min her
                if current_time - last_check >= 180:  # 3 Minuten
                    try:
                        # Neue Nachrichten abrufen (quick check)
                        new_messages = await messenger.check_for_responses()
                        
                        if new_messages:
                            self.logger.info(f"Monitoring Cycle: {len(new_messages)} neue Nachrichten (Account: {account_id})")
                            
                            # Nachrichten zur Verarbeitung hinzufügen
                            for message in new_messages:
                                await self._process_new_message(message, account_id)
                        
                        self.last_check_times[account_id] = current_time
                        
                    except Exception as e:
                        self.logger.error(f"Monitoring Cycle Account Check Fehler ({account_id}): {e}")
            
            # Response-Queue verarbeiten
            await self._process_response_queue()
            
            # Timeout-Check für Conversations
            await self._check_conversation_timeouts()
            
            # Memory Cleanup
            self.memory_manager.cleanup_if_needed()
            
            # Statistics aktualisieren
            self.stats['average_response_time'] = sum([
                item['message'].suggested_delay for item in self.response_queue
            ]) / max(len(self.response_queue), 1)
            
            self.logger.debug(f"Response Monitor Cycle abgeschlossen: {self.get_statistics()}")
            
        except Exception as e:
            self.logger.error(f"Response Monitor Cycle Fehler: {e}")

    async def cleanup(self):
        """Cleanup Service-Ressourcen"""
        try:
            # Monitoring stoppen
            await self.stop_monitoring()
            
            # Alle Conversation States speichern
            for conv_id, state in self.conversation_states.items():
                await self._save_conversation_state(conv_id, state)
            
            # Messenger cleanup
            for messenger in self.active_messengers.values():
                await messenger.cleanup()
            
            # Memory cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("Response Monitor Service Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Response Monitor Cleanup Fehler: {e}")


# Test-Funktion
async def test_response_monitor():
    """Test-Funktion für Response Monitor"""
    monitor = ResponseMonitorService()
    
    try:
        # Initialisierung
        await monitor.initialize("test_master_password")
        
        # Monitoring starten
        await monitor.start_monitoring()
        
        # Kurz laufen lassen
        await asyncio.sleep(10)
        
        # Statistiken
        stats = monitor.get_statistics()
        print(f"Statistiken: {stats}")
        
        # Health Status
        health = monitor.get_health_status()
        print(f"Health: {health}")
        
    finally:
        await monitor.cleanup()


if __name__ == "__main__":
    import json
    import random
    asyncio.run(test_response_monitor())