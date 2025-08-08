"""
Deal Completion Service für finales Purchase-Approval Workflow
Verwaltet Deal-Abschlüsse und Purchase-Approval via Telegram
"""

import asyncio
import logging
import time
import json
from typing import Dict, List, Optional, Tuple
from datetime import datetime, timedelta
from enum import Enum
from dataclasses import dataclass

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler
from ..notifications.telegram_bot import TelegramBot
from ..intelligence.gpt_communicator import GPTCommunicator


class DealStatus(Enum):
    DETECTED = "detected"              # Deal erkannt, warte auf User-Approval
    APPROVED = "approved"              # User hat Deal genehmigt
    REJECTED = "rejected"              # User hat Deal abgelehnt
    PURCHASED = "purchased"            # Deal wurde abgeschlossen
    EXPIRED = "expired"                # Deal ist abgelaufen
    CANCELLED = "cancelled"            # Deal wurde storniert
    FAILED = "failed"                  # Deal ist fehlgeschlagen


class DealPriority(Enum):
    CRITICAL = "critical"              # Außergewöhnlicher Deal (>50€ Gewinn)
    HIGH = "high"                      # Hoher Profit (30-50€)
    MEDIUM = "medium"                  # Standard Profit (15-30€)
    LOW = "low"                        # Niedriger Profit (5-15€)


@dataclass
class DealCompletion:
    """Struktur für Deal-Completion"""
    deal_id: str
    conversation_id: str
    listing_id: str
    product_info: Dict
    seller_info: Dict
    deal_terms: Dict
    conversation_history: List[Dict]
    profit_calculation: Dict
    priority: DealPriority
    status: DealStatus
    detected_at: datetime
    expires_at: datetime
    telegram_message_id: Optional[int] = None
    user_decision: Optional[str] = None
    user_decision_at: Optional[datetime] = None


