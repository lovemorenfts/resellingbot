"""
GPT-4o Kommunikations-Engine für Reselling-Bot
Dynamische Nachrichtengenerierung mit Verkäufer-Analyse und Multi-Modal Support
"""

import asyncio
import logging
import base64
import time
import hashlib
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timedelta
from io import BytesIO

from openai import AsyncOpenAI
import requests
from PIL import Image
import aiohttp

from ..utils.config import get_config
from ..utils.database import DatabaseManager
from ..utils.memory_manager import get_memory_manager
from ..utils.error_handler import ErrorHandler


class GPTCommunicator:
    """
    GPT-4o Kommunikations-Engine für intelligente Verkäufer-Interaktion
    Features:
    - Multi-Modal Analyse (Text + Bilder)
    - Verkäufer-Psychologie Analyse
    - Dynamische Nachrichtengenerierung
    - 3-Phasen Kommunikationssystem
    - Prompt Caching für Performance
    - Rate-Limiting und Error-Handling
    """
    
    def __init__(self):
        self.config = get_config()
        self.db = DatabaseManager()
        self.memory_manager = get_memory_manager()
        self.error_handler = ErrorHandler()
        
        self.logger = logging.getLogger(__name__)
        
        # OpenAI Configuration
        self.openai_config = self.config.get_openai_config()
        
        if not self.openai_config['api_key']:
            raise ValueError("OpenAI API Key fehlt in Environment (OPENAI_API_KEY)")
        
        # OpenAI Client initialisieren
        self.client = AsyncOpenAI(api_key=self.openai_config['api_key'])
        
        # Performance Configuration
        self.model = self.openai_config['model']
        self.max_tokens = self.openai_config['max_tokens']
        self.temperature = self.openai_config['temperature']
        self.timeout = self.openai_config['timeout']
        
        # Image Analysis Configuration
        self.image_config = self.openai_config['image_analysis']
        self.max_image_size = self.image_config.get('max_image_size', 5242880)  # 5MB
        self.supported_formats = self.image_config.get('supported_formats', ['jpg', 'jpeg', 'png', 'webp'])
        
        # Caching Configuration
        self.caching_config = self.openai_config['prompt_caching']
        self.cache_enabled = self.caching_config.get('enabled', True)
        self.cache_duration = self.caching_config.get('cache_duration', 3600)
        self.prompt_cache = {}
        
        # Rate Limiting
        self.last_request_time = 0
        self.min_request_interval = 1.0  # Sekunden zwischen Requests
        self.requests_per_minute = 60
        self.request_timestamps = []
        
        # Statistiken
        self.total_requests = 0
        self.total_tokens_used = 0
        self.cache_hits = 0
        self.error_count = 0
        
        self.logger.info(f"GPT Communicator initialisiert (Model: {self.model})")
    
    async def _rate_limit_check(self):
        """Implementiert Rate-Limiting für OpenAI API"""
        current_time = time.time()
        
        # Minimum Interval prüfen
        time_since_last = current_time - self.last_request_time
        if time_since_last < self.min_request_interval:
            sleep_time = self.min_request_interval - time_since_last
            await asyncio.sleep(sleep_time)
        
        # Requests per Minute prüfen
        cutoff_time = current_time - 60
        self.request_timestamps = [ts for ts in self.request_timestamps if ts > cutoff_time]
        
        if len(self.request_timestamps) >= self.requests_per_minute:
            sleep_time = 60 - (current_time - self.request_timestamps[0])
            if sleep_time > 0:
                self.logger.debug(f"Rate limit: Warte {sleep_time:.1f}s")
                await asyncio.sleep(sleep_time)
        
        self.request_timestamps.append(current_time)
        self.last_request_time = current_time
    
    def _create_cache_key(self, prompt: str, messages: List[Dict], images: List[str] = None) -> str:
        """Erstellt Cache-Key für Prompt Caching"""
        cache_data = {
            'prompt': prompt,
            'messages': messages,
            'images': images or [],
            'model': self.model,
            'temperature': self.temperature
        }
        cache_string = str(cache_data)
        return hashlib.md5(cache_string.encode()).hexdigest()
    
    def _get_cached_response(self, cache_key: str) -> Optional[Dict]:
        """Holt gecachte Antwort falls verfügbar"""
        if not self.cache_enabled or cache_key not in self.prompt_cache:
            return None
        
        cached_data = self.prompt_cache[cache_key]
        cache_time = cached_data['timestamp']
        
        # Cache-Gültigkeit prüfen
        if time.time() - cache_time > self.cache_duration:
            del self.prompt_cache[cache_key]
            return None
        
        self.cache_hits += 1
        self.logger.debug(f"Cache hit für {cache_key[:8]}...")
        return cached_data['response']
    
    def _cache_response(self, cache_key: str, response: Dict):
        """Speichert Antwort im Cache"""
        if not self.cache_enabled:
            return
        
        self.prompt_cache[cache_key] = {
            'response': response,
            'timestamp': time.time()
        }
        
        # Cache-Größe begrenzen (max 1000 Einträge)
        if len(self.prompt_cache) > 1000:
            # Älteste Einträge entfernen
            oldest_keys = sorted(self.prompt_cache.keys(), 
                               key=lambda k: self.prompt_cache[k]['timestamp'])[:100]
            for key in oldest_keys:
                del self.prompt_cache[key]
    
    async def _download_and_process_image(self, image_url: str) -> Optional[str]:
        """
        Lädt Bild herunter und konvertiert zu base64 für GPT-4V
        
        Returns:
            Base64-encodiertes Bild oder None bei Fehlern
        """
        try:
            # Memory Check vor Download
            self.memory_manager.check_memory_usage()
            
            async with aiohttp.ClientSession() as session:
                async with session.get(image_url, timeout=30) as response:
                    if response.status != 200:
                        self.logger.warning(f"Bild Download fehlgeschlagen: {response.status}")
                        return None
                    
                    image_data = await response.read()
            
            # Größe prüfen
            if len(image_data) > self.max_image_size:
                self.logger.warning(f"Bild zu groß: {len(image_data)} bytes")
                return None
            
            # Format prüfen und Bild verarbeiten
            try:
                image = Image.open(BytesIO(image_data))
                
                # Format prüfen
                if image.format.lower() not in self.supported_formats:
                    self.logger.warning(f"Unsupported image format: {image.format}")
                    return None
                
                # Bild für GPT-4V optimieren (max 2048x2048)
                max_size = 2048
                if image.width > max_size or image.height > max_size:
                    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                
                # Zu JPEG konvertieren für konsistente Komprimierung
                output_buffer = BytesIO()
                if image.mode in ('RGBA', 'LA', 'P'):
                    # Transparenz entfernen
                    background = Image.new('RGB', image.size, (255, 255, 255))
                    if image.mode == 'P':
                        image = image.convert('RGBA')
                    background.paste(image, mask=image.split()[-1] if image.mode in ('RGBA', 'LA') else None)
                    image = background
                
                image.save(output_buffer, format='JPEG', quality=85, optimize=True)
                processed_data = output_buffer.getvalue()
                
                # Base64 encodieren
                base64_image = base64.b64encode(processed_data).decode('utf-8')
                
                self.logger.debug(f"Bild verarbeitet: {len(image_data)} -> {len(processed_data)} bytes")
                return base64_image
                
            except Exception as e:
                self.logger.error(f"Bild-Verarbeitung fehlgeschlagen: {e}")
                return None
                
        except Exception as e:
            self.logger.error(f"Bild-Download fehlgeschlagen: {e}")
            return None
    
    async def _make_openai_request(self, messages: List[Dict], system_prompt: str = None) -> Dict:
        """
        Macht OpenAI API Request mit Error-Handling und Retry-Logic
        
        Args:
            messages: Chat Messages für GPT-4o
            system_prompt: Optional system prompt
            
        Returns:
            OpenAI Response Dictionary
        """
        await self._rate_limit_check()
        
        # Messages aufbauen
        final_messages = []
        
        if system_prompt:
            final_messages.append({
                "role": "system",
                "content": system_prompt
            })
        
        final_messages.extend(messages)
        
        try:
            # Memory Check vor Request
            self.memory_manager.check_memory_usage()
            
            # OpenAI Request
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=final_messages,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                timeout=self.timeout
            )
            
            # Statistiken aktualisieren
            self.total_requests += 1
            if hasattr(response, 'usage') and response.usage:
                self.total_tokens_used += response.usage.total_tokens
            
            self.logger.debug(f"OpenAI Request erfolgreich (Tokens: {response.usage.total_tokens if hasattr(response, 'usage') and response.usage else 'unknown'})")
            return response
            
        except Exception as e:
            self.error_count += 1
            await self.error_handler.handle_error(e, "openai_request")
            raise
    
    async def analyze_seller_profile(self, listing_data: Dict) -> Dict:
        """
        Analysiert Verkäufer-Profil und Kommunikationsstil
        
        Args:
            listing_data: Anzeigendaten inkl. Titel, Beschreibung, Bilder
            
        Returns:
            Verkäufer-Analyse Dictionary
        """
        try:
            # Prompt aus Config laden
            prompt_config = self.config.get_prompt('communication_prompts', 'seller_analysis')
            if not prompt_config:
                raise ValueError("Seller analysis prompt nicht in Config gefunden")
            
            system_prompt = prompt_config['system']
            user_prompt_template = prompt_config['user']
            
            # Cache Key erstellen
            cache_key = self._create_cache_key(
                f"seller_analysis_{listing_data.get('id', 'unknown')}", 
                [listing_data]
            )
            
            # Cache prüfen
            cached_response = self._get_cached_response(cache_key)
            if cached_response:
                return cached_response
            
            # Bilder für Analyse verarbeiten
            image_analysis = []
            images = listing_data.get('images', [])
            
            if self.image_config.get('enabled', True) and images:
                # Nur erste 3 Bilder analysieren (Performance)
                for i, image_url in enumerate(images[:3]):
                    if image_url:
                        base64_image = await self._download_and_process_image(image_url)
                        if base64_image:
                            image_analysis.append(f"Bild {i+1}: Professionell aufgenommen")
                        else:
                            image_analysis.append(f"Bild {i+1}: Nicht verfügbar")
            
            # User Prompt erstellen
            user_prompt = user_prompt_template.format(
                listing_text=listing_data.get('title', '') + '\n' + listing_data.get('description', ''),
                seller_name=listing_data.get('seller_name', 'Unbekannt'),
                response_pattern='Noch keine Kommunikation',
                photo_analysis='; '.join(image_analysis) if image_analysis else 'Keine Bilder verfügbar'
            )
            
            # Messages aufbauen
            messages = [
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
            
            # OpenAI Request
            response = await self._make_openai_request(messages, system_prompt)
            
            # Response verarbeiten
            content = response.choices[0].message.content
            
            # Strukturierte Antwort parsen
            seller_analysis = self._parse_seller_analysis(content)
            
            # Cache speichern
            self._cache_response(cache_key, seller_analysis)
            
            # In Datenbank speichern
            await self.db.update_seller_profile({
                'id': f"{listing_data.get('seller_name', 'unknown')}_{listing_data.get('platform', 'unknown')}",
                'name': listing_data.get('seller_name', 'Unbekannt'),
                'platform': listing_data.get('platform', 'unknown'),
                'communication_style': seller_analysis.get('communication_style', 'neutral'),
                'trustworthiness_score': seller_analysis.get('trustworthiness_score', 5.0),
                'notes': content
            })
            
            self.logger.info(f"Verkäufer-Analyse abgeschlossen für {listing_data.get('seller_name', 'unknown')}")
            return seller_analysis
            
        except Exception as e:
            await self.error_handler.handle_error(e, "seller_analysis")
            # Fallback-Analyse
            return {
                'communication_style': 'neutral',
                'negotiation_readiness': 5,
                'sales_pressure': 'medium',
                'recommended_approach': 'Sie',
                'conversation_tone': 'formal',
                'trustworthiness_score': 5.0
            }
    
    def _parse_seller_analysis(self, analysis_text: str) -> Dict:
        """Parst GPT-4o Verkäufer-Analyse zu strukturiertem Dictionary"""
        try:
            # Standard-Werte
            analysis = {
                'communication_style': 'neutral',
                'negotiation_readiness': 5,
                'sales_pressure': 'medium',
                'recommended_approach': 'Sie',
                'conversation_tone': 'formal',
                'trustworthiness_score': 5.0
            }
            
            text_lower = analysis_text.lower()
            
            # Communication Style
            if any(word in text_lower for word in ['informell', 'locker', 'casual']):
                analysis['communication_style'] = 'informal'
            elif any(word in text_lower for word in ['formal', 'höflich', 'professionell']):
                analysis['communication_style'] = 'formal'
            
            # Negotiation Readiness (1-10)
            import re
            negotiation_match = re.search(r'verhandlungsbereitschaft[:\s]*(\d+)', text_lower)
            if negotiation_match:
                analysis['negotiation_readiness'] = int(negotiation_match.group(1))
            
            # Sales Pressure
            if any(word in text_lower for word in ['niedrig', 'entspannt', 'geduldig']):
                analysis['sales_pressure'] = 'low'
            elif any(word in text_lower for word in ['hoch', 'dringlich', 'aggressiv']):
                analysis['sales_pressure'] = 'high'
            
            # Recommended Approach
            if any(word in text_lower for word in ['du', 'duzen', 'informal']):
                analysis['recommended_approach'] = 'Du'
            
            # Conversation Tone
            if any(word in text_lower for word in ['freundlich', 'locker', 'entspannt']):
                analysis['conversation_tone'] = 'friendly'
            elif any(word in text_lower for word in ['geschäftlich', 'sachlich', 'professionell']):
                analysis['conversation_tone'] = 'business'
            
            return analysis
            
        except Exception as e:
            self.logger.error(f"Fehler beim Parsen der Verkäufer-Analyse: {e}")
            return {
                'communication_style': 'neutral',
                'negotiation_readiness': 5,
                'sales_pressure': 'medium',
                'recommended_approach': 'Sie',
                'conversation_tone': 'formal',
                'trustworthiness_score': 5.0
            }
    
    async def generate_phase1_message(self, listing_data: Dict, seller_analysis: Dict) -> str:
        """
        Generiert Phase 1 Nachricht (Interest/Interesse)
        
        Args:
            listing_data: Anzeigendaten
            seller_analysis: Verkäufer-Analyse
            
        Returns:
            Generierte Nachricht als String
        """
        try:
            # Prompt aus Config laden
            prompt_config = self.config.get_prompt('communication_prompts', 'phase1_interest')
            if not prompt_config:
                raise ValueError("Phase1 interest prompt nicht in Config gefunden")
            
            system_prompt = prompt_config['system']
            user_prompt_template = prompt_config['user']
            
            # User Prompt erstellen
            user_prompt = user_prompt_template.format(
                product_name=listing_data.get('title', 'das Produkt'),
                price=listing_data.get('price', 0),
                seller_analysis=str(seller_analysis),
                listing_text=listing_data.get('description', ''),
                communication_style=seller_analysis.get('communication_style', 'neutral'),
                greeting_style=seller_analysis.get('recommended_approach', 'Sie')
            )
            
            # Messages aufbauen
            messages = [
                {
                    "role": "user", 
                    "content": user_prompt
                }
            ]
            
            # OpenAI Request
            response = await self._make_openai_request(messages, system_prompt)
            
            generated_message = response.choices[0].message.content.strip()
            
            self.logger.info(f"Phase 1 Nachricht generiert: {len(generated_message)} Zeichen")
            return generated_message
            
        except Exception as e:
            await self.error_handler.handle_error(e, "generate_phase1_message")
            # Fallback-Nachricht
            return f"Hallo, ich interessiere mich für {listing_data.get('title', 'Ihr Produkt')}. Ist es noch verfügbar?"
    
    async def generate_phase2_message(self, listing_data: Dict, seller_analysis: Dict, seller_response: str) -> str:
        """
        Generiert Phase 2 Nachricht (Verification/Verifizierung)
        
        Args:
            listing_data: Anzeigendaten
            seller_analysis: Verkäufer-Analyse
            seller_response: Antwort des Verkäufers aus Phase 1
            
        Returns:
            Generierte Nachricht als String
        """
        try:
            prompt_config = self.config.get_prompt('communication_prompts', 'phase2_verification')
            if not prompt_config:
                raise ValueError("Phase2 verification prompt nicht in Config gefunden")
            
            system_prompt = prompt_config['system']
            user_prompt_template = prompt_config['user']
            
            # Prüfe Produkttyp für spezifische Fragen
            product_type = listing_data.get('product_type', '')
            is_airpods = 'airpods' in product_type.lower()
            is_nintendo_switch = 'nintendo_switch' in product_type.lower()
            
            if is_airpods:
                # Erweitere den Prompt mit AirPods-spezifischen Fragen
                airpods_questions = "\n\nBitte frage UNBEDINGT nach:\n"
                airpods_questions += "1. Foto vom geöffneten Case mit sichtbarer Seriennummer innen\n"
                airpods_questions += "2. Falls iPhone vorhanden: Screenshot von Einstellungen → Bluetooth → AirPods (i)\n"
                
                # Modell-spezifische Fragen
                if 'airpods_pro_1' in product_type:
                    airpods_questions += "3. Ist es die MagSafe-Version von 2021?\n"
                elif 'airpods_pro_2' in product_type:
                    # Nur fragen wenn nicht klar aus Beschreibung
                    description = listing_data.get('description', '').lower()
                    title = listing_data.get('title', '').lower()
                    if 'usb-c' not in description and 'usbc' not in description and \
                       'lightning' not in description and 'usb-c' not in title and 'usbc' not in title:
                        airpods_questions += "3. Haben die AirPods einen Lightning oder USB-C Anschluss?\n"
                
                airpods_questions += "4. Sind alle 3 Original Silikontips (S, M, L) dabei?"
                
                user_prompt = user_prompt_template.format(
                    seller_response=seller_response,
                    communication_style=seller_analysis.get('communication_style', 'neutral')
                ) + airpods_questions
            elif is_nintendo_switch:
                # Nintendo Switch spezifische Fragen
                switch_questions = "\n\nBitte frage UNBEDINGT nach:\n"
                switch_questions += "1. Ist es wirklich die neue Nintendo Switch 2 von 2025?\n"
                switch_questions += "2. Ist das Original-Netzteil dabei?\n"
                switch_questions += "3. Sind die Joy-Con Handschlaufen-Adapter dabei?\n"
                switch_questions += "4. Ist es originalverpackt oder gebraucht?\n"
                switch_questions += "5. Funktionieren alle Joy-Cons ohne Drift?\n"
                switch_questions += "6. Sind Dock, alle Kabel und beide Joy-Cons dabei?"
                
                user_prompt = user_prompt_template.format(
                    seller_response=seller_response,
                    communication_style=seller_analysis.get('communication_style', 'neutral')
                ) + switch_questions
            else:
                user_prompt = user_prompt_template.format(
                    seller_response=seller_response,
                    communication_style=seller_analysis.get('communication_style', 'neutral')
                )
            
            messages = [
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
            
            response = await self._make_openai_request(messages, system_prompt)
            generated_message = response.choices[0].message.content.strip()
            
            self.logger.info(f"Phase 2 Nachricht generiert: {len(generated_message)} Zeichen")
            return generated_message
            
        except Exception as e:
            await self.error_handler.handle_error(e, "generate_phase2_message")
            return "Könnten Sie mir bitte die Seriennummer und einen Kaufbeleg schicken? Das wäre für die Authentizität wichtig."
    
    async def generate_phase3_message(self, listing_data: Dict, seller_analysis: Dict, 
                                     offer_price: float, previous_messages: List[str]) -> str:
        """
        Generiert Phase 3 Nachricht (Negotiation/Verhandlung)
        
        Args:
            listing_data: Anzeigendaten
            seller_analysis: Verkäufer-Analyse  
            offer_price: Angebotspreis
            previous_messages: Bisherige Nachrichten
            
        Returns:
            Generierte Nachricht als String
        """
        try:
            prompt_config = self.config.get_prompt('communication_prompts', 'phase3_negotiation')
            if not prompt_config:
                raise ValueError("Phase3 negotiation prompt nicht in Config gefunden")
            
            system_prompt = prompt_config['system']
            user_prompt_template = prompt_config['user']
            
            user_prompt = user_prompt_template.format(
                original_price=listing_data.get('price', 0),
                offer_price=offer_price,
                flexibility_score=seller_analysis.get('negotiation_readiness', 5),
                condition='gut',  # Default
                previous_messages='\n'.join(previous_messages[-2:]),  # Letzte 2 Nachrichten
                payment_method='PayPal Käuferschutz',
                communication_style=seller_analysis.get('communication_style', 'neutral')
            )
            
            messages = [
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
            
            response = await self._make_openai_request(messages, system_prompt)
            generated_message = response.choices[0].message.content.strip()
            
            self.logger.info(f"Phase 3 Nachricht generiert: {len(generated_message)} Zeichen")
            return generated_message
            
        except Exception as e:
            await self.error_handler.handle_error(e, "generate_phase3_message")
            return f"Ich würde Ihnen {offer_price}€ per PayPal anbieten. Wäre das in Ordnung?"
    
    async def analyze_product_authenticity(self, listing_data: Dict) -> Dict:
        """
        Analysiert Produktauthentizität mit GPT-4V
        
        Args:
            listing_data: Anzeigendaten mit Bildern
            
        Returns:
            Authentizitäts-Analyse Dictionary
        """
        try:
            # Prüfe Produkttyp für spezifischen Prompt
            product_type = listing_data.get('product_type', '')
            is_airpods = 'airpods' in product_type.lower()
            is_nintendo_switch = 'nintendo_switch' in product_type.lower()
            
            # Wähle passenden Prompt
            if is_airpods:
                prompt_config = self.config.get_prompt('analysis_prompts', 'airpods_authenticity')
            elif is_nintendo_switch:
                prompt_config = self.config.get_prompt('analysis_prompts', 'nintendo_switch_authenticity')
            else:
                prompt_config = self.config.get_prompt('analysis_prompts', 'product_authenticity')
                
            if not prompt_config:
                raise ValueError("Product authenticity prompt nicht gefunden")
            
            system_prompt = prompt_config['system']
            user_prompt_template = prompt_config['user']
            
            # Bilder für Multi-Modal Analyse verarbeiten
            image_messages = []
            images = listing_data.get('images', [])
            
            if self.image_config.get('enabled', True) and images:
                for i, image_url in enumerate(images[:5]):  # Max 5 Bilder
                    base64_image = await self._download_and_process_image(image_url)
                    if base64_image:
                        image_messages.append({
                            "role": "user",
                            "content": [
                                {
                                    "type": "image_url",
                                    "image_url": {
                                        "url": f"data:image/jpeg;base64,{base64_image}"
                                    }
                                }
                            ]
                        })
            
            # Produktdaten für Prompt
            product_config = self.config.get_product(listing_data.get('product_type', ''))
            market_price = 0
            retail_price = 0
            if product_config:
                market_price = product_config.get('price_limits', {}).get('min_sell_price', 0)
                # Schätze Neupreis basierend auf Modell
                if 'airpods_pro_1' in product_type:
                    retail_price = 279  # Original UVP
                elif 'airpods_pro_2' in product_type and 'usbc' in product_type:
                    retail_price = 279  # Aktueller Preis
                elif 'airpods_pro_2' in product_type:
                    retail_price = 299  # Lightning Version
            
            # Unterschiedliche Parameter je nach Produkttyp
            if is_airpods:
                user_prompt = user_prompt_template.format(
                    model=listing_data.get('title', ''),
                    price=listing_data.get('price', 0),
                    retail_price=retail_price,
                    description=listing_data.get('description', ''),
                    seller_info=f"Name: {listing_data.get('seller_name', 'Unbekannt')}",
                    image_count=len(image_messages)
                )
            elif is_nintendo_switch:
                # Nintendo Switch spezifische Parameter
                if 'nintendo_switch_v2' in product_type:
                    retail_price = 350  # Geschätzter Neupreis Switch 2
                user_prompt = user_prompt_template.format(
                    model=listing_data.get('title', ''),
                    price=listing_data.get('price', 0),
                    retail_price=retail_price,
                    description=listing_data.get('description', ''),
                    seller_info=f"Name: {listing_data.get('seller_name', 'Unbekannt')}",
                    image_count=len(image_messages)
                )
            else:
                user_prompt = user_prompt_template.format(
                    product_name=listing_data.get('title', ''),
                    description=listing_data.get('description', ''),
                    image_analysis=f"{len(image_messages)} Bilder zur Analyse",
                    serial_number=listing_data.get('serial_number', 'Nicht angegeben'),
                    price=listing_data.get('price', 0),
                    market_price=market_price
                )
            
            # Messages kombinieren
            messages = [
                {
                    "role": "user",
                    "content": user_prompt
                }
            ]
            messages.extend(image_messages)
            
            response = await self._make_openai_request(messages, system_prompt)
            content = response.choices[0].message.content
            
            # Strukturierte Antwort parsen
            authenticity_analysis = self._parse_authenticity_analysis(content)
            
            self.logger.info(f"Authentizitäts-Analyse abgeschlossen: Score {authenticity_analysis.get('authenticity_score', 'unknown')}")
            return authenticity_analysis
            
        except Exception as e:
            await self.error_handler.handle_error(e, "authenticity_analysis")
            return {
                'authenticity_score': 5,
                'suspicious_features': [],
                'photo_quality': 'medium',
                'price_realism': 'medium',
                'overall_risk': 'medium'
            }
    
    def _parse_authenticity_analysis(self, analysis_text: str) -> Dict:
        """Parst GPT-4o Authentizitäts-Analyse"""
        try:
            analysis = {
                'authenticity_score': 5,
                'suspicious_features': [],
                'photo_quality': 'medium',
                'price_realism': 'medium',
                'overall_risk': 'medium'
            }
            
            text_lower = analysis_text.lower()
            
            # Authenticity Score extrahieren
            import re
            score_match = re.search(r'authentizität[:\s]*(\d+)', text_lower)
            if score_match:
                analysis['authenticity_score'] = int(score_match.group(1))
            
            # Verdächtige Merkmale
            suspicious_keywords = ['verdächtig', 'fake', 'fälschung', 'nachbau', 'kopie']
            for keyword in suspicious_keywords:
                if keyword in text_lower:
                    analysis['suspicious_features'].append(keyword)
            
            # Foto-Qualität
            if any(word in text_lower for word in ['professionell', 'hochwertig', 'klar']):
                analysis['photo_quality'] = 'high'
            elif any(word in text_lower for word in ['schlecht', 'unscharf', 'dunkel']):
                analysis['photo_quality'] = 'low'
            
            # Preis-Realismus
            if any(word in text_lower for word in ['zu niedrig', 'unrealistisch', 'verdächtig günstig']):
                analysis['price_realism'] = 'low'
            elif any(word in text_lower for word in ['angemessen', 'marktüblich', 'realistisch']):
                analysis['price_realism'] = 'high'
            
            # Gesamtrisiko
            if analysis['authenticity_score'] >= 8 and not analysis['suspicious_features']:
                analysis['overall_risk'] = 'low'
            elif analysis['authenticity_score'] <= 4 or len(analysis['suspicious_features']) >= 2:
                analysis['overall_risk'] = 'high'
            
            return analysis
            
        except Exception as e:
            self.logger.error(f"Fehler beim Parsen der Authentizitäts-Analyse: {e}")
            return {
                'authenticity_score': 5,
                'suspicious_features': [],
                'photo_quality': 'medium',
                'price_realism': 'medium',
                'overall_risk': 'medium'
            }
    
    async def detect_red_flags(self, listing_data: Dict) -> Dict:
        """
        Erkennt Red Flags und berechnet Risiko-Score
        
        Args:
            listing_data: Anzeigendaten
            
        Returns:
            Dict mit Red Flags und Risiko-Score
        """
        try:
            red_flags = []
            risk_score = 0.0
            
            # Preis-Check - AirPods-spezifische Schwellen
            price = listing_data.get('price', 0)
            product_type = listing_data.get('product_type', '')
            
            if 'airpods' in product_type.lower():
                # AirPods-spezifische Preisschwellen
                if 'airpods_pro_1' in product_type:
                    if price < 25:
                        red_flags.append(f"Unrealistisch niedriger Preis für AirPods Pro 1 ({price}€ < 25€)")
                        risk_score += 0.5  # Höhere Gewichtung
                elif 'airpods_pro_2' in product_type:
                    if price < 40:
                        red_flags.append(f"Unrealistisch niedriger Preis für AirPods Pro 2 ({price}€ < 40€)")
                        risk_score += 0.5  # Höhere Gewichtung
            else:
                # Fallback für andere Produkte
                if price < 10:
                    red_flags.append("Extrem niedriger Preis")
                    risk_score += 0.3
            
            # Titel/Beschreibung Check
            title = listing_data.get('title', '').lower()
            description = listing_data.get('description', '').lower()
            text = f"{title} {description}"
            
            # Verdächtige Keywords
            suspicious_keywords = [
                'replica', 'nachbau', 'kopie', 'fake', 'defekt', 
                'kaputt', 'wasserschaden', 'ohne garantie', 'bastler'
            ]
            
            # AirPods-spezifische Keywords
            product_type = listing_data.get('product_type', '')
            if 'airpods' in product_type.lower():
                suspicious_keywords.extend([
                    '1:1', 'alternative', 'ähnlich', 'kompatibel',
                    'tws', 'wireless earbuds', 'bluetooth kopfhörer'
                ])
            
            for keyword in suspicious_keywords:
                if keyword in text:
                    red_flags.append(f"Verdächtiges Keyword: {keyword}")
                    risk_score += 0.2
            
            # Keine Bilder
            if not listing_data.get('images'):
                red_flags.append("Keine Bilder vorhanden")
                risk_score += 0.2
            
            # Verkäufer-Check
            seller_name = listing_data.get('seller_name', '').lower()
            if any(char.isdigit() for char in seller_name[-4:]):
                red_flags.append("Verdächtiger Verkäufername")
                risk_score += 0.1
            
            # Risiko-Score normalisieren
            risk_score = min(risk_score, 1.0)
            
            return {
                'red_flags': red_flags,
                'risk_score': risk_score,
                'recommendation': 'reject' if risk_score > 0.7 else ('caution' if risk_score > 0.4 else 'proceed')
            }
            
        except Exception as e:
            self.logger.error(f"Fehler bei Red-Flag Erkennung: {e}")
            return {
                'red_flags': [],
                'risk_score': 0.5,
                'recommendation': 'caution'
            }
    
    async def generate_final_risk_assessment(self, listing_data: Dict, negotiation_data: Dict) -> Dict:
        """
        Generiert finale Risikobewertung nach allen Phasen
        
        Args:
            listing_data: Original Anzeigendaten
            negotiation_data: Alle Daten aus der Verhandlung
            
        Returns:
            Dict mit finaler Bewertung
        """
        try:
            # Sammle alle relevanten Daten
            initial_analysis = negotiation_data.get('initial_authenticity', {})
            verification_responses = negotiation_data.get('verification_responses', {})
            final_price = negotiation_data.get('final_price', listing_data.get('price', 0))
            seller_cooperation = negotiation_data.get('seller_cooperation', 5)
            
            risk_factors = []
            positive_factors = []
            final_risk_score = 0.0
            
            # Bewerte Initial-Analyse
            initial_score = initial_analysis.get('authenticity_score', 5)
            if initial_score < 5:
                risk_factors.append(f"Niedrige Initial-Authentizität: {initial_score}/10")
                final_risk_score += (10 - initial_score) * 0.2
            elif initial_score >= 8:
                positive_factors.append(f"Hohe Initial-Authentizität: {initial_score}/10")
            
            # Bewerte Verifizierung
            if verification_responses.get('serial_number_provided'):
                positive_factors.append("Seriennummer bereitgestellt")
                final_risk_score -= 0.1
            else:
                risk_factors.append("Keine Seriennummer erhalten")
                final_risk_score += 0.2
            
            if verification_responses.get('ios_screenshot_provided'):
                positive_factors.append("iOS Screenshot vorhanden")
                final_risk_score -= 0.15
            
            # AirPods-spezifische Checks
            product_type = listing_data.get('product_type', '')
            if 'airpods' in product_type.lower():
                if 'airpods_pro_1' in product_type and not verification_responses.get('magsafe_confirmed'):
                    risk_factors.append("MagSafe-Version nicht bestätigt")
                    final_risk_score += 0.1
                
                if 'airpods_pro_2' in product_type and not verification_responses.get('connector_type'):
                    risk_factors.append("Lightning/USB-C nicht geklärt")
                    final_risk_score += 0.05
                
                if not verification_responses.get('all_tips_included'):
                    risk_factors.append("Vollständigkeit der Tips unklar")
                    final_risk_score += 0.05
            
            # Bewerte Preis - AirPods-spezifisch
            price_ratio = final_price / listing_data.get('original_price', final_price)
            product_type = listing_data.get('product_type', '')
            
            if 'airpods' in product_type.lower():
                # Bei AirPods: Niedrige Preise sind GUT (sofern über Red Flag Schwelle)
                if 'airpods_pro_1' in product_type:
                    if final_price >= 25 and final_price <= 50:
                        positive_factors.append(f"Attraktiver Preis für AirPods Pro 1: {final_price}€")
                        final_risk_score -= 0.1  # BONUS für guten Deal
                elif 'airpods_pro_2' in product_type:
                    if final_price >= 40 and final_price <= 70:
                        positive_factors.append(f"Attraktiver Preis für AirPods Pro 2: {final_price}€")
                        final_risk_score -= 0.1  # BONUS für guten Deal
            else:
                # Fallback für andere Produkte
                if price_ratio < 0.4:
                    risk_factors.append(f"Sehr niedriger Endpreis: {int(price_ratio * 100)}% vom Original")
                    final_risk_score += 0.2
            
            # Verkäufer-Kooperation
            if seller_cooperation < 3:
                risk_factors.append("Schlechte Verkäufer-Kooperation")
                final_risk_score += 0.15
            elif seller_cooperation >= 8:
                positive_factors.append("Sehr kooperativer Verkäufer")
                final_risk_score -= 0.1
            
            # Normalisiere Risk Score
            final_risk_score = max(0, min(1, final_risk_score))
            
            # Empfehlung
            if final_risk_score > 0.7:
                recommendation = "ABLEHNEN - Zu hohes Risiko"
                action = "reject"
            elif final_risk_score > 0.4:
                recommendation = "VORSICHT - Mittleres Risiko, nur mit PayPal Käuferschutz"
                action = "caution"
            else:
                recommendation = "KAUFEN - Niedriges Risiko"
                action = "proceed"
            
            return {
                'final_risk_score': round(final_risk_score, 2),
                'risk_level': 'high' if final_risk_score > 0.7 else ('medium' if final_risk_score > 0.4 else 'low'),
                'risk_factors': risk_factors,
                'positive_factors': positive_factors,
                'recommendation': recommendation,
                'action': action,
                'summary': f"Finale Bewertung nach {negotiation_data.get('total_messages', 0)} Nachrichten. " +
                          f"Risiko: {int(final_risk_score * 100)}%. " +
                          f"{len(positive_factors)} positive und {len(risk_factors)} negative Faktoren."
            }
            
        except Exception as e:
            self.logger.error(f"Fehler bei finaler Risikobewertung: {e}")
            return {
                'final_risk_score': 0.5,
                'risk_level': 'medium',
                'risk_factors': ['Bewertung fehlgeschlagen'],
                'positive_factors': [],
                'recommendation': 'VORSICHT - Bewertung unvollständig',
                'action': 'caution',
                'summary': 'Fehler bei der Risikobewertung'
            }
    
    def get_statistics(self) -> Dict:
        """Gibt GPT Communicator Statistiken zurück"""
        cache_hit_rate = (self.cache_hits / max(self.total_requests, 1)) * 100
        
        return {
            'total_requests': self.total_requests,
            'total_tokens_used': self.total_tokens_used,
            'cache_hits': self.cache_hits,
            'cache_hit_rate': round(cache_hit_rate, 1),
            'error_count': self.error_count,
            'cached_prompts': len(self.prompt_cache),
            'model': self.model,
            'avg_tokens_per_request': round(self.total_tokens_used / max(self.total_requests, 1), 1)
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Health Status zurück"""
        error_rate = (self.error_count / max(self.total_requests, 1)) * 100
        
        if error_rate <= 5:
            status = 'healthy'
        elif error_rate <= 15:
            status = 'warning'
        else:
            status = 'critical'
        
        return {
            'status': status,
            'error_rate': round(error_rate, 1),
            'api_key_configured': bool(self.openai_config['api_key']),
            'cache_enabled': self.cache_enabled,
            'model': self.model,
            'total_requests': self.total_requests
        }
    
    async def cleanup(self):
        """Cleanup Ressourcen"""
        try:
            # Cache leeren
            self.prompt_cache.clear()
            
            # Memory Cleanup
            self.memory_manager.force_garbage_collection()
            
            self.logger.info("GPT Communicator Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Cleanup Fehler: {e}")


# Test-Funktion
async def test_gpt_communicator():
    """Test-Funktion für GPT Communicator"""
    communicator = GPTCommunicator()
    
    # Test-Listing
    test_listing = {
        'id': 'test_123',
        'title': 'Apple AirPods Pro 2. Generation',
        'description': 'Verkaufe meine AirPods Pro in sehr gutem Zustand.',
        'price': 180,
        'seller_name': 'MaxMustermann',
        'platform': 'ebay_kleinanzeigen',
        'images': []
    }
    
    try:
        # Verkäufer-Analyse
        seller_analysis = await communicator.analyze_seller_profile(test_listing)
        print(f"Seller Analysis: {seller_analysis}")
        
        # Phase 1 Nachricht
        message1 = await communicator.generate_phase1_message(test_listing, seller_analysis)
        print(f"Phase 1 Message: {message1}")
        
        # Statistiken
        stats = communicator.get_statistics()
        print(f"Statistics: {stats}")
        
    except Exception as e:
        print(f"Test fehlgeschlagen: {e}")
    
    finally:
        await communicator.cleanup()


if __name__ == "__main__":
    asyncio.run(test_gpt_communicator())