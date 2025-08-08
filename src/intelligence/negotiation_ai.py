"""
Verhandlungs-KI für Reselling-Bot
Intelligente Verhandlungsstrategien mit 3-Phasen System und Verkäufer-Profiling
"""

import asyncio
import logging
import time
from typing import Dict, List, Optional, Tuple, Any
from datetime import datetime, timedelta
from enum import Enum

from .gpt_communicator import GPTCommunicator
from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler


class CommunicationPhase(Enum):
    INTEREST = 1
    VERIFICATION = 2
    NEGOTIATION = 3
    FOLLOW_UP = 4


class NegotiationStatus(Enum):
    PENDING = "pending"
    ACTIVE = "active"
    SUCCESS = "success"
    FAILED = "failed"
    PAUSED = "paused"


class NegotiationStrategy(Enum):
    CONSERVATIVE = "conservative"
    MODERATE = "moderate"
    AGGRESSIVE = "aggressive"
    ADAPTIVE = "adaptive"


class NegotiationAI:
    """
    Intelligente Verhandlungs-KI für systematische Verkäufer-Kommunikation
    Features:
    - 3-Phasen Kommunikationssystem
    - Adaptive Verhandlungsstrategien
    - Verkäufer-Psychologie Profiling
    - Automatische Preis-Optimierung
    - Success-Rate Tracking
    - Multi-Listing Management
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        self.gpt_communicator = GPTCommunicator()
        
        self.logger = logging.getLogger(__name__)
        
        # Configuration
        self.negotiation_config = self.config.get('communication', {})
        self.max_negotiation_rounds = self.negotiation_config.get('negotiation', {}).get('max_rounds', 3)
        self.timeout_hours = self.negotiation_config.get('negotiation', {}).get('timeout_hours', 24)
        self.follow_up_intervals = self.negotiation_config.get('follow_up', {}).get('intervals', [24, 72, 168])
        
        # Active Negotiations
        self.active_negotiations = {}
        self.negotiation_history = []
        
        # Statistics
        self.total_negotiations = 0
        self.successful_negotiations = 0
        self.total_messages_sent = 0
        self.avg_negotiation_time = 0
        
        # Strategy Configuration
        self.strategy_config = self.config.get('products', {}).get('global_settings', {}).get('negotiation_strategy', {})
        self.initial_offer_percentage = self.strategy_config.get('initial_offer_percentage', 70)
        self.increment_percentage = self.strategy_config.get('increment_percentage', 5)
        
        self.logger.info("Negotiation AI initialisiert")
    
    async def initialize(self):
        """Initialisiert NegotiationAI Komponenten"""
        try:
            # GPT Communicator ist bereits im __init__ erstellt
            self.logger.info("NegotiationAI Komponenten initialisiert")
            return True
        except Exception as e:
            self.logger.error(f"NegotiationAI Initialisierung fehlgeschlagen: {e}")
            return False
    
    async def select_strategy(self, seller_analysis: Dict, listing_data: Dict, authenticity_check: Dict) -> Dict:
        """
        Öffentliche Methode für Strategieauswahl
        
        Args:
            seller_analysis: Verkäufer-Analyse
            listing_data: Anzeigendaten
            authenticity_check: Authentizitätsprüfung
            
        Returns:
            Strategie-Dictionary
        """
        try:
            # Produktkonfiguration aus listing_data extrahieren
            product_config = self.config.get_product(listing_data.get('product_type', ''))
            if not product_config:
                raise ValueError(f"Produktkonfiguration nicht gefunden für {listing_data.get('product_type')}")
            
            # Private Methode aufrufen
            strategy = await self._select_negotiation_strategy(listing_data, seller_analysis, product_config)
            
            # In Dictionary umwandeln für Controller
            return {
                'type': strategy.value,
                'initial_offer_percentage': self.initial_offer_percentage,
                'increment_percentage': self.increment_percentage,
                'max_rounds': self.max_negotiation_rounds
            }
            
        except Exception as e:
            self.logger.error(f"Strategieauswahl fehlgeschlagen: {e}")
            return {
                'type': 'conservative',
                'initial_offer_percentage': 70,
                'increment_percentage': 5,
                'max_rounds': 3
            }
    
    async def generate_message(self, phase: Any, listing_data: Dict, seller_profile: Dict, 
                             negotiation_strategy: Dict, conversation_history: List[Dict],
                             response_analysis: Dict = None) -> str:
        """
        Generiert Nachricht für aktuelle Phase
        
        Args:
            phase: Aktuelle Kommunikationsphase
            listing_data: Anzeigendaten
            seller_profile: Verkäuferprofil
            negotiation_strategy: Verhandlungsstrategie
            conversation_history: Bisheriger Chatverlauf
            response_analysis: Analyse der letzten Antwort (optional)
            
        Returns:
            Generierte Nachricht
        """
        try:
            # Phase in CommunicationPhase umwandeln falls nötig
            if isinstance(phase, str):
                phase_map = {
                    'interest': CommunicationPhase.INTEREST,
                    'verification': CommunicationPhase.VERIFICATION,
                    'negotiation': CommunicationPhase.NEGOTIATION,
                    'follow_up': CommunicationPhase.FOLLOW_UP
                }
                phase = phase_map.get(phase.lower(), CommunicationPhase.INTEREST)
            
            # Je nach Phase die richtige Nachricht generieren
            if phase == CommunicationPhase.INTEREST:
                return await self.gpt_communicator.generate_phase1_message(listing_data, seller_profile)
            
            elif phase == CommunicationPhase.VERIFICATION:
                # Letzte Verkäufer-Antwort aus History holen
                last_response = ""
                for msg in reversed(conversation_history):
                    if msg.get('sender') == 'seller':
                        last_response = msg.get('message', '')
                        break
                
                return await self.gpt_communicator.generate_phase2_message(
                    listing_data, seller_profile, last_response
                )
            
            elif phase == CommunicationPhase.NEGOTIATION:
                # Angebotspreis berechnen
                asking_price = listing_data.get('price', 0)
                offer_percentage = negotiation_strategy.get('initial_offer_percentage', 70) / 100
                offer_price = int(asking_price * offer_percentage)
                
                # Bisherige Nachrichten sammeln
                previous_messages = [msg.get('message', '') for msg in conversation_history[-3:]]
                
                return await self.gpt_communicator.generate_phase3_message(
                    listing_data, seller_profile, offer_price, previous_messages
                )
            
            else:
                self.logger.warning(f"Unbekannte Phase: {phase}")
                return ""
                
        except Exception as e:
            self.logger.error(f"Nachrichtengenerierung fehlgeschlagen: {e}")
            return ""
    
    async def _calculate_target_price(self, listing_data: Dict, product_config: Dict) -> Tuple[float, float]:
        """
        Berechnet Zielpreis und maximalen Angebotspreis
        
        Args:
            listing_data: Anzeigendaten
            product_config: Produktkonfiguration
            
        Returns:
            Tuple (target_price, max_offer_price)
        """
        asking_price = listing_data.get('price', 0)
        
        # Grundlage: Produktkonfiguration
        price_limits = product_config.get('price_limits', {})
        max_buy_price = price_limits.get('max_buy_price', asking_price * 0.8)
        target_profit = product_config.get('target_profit', 50)
        
        # Clevertronic-Referenz falls verfügbar
        if price_limits.get('clevertronic_reference', False):
            # Lade aktuelle Clevertronic-Preise
            # Wir sind bereits in einer async Funktion, kein asyncio.run nötig
            clevertronic_data = await self.db.get_latest_prices(product_config['id'])
            if clevertronic_data:
                clevertronic_price = clevertronic_data.get('average_price', 0)
                if clevertronic_price > 0:
                    # 80% vom Clevertronic-Preis als Maximum
                    max_buy_price = min(max_buy_price, clevertronic_price * 0.8)
        
        # Zielpreis: Max Buy Price minus Sicherheitspuffer
        target_price = max_buy_price * 0.9
        
        # Nie über Asking Price gehen
        target_price = min(target_price, asking_price)
        max_buy_price = min(max_buy_price, asking_price)
        
        self.logger.debug(f"Preisberechnung: Target={target_price}€, Max={max_buy_price}€, Asking={asking_price}€")
        
        return target_price, max_buy_price
    
    async def _select_negotiation_strategy(self, listing_data: Dict, seller_analysis: Dict, product_config: Dict) -> NegotiationStrategy:
        """
        Wählt optimale Verhandlungsstrategie basierend auf Verkäufer-Profil
        
        Args:
            listing_data: Anzeigendaten
            seller_analysis: Verkäufer-Analyse
            product_config: Produktkonfiguration
            
        Returns:
            Gewählte Verhandlungsstrategie
        """
        # Faktoren für Strategieauswahl
        negotiation_readiness = seller_analysis.get('negotiation_readiness', 5)
        sales_pressure = seller_analysis.get('sales_pressure', 'medium')
        asking_price = listing_data.get('price', 0)
        target_price, max_buy_price = await self._calculate_target_price(listing_data, product_config)
        
        # Prüfe ob aggressive Verhandlung nötig (Preis über max_buy_price)
        if listing_data.get('needs_aggressive_negotiation', False) or asking_price > max_buy_price:
            self.logger.info(f"Aggressive Strategie erzwungen - Preis {asking_price}€ über Maximum {max_buy_price}€")
            return NegotiationStrategy.AGGRESSIVE
        
        price_gap_percentage = ((asking_price - target_price) / asking_price) * 100
        
        # Normale Strategielogik
        if negotiation_readiness >= 7 and sales_pressure == 'low' and price_gap_percentage > 25:
            strategy = NegotiationStrategy.AGGRESSIVE
        elif negotiation_readiness <= 3 or sales_pressure == 'high':
            strategy = NegotiationStrategy.CONSERVATIVE
        elif price_gap_percentage <= 10:
            strategy = NegotiationStrategy.CONSERVATIVE
        else:
            strategy = NegotiationStrategy.MODERATE
        
        self.logger.info(f"Verhandlungsstrategie gewählt: {strategy.value} (Readiness: {negotiation_readiness}, Pressure: {sales_pressure}, Gap: {price_gap_percentage:.1f}%)")
        
        return strategy
    
    def _calculate_offer_sequence(self, asking_price: float, target_price: float, strategy: NegotiationStrategy) -> List[float]:
        """
        Berechnet Angebotssequenz basierend auf Strategie
        
        Args:
            asking_price: Ursprünglicher Preis
            target_price: Zielpreis
            strategy: Verhandlungsstrategie
            
        Returns:
            Liste der Angebotspreise
        """
        offers = []
        
        if strategy == NegotiationStrategy.AGGRESSIVE:
            # Start sehr niedrig bei hohen Preisen
            initial_percentage = 0.55 if asking_price > target_price * 1.1 else 0.6
            increments = [0.05, 0.05, 0.05, 0.05]  # Mehr kleine Schritte
        elif strategy == NegotiationStrategy.CONSERVATIVE:
            # Start hoch, kleine Sprünge
            initial_percentage = 0.85
            increments = [0.05, 0.05, 0.03]
        else:  # MODERATE
            # Ausgewogener Ansatz
            initial_percentage = 0.7
            increments = [0.08, 0.1, 0.07]
        
        # Erstes Angebot
        first_offer = asking_price * initial_percentage
        offers.append(max(first_offer, target_price * 0.8))  # Nie unter 80% des Zielpreises
        
        # Folgende Angebote
        current_offer = offers[0]
        for increment in increments:
            next_offer = current_offer + (asking_price * increment)
            next_offer = min(next_offer, target_price)  # Nie über Zielpreis
            
            if next_offer > current_offer:
                offers.append(next_offer)
                current_offer = next_offer
            
            if current_offer >= target_price:
                break
        
        # Runden auf ganze Euro
        offers = [round(offer) for offer in offers]
        
        self.logger.debug(f"Angebotssequenz ({strategy.value}): {offers}")
        
        return offers
    
    async def start_negotiation(self, listing_data: Dict) -> str:
        """
        Startet neue Verhandlung für eine Anzeige
        
        Args:
            listing_data: Anzeigendaten
            
        Returns:
            Negotiation ID
        """
        try:
            # Produktkonfiguration laden
            product_config = self.config.get_product(listing_data.get('product_type', ''))
            if not product_config:
                raise ValueError(f"Produktkonfiguration nicht gefunden für {listing_data.get('product_type')}")
            
            # Prüfe ob bereits aktive Verhandlung existiert
            listing_id = listing_data['id']
            if listing_id in self.active_negotiations:
                self.logger.warning(f"Verhandlung für {listing_id} bereits aktiv")
                return self.active_negotiations[listing_id]['negotiation_id']
            
            # Verkäufer-Analyse durchführen
            self.logger.info(f"Starte Verkäufer-Analyse für {listing_id}")
            seller_analysis = await self.gpt_communicator.analyze_seller_profile(listing_data)
            
            # Authentizitäts-Check
            authenticity_analysis = await self.gpt_communicator.analyze_product_authenticity(listing_data)
            
            # Risikobewertung
            overall_risk = authenticity_analysis.get('overall_risk', 'medium')
            if overall_risk == 'high':
                self.logger.warning(f"Hoher Betrugsrisiko für {listing_id} - Verhandlung abgebrochen")
                await self.db.update_listing_status(listing_id, 'rejected_high_risk')
                return None
            
            # Preisberechnung
            target_price, max_buy_price = await self._calculate_target_price(listing_data, product_config)
            
            # Strategieauswahl
            strategy = await self._select_negotiation_strategy(listing_data, seller_analysis, product_config)
            
            # Angebotssequenz berechnen
            asking_price = listing_data.get('price', 0)
            offer_sequence = self._calculate_offer_sequence(asking_price, target_price, strategy)
            
            # Negotiation ID generieren
            negotiation_id = f"neg_{listing_id}_{int(time.time())}"
            
            # Verhandlungsdaten erstellen
            negotiation_data = {
                'negotiation_id': negotiation_id,
                'listing_id': listing_id,
                'listing_data': listing_data,
                'product_config': product_config,
                'seller_analysis': seller_analysis,
                'authenticity_analysis': authenticity_analysis,
                'strategy': strategy,
                'target_price': target_price,
                'max_buy_price': max_buy_price,
                'offer_sequence': offer_sequence,
                'current_phase': CommunicationPhase.INTEREST,
                'current_round': 0,
                'status': NegotiationStatus.ACTIVE,
                'messages_history': [],
                'started_at': datetime.now().isoformat(),
                'last_action_at': datetime.now().isoformat(),
                'next_action_at': None
            }
            
            # In aktive Verhandlungen aufnehmen
            self.active_negotiations[listing_id] = negotiation_data
            
            # Statistiken aktualisieren
            self.total_negotiations += 1
            
            # Phase 1 starten
            await self._execute_phase1(negotiation_id)
            
            self.logger.info(f"Verhandlung {negotiation_id} gestartet (Strategie: {strategy.value})")
            
            return negotiation_id
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"start_negotiation_{listing_data.get('id', 'unknown')}")
            return None
    
    async def _execute_phase1(self, negotiation_id: str) -> bool:
        """
        Führt Phase 1 (Interest) aus
        
        Args:
            negotiation_id: ID der Verhandlung
            
        Returns:
            True wenn erfolgreich
        """
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return False
            
            listing_data = negotiation['listing_data']
            seller_analysis = negotiation['seller_analysis']
            
            # Phase 1 Nachricht generieren
            self.logger.info(f"Generiere Phase 1 Nachricht für {negotiation_id}")
            message = await self.gpt_communicator.generate_phase1_message(listing_data, seller_analysis)
            
            if not message:
                self.logger.error(f"Phase 1 Nachrichtengenerierung fehlgeschlagen für {negotiation_id}")
                return False
            
            # Nachricht speichern
            await self._save_communication(negotiation_id, CommunicationPhase.INTEREST, message, None)
            
            # Status aktualisieren
            negotiation['current_phase'] = CommunicationPhase.INTEREST
            negotiation['last_action_at'] = datetime.now().isoformat()
            negotiation['next_action_at'] = (datetime.now() + timedelta(hours=self.timeout_hours)).isoformat()
            
            # In Datenbank aktualisieren
            await self.db.update_listing_status(listing_data['id'], 'contacted')
            
            self.total_messages_sent += 1
            
            self.logger.info(f"Phase 1 Nachricht für {negotiation_id} bereit zum Versenden")
            
            # TODO: Hier würde die Nachricht über Telegram/Email versendet
            # Für jetzt nur in DB speichern
            
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"execute_phase1_{negotiation_id}")
            return False
    
    async def process_seller_response(self, negotiation_id: str, seller_response: str, response_time_hours: float = None) -> bool:
        """
        Verarbeitet Verkäufer-Antwort und bestimmt nächsten Schritt
        
        Args:
            negotiation_id: ID der Verhandlung
            seller_response: Antwort des Verkäufers
            response_time_hours: Antwortzeit in Stunden
            
        Returns:
            True wenn erfolgreich verarbeitet
        """
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return False
            
            current_phase = negotiation['current_phase']
            
            # Antwort analysieren
            response_analysis = await self._analyze_seller_response(seller_response, current_phase)
            
            # Kommunikation speichern
            await self._save_communication(negotiation_id, current_phase, None, seller_response, response_analysis)
            
            # Verkäufer-Profil aktualisieren
            await self._update_seller_profile(negotiation, seller_response, response_time_hours)
            
            # Nächste Phase bestimmen
            next_action = response_analysis.get('next_action', 'continue')
            
            if next_action == 'accept':
                await self._handle_acceptance(negotiation_id)
            elif next_action == 'reject':
                await self._handle_rejection(negotiation_id)
            elif next_action == 'negotiate':
                await self._proceed_to_negotiation(negotiation_id)
            elif next_action == 'verify':
                await self._proceed_to_verification(negotiation_id)
            else:
                # Standard: Zur nächsten Phase
                await self._proceed_to_next_phase(negotiation_id)
            
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"process_seller_response_{negotiation_id}")
            return False
    
    async def _analyze_seller_response(self, response: str, current_phase: CommunicationPhase) -> Dict:
        """
        Analysiert Verkäufer-Antwort mit GPT-4o
        
        Args:
            response: Verkäufer-Antwort
            current_phase: Aktuelle Kommunikationsphase
            
        Returns:
            Analyse-Dictionary
        """
        try:
            # Einfache Regel-basierte Analyse für jetzt
            response_lower = response.lower()
            
            analysis = {
                'sentiment': 'neutral',
                'interest_level': 5,
                'negotiation_signals': [],
                'red_flags': [],
                'next_action': 'continue'
            }
            
            # Positive Signale
            positive_words = ['ja', 'gerne', 'interesse', 'verkaufen', 'möglich', 'klar']
            if any(word in response_lower for word in positive_words):
                analysis['sentiment'] = 'positive'
                analysis['interest_level'] = 7
            
            # Negative Signale
            negative_words = ['nein', 'nicht', 'verkauft', 'reserviert', 'weg']
            if any(word in response_lower for word in negative_words):
                analysis['sentiment'] = 'negative'
                analysis['interest_level'] = 2
                analysis['next_action'] = 'reject'
            
            # Verhandlungsbereitschaft
            negotiation_words = ['preis', 'angebot', 'verhandeln', 'tauschen']
            if any(word in response_lower for word in negotiation_words):
                analysis['negotiation_signals'].append('price_discussion')
                if current_phase == CommunicationPhase.INTEREST:
                    analysis['next_action'] = 'negotiate'
            
            # Red Flags
            red_flag_words = ['vorauskasse', 'freunde', 'familie', 'dringend', 'sofort']
            for word in red_flag_words:
                if word in response_lower:
                    analysis['red_flags'].append(word)
            
            # Phasen-spezifische Logik
            if current_phase == CommunicationPhase.INTEREST:
                if analysis['sentiment'] == 'positive' and not analysis['red_flags']:
                    analysis['next_action'] = 'verify'
            
            return analysis
            
        except Exception as e:
            self.logger.error(f"Fehler bei Antwort-Analyse: {e}")
            return {
                'sentiment': 'neutral',
                'interest_level': 5,
                'negotiation_signals': [],
                'red_flags': [],
                'next_action': 'continue'
            }
    
    async def _proceed_to_verification(self, negotiation_id: str) -> bool:
        """Geht zu Phase 2 (Verification) über"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return False
            
            # Letzte Verkäufer-Antwort holen
            messages_history = negotiation.get('messages_history', [])
            last_seller_response = ""
            
            for msg in reversed(messages_history):
                if msg.get('message_received'):
                    last_seller_response = msg['message_received']
                    break
            
            # Phase 2 Nachricht generieren
            listing_data = negotiation['listing_data']
            seller_analysis = negotiation['seller_analysis']
            
            message = await self.gpt_communicator.generate_phase2_message(
                listing_data, seller_analysis, last_seller_response
            )
            
            if message:
                await self._save_communication(negotiation_id, CommunicationPhase.VERIFICATION, message, None)
                negotiation['current_phase'] = CommunicationPhase.VERIFICATION
                negotiation['last_action_at'] = datetime.now().isoformat()
                
                self.total_messages_sent += 1
                self.logger.info(f"Phase 2 (Verification) für {negotiation_id} gestartet")
                return True
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"proceed_to_verification_{negotiation_id}")
            return False
    
    async def _proceed_to_negotiation(self, negotiation_id: str) -> bool:
        """Geht zu Phase 3 (Negotiation) über"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return False
            
            # Erstes Angebot aus Sequenz
            offer_sequence = negotiation.get('offer_sequence', [])
            if not offer_sequence:
                return False
            
            current_round = negotiation.get('current_round', 0)
            if current_round >= len(offer_sequence):
                # Maximale Runden erreicht
                await self._handle_negotiation_timeout(negotiation_id)
                return False
            
            offer_price = offer_sequence[current_round]
            
            # Previous messages für Kontext
            messages_history = negotiation.get('messages_history', [])
            previous_messages = [msg.get('message_sent', '') for msg in messages_history[-3:]]
            
            # Phase 3 Nachricht generieren
            listing_data = negotiation['listing_data']
            seller_analysis = negotiation['seller_analysis']
            
            message = await self.gpt_communicator.generate_phase3_message(
                listing_data, seller_analysis, offer_price, previous_messages
            )
            
            if message:
                await self._save_communication(negotiation_id, CommunicationPhase.NEGOTIATION, message, None, {
                    'offer_price': offer_price,
                    'round': current_round + 1
                })
                
                negotiation['current_phase'] = CommunicationPhase.NEGOTIATION
                negotiation['current_round'] = current_round + 1
                negotiation['last_action_at'] = datetime.now().isoformat()
                
                self.total_messages_sent += 1
                self.logger.info(f"Phase 3 (Negotiation) für {negotiation_id} - Angebot: {offer_price}€")
                return True
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"proceed_to_negotiation_{negotiation_id}")
            return False
    
    async def _proceed_to_next_phase(self, negotiation_id: str) -> bool:
        """Geht zur nächsten logischen Phase"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return False
            
            current_phase = negotiation['current_phase']
            
            if current_phase == CommunicationPhase.INTEREST:
                return await self._proceed_to_verification(negotiation_id)
            elif current_phase == CommunicationPhase.VERIFICATION:
                return await self._proceed_to_negotiation(negotiation_id)
            elif current_phase == CommunicationPhase.NEGOTIATION:
                # Nächste Verhandlungsrunde oder Follow-up
                current_round = negotiation.get('current_round', 0)
                max_rounds = len(negotiation.get('offer_sequence', []))
                
                if current_round < max_rounds:
                    return await self._proceed_to_negotiation(negotiation_id)
                else:
                    return await self._start_follow_up(negotiation_id)
            
            return False
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"proceed_to_next_phase_{negotiation_id}")
            return False
    
    async def _save_communication(self, negotiation_id: str, phase: CommunicationPhase, 
                                 message_sent: str = None, message_received: str = None,
                                 analysis_data: Dict = None) -> bool:
        """Speichert Kommunikation in Datenbank"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return False
            
            comm_data = {
                'listing_id': negotiation['listing_id'],
                'phase': phase.value,
                'message_sent': message_sent,
                'message_received': message_received,
                'timestamp': datetime.now().isoformat(),
                'success': True,
                'negotiation_data': analysis_data or {}
            }
            
            # In Datenbank speichern
            await self.db.save_communication(comm_data)
            
            # In Verhandlungs-History speichern
            if 'messages_history' not in negotiation:
                negotiation['messages_history'] = []
            
            negotiation['messages_history'].append(comm_data)
            
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"save_communication_{negotiation_id}")
            return False
    
    async def _handle_acceptance(self, negotiation_id: str):
        """Behandelt Verkäufer-Akzeptanz"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return
            
            negotiation['status'] = NegotiationStatus.SUCCESS
            negotiation['completed_at'] = datetime.now().isoformat()
            
            # Listing als gekauft markieren
            await self.db.update_listing_status(negotiation['listing_id'], 'purchased')
            
            self.successful_negotiations += 1
            
            # Aus aktiven Verhandlungen entfernen
            if negotiation['listing_id'] in self.active_negotiations:
                del self.active_negotiations[negotiation['listing_id']]
            
            self.logger.info(f"Verhandlung {negotiation_id} erfolgreich abgeschlossen!")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"handle_acceptance_{negotiation_id}")
    
    async def _handle_rejection(self, negotiation_id: str):
        """Behandelt Verkäufer-Ablehnung"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return
            
            negotiation['status'] = NegotiationStatus.FAILED
            negotiation['completed_at'] = datetime.now().isoformat()
            
            # Listing als abgelehnt markieren
            await self.db.update_listing_status(negotiation['listing_id'], 'rejected')
            
            # Aus aktiven Verhandlungen entfernen
            if negotiation['listing_id'] in self.active_negotiations:
                del self.active_negotiations[negotiation['listing_id']]
            
            self.logger.info(f"Verhandlung {negotiation_id} abgelehnt")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"handle_rejection_{negotiation_id}")
    
    def _get_negotiation_by_id(self, negotiation_id: str) -> Optional[Dict]:
        """Holt Verhandlung anhand ID"""
        for neg in self.active_negotiations.values():
            if neg.get('negotiation_id') == negotiation_id:
                return neg
        return None
    
    async def get_active_negotiations(self) -> List[Dict]:
        """Gibt alle aktiven Verhandlungen zurück"""
        return list(self.active_negotiations.values())
    
    def get_statistics(self) -> Dict:
        """Gibt Verhandlungs-Statistiken zurück"""
        success_rate = (self.successful_negotiations / max(self.total_negotiations, 1)) * 100
        
        return {
            'total_negotiations': self.total_negotiations,
            'successful_negotiations': self.successful_negotiations,
            'success_rate': round(success_rate, 1),
            'active_negotiations': len(self.active_negotiations),
            'total_messages_sent': self.total_messages_sent,
            'avg_negotiation_time_hours': self.avg_negotiation_time
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health Status zurück"""
        active_count = len(self.active_negotiations)
        
        if active_count <= 10:
            status = 'healthy'
        elif active_count <= 25:
            status = 'warning'
        else:
            status = 'critical'
        
        return {
            'status': status,
            'active_negotiations': active_count,
            'total_negotiations': self.total_negotiations,
            'success_rate': round((self.successful_negotiations / max(self.total_negotiations, 1)) * 100, 1)
        }
    
    async def cleanup(self):
        """Cleanup Ressourcen"""
        try:
            # Timeout-Verhandlungen abschließen
            current_time = datetime.now()
            
            for listing_id, negotiation in list(self.active_negotiations.items()):
                next_action_str = negotiation.get('next_action_at')
                if next_action_str:
                    next_action_time = datetime.fromisoformat(next_action_str)
                    if current_time > next_action_time:
                        await self._handle_negotiation_timeout(negotiation['negotiation_id'])
            
            # GPT Communicator cleanup
            await self.gpt_communicator.cleanup()
            
            self.logger.info("Negotiation AI Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Cleanup Fehler: {e}")
    
    async def _handle_negotiation_timeout(self, negotiation_id: str):
        """Behandelt Verhandlungs-Timeout"""
        try:
            negotiation = self._get_negotiation_by_id(negotiation_id)
            if not negotiation:
                return
            
            negotiation['status'] = NegotiationStatus.FAILED
            negotiation['completed_at'] = datetime.now().isoformat()
            
            await self.db.update_listing_status(negotiation['listing_id'], 'timeout')
            
            if negotiation['listing_id'] in self.active_negotiations:
                del self.active_negotiations[negotiation['listing_id']]
            
            self.logger.info(f"Verhandlung {negotiation_id} wegen Timeout beendet")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"handle_timeout_{negotiation_id}")