class DealCompletionService:
    """
    Deal Completion Service für finales Purchase-Approval
    Features:
    - Deal-Completion Detection und Validierung
    - Profit-Kalkulation und ROI-Analyse
    - Rich Telegram-Notifications mit Inline-Buttons
    - One-Click Purchase-Approval Workflow
    - Deal-Tracking und Completion-Statistics
    - Automatische Deal-Expiration bei Inaktivität
    - Success-Rate und Profit-Analytics
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        
        # Components
        self.telegram_bot = TelegramBot()
        self.gpt_communicator = GPTCommunicator()
        
        self.logger = logging.getLogger(__name__)
        
        # Configuration
        self.deal_expiry_hours = self.config.get('deal_completion.expiry_hours', 6)
        self.min_profit_threshold = self.config.get('deal_completion.min_profit', 5)
        self.max_concurrent_deals = self.config.get('deal_completion.max_concurrent', 10)
        self.auto_approve_threshold = self.config.get('deal_completion.auto_approve_profit', None)  # Disabled by default
        
        # State Management
        self.active_deals = {}  # deal_id -> DealCompletion
        self.pending_approvals = {}  # telegram_message_id -> deal_id
        self.user_preferences = {}
        
        # Statistics
        self.stats = {
            'deals_detected': 0,
            'deals_approved': 0,
            'deals_rejected': 0,
            'deals_purchased': 0,
            'deals_expired': 0,
            'total_profit_projected': 0.0,
            'total_profit_realized': 0.0,
            'average_profit': 0.0,
            'approval_rate': 0.0,
            'completion_rate': 0.0
        }
        
        self.logger.info("Deal Completion Service initialisiert")
    
    async def initialize(self):
        """Initialisiert Service"""
        try:
            # Telegram Bot initialisieren
            await self.telegram_bot.initialize()
            
            # GPT Communicator initialisieren  
            await self.gpt_communicator.initialize()
            
            # User-Preferences laden
            await self._load_user_preferences()
            
            # Aktive Deals aus DB laden
            await self._load_active_deals()
            
            # Telegram Callback Handler registrieren
            await self._register_telegram_handlers()
            
            self.logger.info("Deal Completion Service vollständig initialisiert")
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, "deal_completion_initialization")
            return False
    
    async def process_deal_completion(self, deal_data: Dict) -> bool:
        """
        Verarbeitet Deal-Completion vom Response Monitor
        
        Args:
            deal_data: Deal-Daten vom Response Monitor
            
        Returns:
            True wenn Deal erfolgreich verarbeitet
        """
        try:
            # Deal-ID generieren
            deal_id = f"deal_{deal_data.get('conversation_id', '')}_{int(time.time())}"
            
            # Prüfen ob bereits existiert
            if deal_id in self.active_deals:
                self.logger.debug(f"Deal bereits aktiv: {deal_id}")
                return False
            
            # Concurrent-Limit prüfen
            if len(self.active_deals) >= self.max_concurrent_deals:
                self.logger.warning("Maximum concurrent deals erreicht")
                return False
            
            self.logger.info(f"Verarbeite Deal-Completion: {deal_id}")
            
            # Deal-Completion Objekt erstellen
            deal_completion = await self._create_deal_completion(deal_id, deal_data)
            if not deal_completion:
                return False
            
            # Profit-Validierung
            if not self._validate_profit_threshold(deal_completion):
                self.logger.info(f"Deal unter Profit-Threshold: {deal_completion.profit_calculation.get('net_profit', 0)}€")
                return False
            
            # Deal in aktive Liste aufnehmen
            self.active_deals[deal_id] = deal_completion
            
            # In Datenbank speichern
            await self._save_deal_completion(deal_completion)
            
            # User-Notification senden
            await self._send_deal_approval_request(deal_completion)
            
            # Auto-Approval prüfen
            if self.auto_approve_threshold and deal_completion.profit_calculation.get('net_profit', 0) >= self.auto_approve_threshold:
                await self._auto_approve_deal(deal_completion)
            
            self.stats['deals_detected'] += 1
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"process_deal_completion_{deal_data.get('conversation_id', 'unknown')}")
            return False
    
    async def _create_deal_completion(self, deal_id: str, deal_data: Dict) -> Optional[DealCompletion]:
        """Erstellt Deal-Completion Objekt mit vollständiger Analyse"""
        try:
            # Basis-Informationen extrahieren
            conversation_id = deal_data.get('conversation_id', '')
            seller_info = {
                'name': deal_data.get('seller', 'unknown'),
                'platform': 'ebay_kleinanzeigen'
            }
            
            # Listing-Informationen aus Conversation-History extrahieren
            conversation_history = deal_data.get('conversation_history', [])
            product_info = await self._extract_product_info(conversation_history, deal_data)
            
            # Deal-Terms aus Conversation extrahieren
            deal_terms = await self._extract_deal_terms(conversation_history, deal_data)
            
            # Profit-Kalkulation
            profit_calculation = await self._calculate_profit(product_info, deal_terms)
            
            # Deal-Priorität bestimmen
            priority = self._determine_deal_priority(profit_calculation)
            
            # Ablaufzeit berechnen
            expires_at = datetime.now() + timedelta(hours=self.deal_expiry_hours)
            
            deal_completion = DealCompletion(
                deal_id=deal_id,
                conversation_id=conversation_id,
                listing_id=product_info.get('listing_id', ''),
                product_info=product_info,
                seller_info=seller_info,
                deal_terms=deal_terms,
                conversation_history=conversation_history,
                profit_calculation=profit_calculation,
                priority=priority,
                status=DealStatus.DETECTED,
                detected_at=datetime.now(),
                expires_at=expires_at
            )
            
            return deal_completion
            
        except Exception as e:
            self.logger.error(f"Create Deal Completion Fehler: {e}")
            return None
    
    async def _extract_product_info(self, conversation_history: List[Dict], deal_data: Dict) -> Dict:
        """Extrahiert Produktinformationen aus Conversation"""
        try:
            # Produkt-Info aus ersten Bot-Nachrichten extrahieren
            product_info = {
                'listing_id': '',
                'title': '',
                'brand': '',
                'model': '',
                'condition': '',
                'original_price': 0,
                'images': [],
                'description': ''
            }
            
            # Conversation-History durchsuchen
            for message in conversation_history:
                if message.get('sender') == 'bot' and 'listing_data' in message:
                    listing_data = message.get('listing_data', {})
                    product_info.update({
                        'listing_id': listing_data.get('id', ''),
                        'title': listing_data.get('title', ''),
                        'original_price': listing_data.get('price', 0),
                        'images': listing_data.get('images', []),
                        'description': listing_data.get('description', '')
                    })
                    break
            
            # GPT-4o für Produkt-Klassifizierung
            if product_info['title']:
                classification = await self.gpt_communicator.classify_product(product_info['title'])
                product_info.update({
                    'brand': classification.get('brand', ''),
                    'model': classification.get('model', ''),
                    'category': classification.get('category', ''),
                    'estimated_condition': classification.get('condition', '')
                })
            
            return product_info
            
        except Exception as e:
            self.logger.error(f"Extract Product Info Fehler: {e}")
            return {}
    
    async def _extract_deal_terms(self, conversation_history: List[Dict], deal_data: Dict) -> Dict:
        """Extrahiert Deal-Terms aus Conversation"""
        try:
            deal_terms = {
                'agreed_price': 0,
                'meeting_location': '',
                'meeting_time': '',
                'payment_method': '',
                'contact_info': '',
                'special_conditions': []
            }
            
            # Letzte Seller-Nachrichten analysieren für Deal-Terms
            seller_messages = [msg for msg in conversation_history if msg.get('sender') == 'seller']
            
            if seller_messages:
                last_message = seller_messages[-1].get('content', '')
                
                # GPT-4o für Deal-Terms Extraktion
                terms_analysis = await self.gpt_communicator.extract_deal_terms(
                    last_message, 
                    conversation_history
                )
                
                deal_terms.update({
                    'agreed_price': terms_analysis.get('price', 0),
                    'meeting_location': terms_analysis.get('location', ''),
                    'meeting_time': terms_analysis.get('time', ''),
                    'payment_method': terms_analysis.get('payment', 'cash'),
                    'contact_info': terms_analysis.get('contact', ''),
                    'special_conditions': terms_analysis.get('conditions', [])
                })
            
            # Extracted Data aus deal_data berücksichtigen
            extracted_data = deal_data.get('extracted_data', {})
            if extracted_data.get('final_price'):
                deal_terms['agreed_price'] = extracted_data['final_price']
            if extracted_data.get('meeting_location'):
                deal_terms['meeting_location'] = extracted_data['meeting_location']
            if extracted_data.get('contact_info'):
                deal_terms['contact_info'] = extracted_data['contact_info']
            
            return deal_terms
            
        except Exception as e:
            self.logger.error(f"Extract Deal Terms Fehler: {e}")
            return {}
    
    async def _calculate_profit(self, product_info: Dict, deal_terms: Dict) -> Dict:
        """Berechnet detaillierte Profit-Kalkulation"""
        try:
            purchase_price = deal_terms.get('agreed_price', 0)
            
            if purchase_price <= 0:
                # Fallback: Aus original_price schätzen
                purchase_price = product_info.get('original_price', 0)
            
            # Clevertronic-Preise für Vergleich holen
            clevertronic_data = await self._get_clevertronic_reference_price(product_info)
            
            # Verkaufspreise schätzen
            estimated_sale_prices = await self._estimate_sale_prices(product_info)
            
            # Kosten berechnen
            costs = self._calculate_costs(purchase_price)
            
            # Profit-Kalkulation
            clevertronic_price = clevertronic_data.get('price', 0)
            ebay_price = estimated_sale_prices.get('ebay', 0)
            private_sale_price = estimated_sale_prices.get('private', 0)
            
            # Bester Verkaufskanal
            best_channel = 'clevertronic'
            best_sale_price = clevertronic_price
            
            if ebay_price > best_sale_price:
                best_channel = 'ebay'
                best_sale_price = ebay_price
            
            if private_sale_price > best_sale_price:
                best_channel = 'private'
                best_sale_price = private_sale_price
            
            # Finaler Profit
            gross_profit = best_sale_price - purchase_price
            net_profit = gross_profit - costs['total']
            
            profit_margin = (net_profit / purchase_price * 100) if purchase_price > 0 else 0
            roi = (net_profit / purchase_price * 100) if purchase_price > 0 else 0
            
            return {
                'purchase_price': purchase_price,
                'estimated_sale_prices': estimated_sale_prices,
                'clevertronic_price': clevertronic_price,
                'best_channel': best_channel,
                'best_sale_price': best_sale_price,
                'costs': costs,
                'gross_profit': gross_profit,
                'net_profit': net_profit,
                'profit_margin': profit_margin,
                'roi': roi,
                'risk_assessment': await self._assess_deal_risk(product_info, deal_terms)
            }
            
        except Exception as e:
            self.logger.error(f"Calculate Profit Fehler: {e}")
            return {'net_profit': 0, 'risk_assessment': {'risk_level': 'high'}}
    
    async def _get_clevertronic_reference_price(self, product_info: Dict) -> Dict:
        """Holt Clevertronic-Referenzpreis"""
        try:
            # Vereinfachte Implementierung - in Realität würde hier Clevertronic API gecallt
            title = product_info.get('title', '').lower()
            brand = product_info.get('brand', '').lower()
            model = product_info.get('model', '').lower()
            
            # Fallback-Preise basierend auf Produktkategorie
            price_mapping = {
                'airpods pro': 180,
                'airpods pro 2': 220,
                'nintendo switch': 250,
                'iphone 13': 450,
                'iphone 14': 650,
                'macbook': 800
            }
            
            for keyword, price in price_mapping.items():
                if keyword in title or keyword in f"{brand} {model}":
                    return {'price': price, 'condition': 'good', 'source': 'estimate'}
            
            return {'price': 0, 'condition': 'unknown', 'source': 'not_found'}
            
        except Exception as e:
            self.logger.error(f"Get Clevertronic Reference Price Fehler: {e}")
            return {'price': 0}
    
    async def _estimate_sale_prices(self, product_info: Dict) -> Dict:
        """Schätzt Verkaufspreise für verschiedene Kanäle"""
        try:
            # GPT-4o für Preisschätzung
            price_estimate = await self.gpt_communicator.estimate_market_prices(
                product_info.get('title', ''),
                product_info.get('condition', 'good'),
                product_info.get('brand', ''),
                product_info.get('model', '')
            )
            
            return {
                'ebay': price_estimate.get('ebay', 0),
                'private': price_estimate.get('kleinanzeigen', 0),
                'clevertronic': price_estimate.get('clevertronic', 0),
                'confidence': price_estimate.get('confidence', 0.5)
            }
            
        except Exception as e:
            self.logger.error(f"Estimate Sale Prices Fehler: {e}")
            return {'ebay': 0, 'private': 0, 'clevertronic': 0}
    
    def _calculate_costs(self, purchase_price: float) -> Dict:
        """Berechnet Transaktionskosten"""
        try:
            # Standard-Kosten
            travel_cost = 10  # Anfahrt/Abhol-Kosten
            ebay_fees = purchase_price * 0.12  # eBay Gebühren ~12%
            packaging_cost = 5  # Verpackung/Versand
            time_cost = 20  # Zeitaufwand (Bearbeitung, Verpackung, etc.)
            
            total_cost = travel_cost + packaging_cost + time_cost
            
            return {
                'travel': travel_cost,
                'ebay_fees': ebay_fees,
                'packaging': packaging_cost,
                'time': time_cost,
                'total': total_cost,
                'total_with_ebay': total_cost + ebay_fees
            }
            
        except Exception as e:
            self.logger.error(f"Calculate Costs Fehler: {e}")
            return {'total': 30}  # Fallback
    
    async def _assess_deal_risk(self, product_info: Dict, deal_terms: Dict) -> Dict:
        """Bewertet Deal-Risiko"""
        try:
            risk_factors = []
            risk_score = 0.0
            
            # Preis-Risiko
            if deal_terms.get('agreed_price', 0) > product_info.get('original_price', 0) * 0.8:
                risk_factors.append("Hoher Kaufpreis")
                risk_score += 0.3
            
            # Meeting-Risiko
            if not deal_terms.get('meeting_location'):
                risk_factors.append("Kein Treffpunkt vereinbart")
                risk_score += 0.2
            
            # Authentizitäts-Risiko
            if not product_info.get('description') or len(product_info.get('description', '')) < 50:
                risk_factors.append("Unvollständige Produktbeschreibung")
                risk_score += 0.2
            
            # Verkäufer-Risiko (würde normalerweise Verkäufer-Profile berücksichtigen)
            if not deal_terms.get('contact_info'):
                risk_factors.append("Keine Kontaktdaten")
                risk_score += 0.3
            
            # Risk-Level bestimmen
            if risk_score <= 0.3:
                risk_level = 'low'
            elif risk_score <= 0.6:
                risk_level = 'medium'
            else:
                risk_level = 'high'
            
            return {
                'risk_score': risk_score,
                'risk_level': risk_level,
                'risk_factors': risk_factors,
                'recommendation': 'approve' if risk_score <= 0.5 else 'review'
            }
            
        except Exception as e:
            self.logger.error(f"Assess Deal Risk Fehler: {e}")
            return {'risk_level': 'medium', 'risk_factors': []}
    
    def _determine_deal_priority(self, profit_calculation: Dict) -> DealPriority:
        """Bestimmt Deal-Priorität basierend auf Profit"""
        try:
            net_profit = profit_calculation.get('net_profit', 0)
            
            if net_profit >= 50:
                return DealPriority.CRITICAL
            elif net_profit >= 30:
                return DealPriority.HIGH
            elif net_profit >= 15:
                return DealPriority.MEDIUM
            else:
                return DealPriority.LOW
                
        except Exception as e:
            self.logger.error(f"Determine Deal Priority Fehler: {e}")
            return DealPriority.LOW
    
    def _validate_profit_threshold(self, deal_completion: DealCompletion) -> bool:
        """Validiert ob Deal über Profit-Threshold liegt"""
        try:
            net_profit = deal_completion.profit_calculation.get('net_profit', 0)
            return net_profit >= self.min_profit_threshold
        except:
            return False
    
    async def _send_deal_approval_request(self, deal_completion: DealCompletion):
        """Sendet Deal-Approval Request via Telegram"""
        try:
            # Rich Message für Deal-Approval erstellen
            message_data = self._create_approval_message(deal_completion)
            
            # Telegram-Nachricht senden
            message_id = await self.telegram_bot.send_deal_approval_request(
                deal_completion.product_info,
                deal_completion.seller_info,
                deal_completion.deal_terms,
                deal_completion.profit_calculation,
                deal_completion.priority.value
            )
            
            if message_id:
                deal_completion.telegram_message_id = message_id
                self.pending_approvals[message_id] = deal_completion.deal_id
                
                # DB aktualisieren
                await self._save_deal_completion(deal_completion)
                
                self.logger.info(f"Deal-Approval Request gesendet: {deal_completion.deal_id}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"send_deal_approval_{deal_completion.deal_id}")
    
    def _create_approval_message(self, deal_completion: DealCompletion) -> Dict:
        """Erstellt Rich-Message für Deal-Approval"""
        try:
            product = deal_completion.product_info
            terms = deal_completion.deal_terms
            profit = deal_completion.profit_calculation
            
            # Profit-Emoji basierend auf Priorität
            priority_emojis = {
                DealPriority.CRITICAL: "🔥💰",
                DealPriority.HIGH: "💰",
                DealPriority.MEDIUM: "💵",
                DealPriority.LOW: "💳"
            }
            
            emoji = priority_emojis.get(deal_completion.priority, "💵")
            
            # Message Text
            message_text = f"""
{emoji} **Deal bereit zum Abschluss** {emoji}

📱 **Produkt:** {product.get('title', 'Unknown')}
💶 **Kaufpreis:** {terms.get('agreed_price', 0):.2f}€
💰 **Geschätzter Gewinn:** {profit.get('net_profit', 0):.2f}€
📊 **ROI:** {profit.get('roi', 0):.1f}%

👤 **Verkäufer:** {deal_completion.seller_info.get('name', 'Unknown')}
📍 **Treffpunkt:** {terms.get('meeting_location', 'Nicht vereinbart')}
⏰ **Zeit:** {terms.get('meeting_time', 'Flexibel')}

🎯 **Bester Verkaufskanal:** {profit.get('best_channel', 'unknown')}
💲 **Geschätzter Verkaufspreis:** {profit.get('best_sale_price', 0):.2f}€

⚠️ **Risiko:** {profit.get('risk_assessment', {}).get('risk_level', 'unknown')}
⏳ **Läuft ab:** {deal_completion.expires_at.strftime('%H:%M Uhr')}
"""
            
            return {
                'text': message_text,
                'priority': deal_completion.priority.value,
                'deal_id': deal_completion.deal_id
            }
            
        except Exception as e:
            self.logger.error(f"Create Approval Message Fehler: {e}")
            return {'text': 'Deal-Approval Fehler', 'priority': 'low'}
    
    async def handle_user_decision(self, telegram_message_id: int, decision: str) -> bool:
        """Behandelt User-Entscheidung von Telegram Callback"""
        try:
            # Deal-ID aus Pending-Approvals holen
            deal_id = self.pending_approvals.get(telegram_message_id)
            if not deal_id:
                self.logger.warning(f"Keine pending approval für message_id: {telegram_message_id}")
                return False
            
            deal_completion = self.active_deals.get(deal_id)
            if not deal_completion:
                self.logger.warning(f"Deal nicht gefunden: {deal_id}")
                return False
            
            self.logger.info(f"User-Entscheidung erhalten: {decision} für Deal {deal_id}")
            
            # Decision verarbeiten
            if decision == 'approve':
                await self._approve_deal(deal_completion)
            elif decision == 'reject':
                await self._reject_deal(deal_completion)
            elif decision == 'postpone':
                await self._postpone_deal(deal_completion)
            else:
                self.logger.warning(f"Unbekannte Decision: {decision}")
                return False
            
            # Aus Pending-Approvals entfernen
            del self.pending_approvals[telegram_message_id]
            
            return True
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"handle_user_decision_{telegram_message_id}")
            return False
    
    async def _approve_deal(self, deal_completion: DealCompletion):
        """Behandelt Deal-Approval"""
        try:
            deal_completion.status = DealStatus.APPROVED
            deal_completion.user_decision = 'approved'
            deal_completion.user_decision_at = datetime.now()
            
            # Telegram-Update senden
            await self.telegram_bot.update_deal_status(
                deal_completion.telegram_message_id,
                "✅ Deal genehmigt! Bereit für Abholung.",
                deal_completion.deal_terms
            )
            
            # Purchase-Instructions senden
            await self._send_purchase_instructions(deal_completion)
            
            # Statistics aktualisieren
            self.stats['deals_approved'] += 1
            self.stats['total_profit_projected'] += deal_completion.profit_calculation.get('net_profit', 0)
            
            # DB aktualisieren
            await self._save_deal_completion(deal_completion)
            
            self.logger.info(f"Deal genehmigt: {deal_completion.deal_id}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"approve_deal_{deal_completion.deal_id}")
    
    async def _reject_deal(self, deal_completion: DealCompletion):
        """Behandelt Deal-Rejection"""
        try:
            deal_completion.status = DealStatus.REJECTED
            deal_completion.user_decision = 'rejected'
            deal_completion.user_decision_at = datetime.now()
            
            # Telegram-Update senden
            await self.telegram_bot.update_deal_status(
                deal_completion.telegram_message_id,
                "❌ Deal abgelehnt.",
                {}
            )
            
            # Aus aktiven Deals entfernen
            if deal_completion.deal_id in self.active_deals:
                del self.active_deals[deal_completion.deal_id]
            
            # Statistics aktualisieren
            self.stats['deals_rejected'] += 1
            
            # DB aktualisieren
            await self._save_deal_completion(deal_completion)
            
            self.logger.info(f"Deal abgelehnt: {deal_completion.deal_id}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"reject_deal_{deal_completion.deal_id}")
    
    async def _postpone_deal(self, deal_completion: DealCompletion):
        """Behandelt Deal-Postponement"""
        try:
            # Expiry-Zeit verlängern
            deal_completion.expires_at = datetime.now() + timedelta(hours=self.deal_expiry_hours)
            
            # Telegram-Update senden
            await self.telegram_bot.update_deal_status(
                deal_completion.telegram_message_id,
                f"⏰ Deal verschoben bis {deal_completion.expires_at.strftime('%H:%M Uhr')}",
                {}
            )
            
            # DB aktualisieren
            await self._save_deal_completion(deal_completion)
            
            self.logger.info(f"Deal verschoben: {deal_completion.deal_id}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"postpone_deal_{deal_completion.deal_id}")
    
    async def _auto_approve_deal(self, deal_completion: DealCompletion):
        """Auto-Approval für hochprofitable Deals"""
        try:
            if not self.auto_approve_threshold:
                return
            
            net_profit = deal_completion.profit_calculation.get('net_profit', 0)
            if net_profit >= self.auto_approve_threshold:
                await self._approve_deal(deal_completion)
                
                # Spezielle Auto-Approval Notification
                await self.telegram_bot.notify_auto_approval(
                    deal_completion.product_info,
                    deal_completion.profit_calculation
                )
                
                self.logger.info(f"Deal auto-approved: {deal_completion.deal_id} ({net_profit}€ Gewinn)")
        
        except Exception as e:
            await self.error_handler.handle_error(e, f"auto_approve_deal_{deal_completion.deal_id}")
    
    async def _send_purchase_instructions(self, deal_completion: DealCompletion):
        """Sendet detaillierte Purchase-Instructions"""
        try:
            instructions = f"""