# Test-Funktion
async def test_negotiation_ai():
    """Test-Funktion für Negotiation AI"""
    negotiation_ai = NegotiationAI()
    
    # Test-Listing
    test_listing = {
        'id': 'test_neg_123',
        'title': 'Apple AirPods Pro 2. Generation',
        'description': 'Verkaufe meine AirPods Pro in sehr gutem Zustand. Originalverpackung vorhanden.',
        'price': 200,
        'seller_name': 'TestVerkäufer',
        'platform': 'ebay_kleinanzeigen',
        'product_type': 'airpods_pro_2',
        'images': []
    }
    
    try:
        # Verhandlung starten
        negotiation_id = await negotiation_ai.start_negotiation(test_listing)
        print(f"Verhandlung gestartet: {negotiation_id}")
        
        # Verkäufer-Antwort simulieren
        seller_response = "Ja, ist noch da. Habe Interesse?"
        await negotiation_ai.process_seller_response(negotiation_id, seller_response)
        print("Verkäufer-Antwort verarbeitet")
        
        # Statistiken
        stats = negotiation_ai.get_statistics()
        print(f"Statistiken: {stats}")
        
    except Exception as e:
        print(f"Test fehlgeschlagen: {e}")
    
    finally:
        await negotiation_ai.cleanup()


if __name__ == "__main__":
    asyncio.run(test_negotiation_ai())