🛒 **Purchase-Instructions**

📍 **Treffpunkt:** {deal_completion.deal_terms.get('meeting_location', 'Nicht angegeben')}
⏰ **Zeit:** {deal_completion.deal_terms.get('meeting_time', 'Flexibel')}
📞 **Kontakt:** {deal_completion.deal_terms.get('contact_info', 'Siehe Chat')}
💰 **Zahlung:** {deal_completion.deal_terms.get('agreed_price', 0):.2f}€ ({deal_completion.deal_terms.get('payment_method', 'bar')})

✅ **Checkliste vor Kauf:**
• Funktionalität testen
• Optischen Zustand prüfen
• Originalverpackung/Zubehör kontrollieren
• Seriennummer notieren

📦 **Nach dem Kauf:**
• Sofort als "Gekauft" markieren
• Fotos für Listing machen
• Online-Verkauf vorbereiten
"""
            
            await self.telegram_bot.send_message(instructions)
            
        except Exception as e:
            self.logger.error(f"Send Purchase Instructions Fehler: {e}")
    
    async def run_maintenance_cycle(self):
        """Führt Wartungsarbeiten aus (Timeouts, Cleanup, etc.)"""
        try:
            current_time = datetime.now()
            expired_deals = []
            
            # Expired Deals finden
            for deal_id, deal_completion in self.active_deals.items():
                if current_time > deal_completion.expires_at:
                    expired_deals.append(deal_id)
            
            # Expired Deals verarbeiten
            for deal_id in expired_deals:
                await self._expire_deal(deal_id)
            
            # Statistics aktualisieren
            self._update_statistics()
            
            # Memory Cleanup
            self.memory_manager.cleanup_if_needed()
            
        except Exception as e:
            await self.error_handler.handle_error(e, "maintenance_cycle")
    
    async def _expire_deal(self, deal_id: str):
        """Behandelt abgelaufene Deals"""
        try:
            deal_completion = self.active_deals.get(deal_id)
            if not deal_completion:
                return
            
            deal_completion.status = DealStatus.EXPIRED
            
            # Telegram-Notification
            if deal_completion.telegram_message_id:
                await self.telegram_bot.update_deal_status(
                    deal_completion.telegram_message_id,
                    "⏰ Deal abgelaufen",
                    {}
                )
            
            # Aus aktiven Deals entfernen
            del self.active_deals[deal_id]
            
            # Aus Pending-Approvals entfernen
            if deal_completion.telegram_message_id in self.pending_approvals:
                del self.pending_approvals[deal_completion.telegram_message_id]
            
            # Statistics aktualisieren
            self.stats['deals_expired'] += 1
            
            # DB aktualisieren
            await self._save_deal_completion(deal_completion)
            
            self.logger.info(f"Deal abgelaufen: {deal_id}")
            
        except Exception as e:
            await self.error_handler.handle_error(e, f"expire_deal_{deal_id}")
    
    def _update_statistics(self):
        """Aktualisiert Service-Statistiken"""
        try:
            total_processed = (
                self.stats['deals_approved'] + 
                self.stats['deals_rejected'] + 
                self.stats['deals_expired']
            )
            
            if total_processed > 0:
                self.stats['approval_rate'] = (self.stats['deals_approved'] / total_processed) * 100
            
            if self.stats['deals_purchased'] > 0:
                self.stats['completion_rate'] = (self.stats['deals_purchased'] / self.stats['deals_approved']) * 100
                self.stats['average_profit'] = self.stats['total_profit_realized'] / self.stats['deals_purchased']
            
        except Exception as e:
            self.logger.error(f"Update Statistics Fehler: {e}")
    
    async def _save_deal_completion(self, deal_completion: DealCompletion):
        """Speichert Deal-Completion in Datenbank"""
        try:
            await self.db.execute("""
                INSERT OR REPLACE INTO deal_completions 
                (deal_id, conversation_id, listing_id, product_info, seller_info, 
                 deal_terms, conversation_history, profit_calculation, priority, 
                 status, detected_at, expires_at, telegram_message_id, 
                 user_decision, user_decision_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                deal_completion.deal_id,
                deal_completion.conversation_id,
                deal_completion.listing_id,
                json.dumps(deal_completion.product_info),
                json.dumps(deal_completion.seller_info),
                json.dumps(deal_completion.deal_terms),
                json.dumps(deal_completion.conversation_history, default=str),
                json.dumps(deal_completion.profit_calculation),
                deal_completion.priority.value,
                deal_completion.status.value,
                deal_completion.detected_at.isoformat(),
                deal_completion.expires_at.isoformat(),
                deal_completion.telegram_message_id,
                deal_completion.user_decision,
                deal_completion.user_decision_at.isoformat() if deal_completion.user_decision_at else None
            ))
        except Exception as e:
            self.logger.error(f"Save Deal Completion Fehler: {e}")
    
    async def _load_active_deals(self):
        """Lädt aktive Deals aus Datenbank"""
        try:
            results = await self.db.execute("""
                SELECT * FROM deal_completions 
                WHERE status IN ('detected', 'approved') 
                AND datetime(expires_at) > datetime('now')
            """)
            
            for row in results:
                deal_completion = self._db_row_to_deal_completion(row)
                if deal_completion:
                    self.active_deals[deal_completion.deal_id] = deal_completion
                    
                    if deal_completion.telegram_message_id:
                        self.pending_approvals[deal_completion.telegram_message_id] = deal_completion.deal_id
            
            self.logger.info(f"Aktive Deals geladen: {len(self.active_deals)}")
            
        except Exception as e:
            self.logger.error(f"Load Active Deals Fehler: {e}")
    
    def _db_row_to_deal_completion(self, row) -> Optional[DealCompletion]:
        """Konvertiert DB-Row zu DealCompletion"""
        try:
            return DealCompletion(
                deal_id=row['deal_id'],
                conversation_id=row['conversation_id'],
                listing_id=row['listing_id'],
                product_info=json.loads(row['product_info']),
                seller_info=json.loads(row['seller_info']),
                deal_terms=json.loads(row['deal_terms']),
                conversation_history=json.loads(row['conversation_history']),
                profit_calculation=json.loads(row['profit_calculation']),
                priority=DealPriority(row['priority']),
                status=DealStatus(row['status']),
                detected_at=datetime.fromisoformat(row['detected_at']),
                expires_at=datetime.fromisoformat(row['expires_at']),
                telegram_message_id=row['telegram_message_id'],
                user_decision=row['user_decision'],
                user_decision_at=datetime.fromisoformat(row['user_decision_at']) if row['user_decision_at'] else None
            )
        except Exception as e:
            self.logger.error(f"DB Row Conversion Fehler: {e}")
            return None
    
    async def _load_user_preferences(self):
        """Lädt User-Preferences aus Datenbank"""
        try:
            # Placeholder für User-Preferences
            self.user_preferences = {
                'auto_approve_threshold': self.auto_approve_threshold,
                'min_profit_threshold': self.min_profit_threshold,
                'preferred_meeting_times': [],
                'blacklisted_sellers': []
            }
        except Exception as e:
            self.logger.error(f"Load User Preferences Fehler: {e}")
    
    async def _register_telegram_handlers(self):
        """Registriert Telegram Callback-Handler"""
        try:
            # Telegram Bot Callback-Handler für Deal-Approvals registrieren
            # Dies würde normalerweise mit dem Telegram Bot Framework gemacht
            pass
        except Exception as e:
            self.logger.error(f"Register Telegram Handlers Fehler: {e}")
    
    def get_statistics(self) -> Dict:
        """Gibt Service-Statistiken zurück"""
        return {
            **self.stats,
            'active_deals': len(self.active_deals),
            'pending_approvals': len(self.pending_approvals)
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health-Status zurück"""
        active_count = len(self.active_deals)
        
        if active_count > self.max_concurrent_deals:
            status = 'warning'
            message = f'Zu viele aktive Deals: {active_count}'
        elif not self.telegram_bot:
            status = 'critical'
            message = 'Telegram Bot nicht verfügbar'
        else:
            status = 'healthy'
            message = f'{active_count} aktive Deals'
        
        return {
            'status': status,
            'message': message,
            'active_deals': active_count,
            'approval_rate': self.stats['approval_rate']
        }
    
    async def cleanup(self):
        """Cleanup Service-Ressourcen"""
        try:
            # Alle aktiven Deals speichern
            for deal_completion in self.active_deals.values():
                await self._save_deal_completion(deal_completion)
            
            # Memory cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("Deal Completion Service Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Deal Completion Cleanup Fehler: {e}")


# Test-Funktion
async def test_deal_completion_service():
    """Test-Funktion für Deal Completion Service"""
    service = DealCompletionService()
    
    try:
        # Initialisierung
        await service.initialize()
        
        # Test-Deal-Data
        test_deal_data = {
            'conversation_id': 'test_conv_123',
            'seller': 'TestSeller',
            'extracted_data': {
                'final_price': 180,
                'meeting_location': 'München Hauptbahnhof'
            },
            'conversation_history': [
                {
                    'sender': 'bot',
                    'content': 'Hallo, ist das Gerät noch verfügbar?',
                    'listing_data': {
                        'id': 'test_listing_123',
                        'title': 'Apple AirPods Pro 2. Generation',
                        'price': 200,
                        'description': 'Neuwertige AirPods Pro'
                    }
                },
                {
                    'sender': 'seller',
                    'content': 'Ja, für 180€ können Sie sie haben. Treffen wir uns am Hauptbahnhof?'
                }
            ]
        }
        
        # Deal-Completion verarbeiten
        success = await service.process_deal_completion(test_deal_data)
        print(f"Deal-Completion verarbeitet: {success}")
        
        # Statistiken
        stats = service.get_statistics()
        print(f"Statistiken: {stats}")
        
        # Health Status
        health = service.get_health_status()
        print(f"Health: {health}")
        
    finally:
        await service.cleanup()


if __name__ == "__main__":
    asyncio.run(test_deal_completion_service())