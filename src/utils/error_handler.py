"""
Error Handler mit Exponential Backoff und Resilient Error Recovery
Zentrale Fehlerbehandlung für den Reselling-Bot
"""

import asyncio
import logging
import smtplib
import traceback
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import Dict, List, Optional, Callable, Any
from datetime import datetime, timedelta
from enum import Enum

from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
import requests
from selenium.common.exceptions import WebDriverException, TimeoutException


class ErrorSeverity(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ErrorCategory(Enum):
    NETWORK = "network"
    SELENIUM = "selenium"
    DATABASE = "database"
    API = "api"
    MEMORY = "memory"
    BUSINESS_LOGIC = "business_logic"
    CONFIGURATION = "configuration"


class ErrorHandler:
    """
    Comprehensive Error Handler für Reselling-Bot
    Features:
    - Exponential Backoff für Retries
    - Error Classification und Routing
    - Automatic Recovery Strategies
    - Alert System (Email, Telegram)
    - Error Statistics und Reporting
    - Circuit Breaker Pattern
    """
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        
        # Error Statistics
        self.error_counts = {}
        self.error_history = []
        self.circuit_breakers = {}
        
        # Configuration
        self.max_retries = 5
        self.base_wait_time = 1  # Sekunden
        self.max_wait_time = 60  # Sekunden
        self.circuit_breaker_threshold = 10  # Fehler
        self.circuit_breaker_timeout = 300  # Sekunden
        
        # Alert Configuration
        self.email_alerts_enabled = True
        self.telegram_alerts_enabled = True
        self.alert_rate_limit = timedelta(minutes=15)  # Max 1 Alert per 15min pro Error-Type
        self.last_alerts = {}
        
        # Recovery Callbacks
        self.recovery_callbacks = {}
        
        self.logger.info("Error Handler initialisiert")
    
    def _classify_error(self, error: Exception) -> tuple[ErrorCategory, ErrorSeverity]:
        """Klassifiziert Fehler nach Kategorie und Schweregrad"""
        error_type = type(error).__name__
        error_message = str(error).lower()
        
        # Network Errors
        if isinstance(error, (requests.RequestException, ConnectionError, TimeoutError)):
            severity = ErrorSeverity.MEDIUM
            if 'timeout' in error_message:
                severity = ErrorSeverity.LOW
            elif 'connection refused' in error_message:
                severity = ErrorSeverity.HIGH
            return ErrorCategory.NETWORK, severity
        
        # Selenium Errors
        if isinstance(error, (WebDriverException, TimeoutException)):
            severity = ErrorSeverity.MEDIUM
            if 'chrome' in error_message or 'driver' in error_message:
                severity = ErrorSeverity.HIGH
            return ErrorCategory.SELENIUM, severity
        
        # Database Errors
        if 'database' in error_message or 'sqlite' in error_message:
            severity = ErrorSeverity.HIGH
            if 'locked' in error_message:
                severity = ErrorSeverity.MEDIUM
            return ErrorCategory.DATABASE, severity
        
        # API Errors
        if 'api' in error_message or 'openai' in error_message or 'telegram' in error_message:
            severity = ErrorSeverity.MEDIUM
            if 'rate limit' in error_message:
                severity = ErrorSeverity.LOW
            elif 'unauthorized' in error_message:
                severity = ErrorSeverity.HIGH
            return ErrorCategory.API, severity
        
        # Memory Errors
        if isinstance(error, MemoryError) or 'memory' in error_message:
            return ErrorCategory.MEMORY, ErrorSeverity.CRITICAL
        
        # Configuration Errors
        if isinstance(error, (FileNotFoundError, KeyError)) and any(
            term in error_message for term in ['config', 'setting', 'key', 'env']
        ):
            return ErrorCategory.CONFIGURATION, ErrorSeverity.HIGH
        
        # Default: Business Logic Error
        return ErrorCategory.BUSINESS_LOGIC, ErrorSeverity.MEDIUM
    
    def _should_retry(self, error: Exception, attempt: int) -> bool:
        """Bestimmt ob ein Retry sinnvoll ist"""
        category, severity = self._classify_error(error)
        
        # Nie retry bei kritischen Fehlern
        if severity == ErrorSeverity.CRITICAL:
            return False
        
        # Nie retry bei Config-Fehlern
        if category == ErrorCategory.CONFIGURATION:
            return False
        
        # Max Retries erreicht
        if attempt >= self.max_retries:
            return False
        
        # Circuit Breaker Check
        if self._is_circuit_breaker_open(category):
            return False
        
        return True
    
    def _calculate_wait_time(self, attempt: int) -> float:
        """Berechnet Wartezeit mit Exponential Backoff und Jitter"""
        wait_time = min(
            self.base_wait_time * (2 ** attempt),
            self.max_wait_time
        )
        
        # Jitter hinzufügen (±20%)
        import random
        jitter = random.uniform(0.8, 1.2)
        return wait_time * jitter
    
    def _is_circuit_breaker_open(self, category: ErrorCategory) -> bool:
        """Prüft ob Circuit Breaker für Kategorie offen ist"""
        if category not in self.circuit_breakers:
            return False
        
        breaker = self.circuit_breakers[category]
        
        # Timeout prüfen
        if time.time() - breaker['opened_at'] > self.circuit_breaker_timeout:
            # Circuit Breaker schließen
            del self.circuit_breakers[category]
            self.logger.info(f"Circuit Breaker für {category.value} geschlossen")
            return False
        
        return True
    
    def _increment_error_count(self, category: ErrorCategory):
        """Erhöht Error Count und prüft Circuit Breaker"""
        if category not in self.error_counts:
            self.error_counts[category] = 0
        
        self.error_counts[category] += 1
        
        # Circuit Breaker öffnen wenn Threshold erreicht
        if (self.error_counts[category] >= self.circuit_breaker_threshold and 
            category not in self.circuit_breakers):
            
            self.circuit_breakers[category] = {
                'opened_at': time.time(),
                'error_count': self.error_counts[category]
            }
            
            self.logger.warning(f"Circuit Breaker für {category.value} geöffnet nach {self.error_counts[category]} Fehlern")
    
    async def handle_error(self, 
                          error: Exception, 
                          context: str = "", 
                          extra_data: Dict = None,
                          auto_retry: bool = True) -> Dict:
        """
        Hauptmethode für Fehlerbehandlung
        Returns: Error-Info Dictionary mit Recovery-Aktionen
        """
        category, severity = self._classify_error(error)
        
        # Error Info zusammenstellen
        error_info = {
            'error_type': type(error).__name__,
            'error_message': str(error),
            'category': category.value,
            'severity': severity.value,
            'context': context,
            'timestamp': datetime.now().isoformat(),
            'traceback': traceback.format_exc(),
            'extra_data': extra_data or {}
        }
        
        # Error Count erhöhen
        self._increment_error_count(category)
        
        # Error History aktualisieren
        self.error_history.append(error_info)
        
        # Alte Einträge entfernen (max 1000)
        if len(self.error_history) > 1000:
            self.error_history = self.error_history[-1000:]
        
        # Logging
        log_message = f"[{severity.value.upper()}] {category.value}: {error_info['error_message']}"
        if context:
            log_message += f" (Context: {context})"
        
        if severity == ErrorSeverity.CRITICAL:
            self.logger.critical(log_message)
        elif severity == ErrorSeverity.HIGH:
            self.logger.error(log_message)
        elif severity == ErrorSeverity.MEDIUM:
            self.logger.warning(log_message)
        else:
            self.logger.info(log_message)
        
        # Recovery Actions
        recovery_actions = []
        
        # Auto-Recovery versuchen
        if auto_retry:
            recovery_action = await self._attempt_recovery(error, category, severity, error_info)
            if recovery_action:
                recovery_actions.append(recovery_action)
        
        # Alerts senden
        if await self._should_send_alert(category, severity):
            alert_sent = await self._send_alerts(error_info)
            if alert_sent:
                recovery_actions.append('alert_sent')
        
        error_info['recovery_actions'] = recovery_actions
        return error_info
    
    async def _attempt_recovery(self, 
                               error: Exception, 
                               category: ErrorCategory, 
                               severity: ErrorSeverity,
                               error_info: Dict) -> Optional[str]:
        """Versucht automatische Recovery-Aktionen"""
        
        # Recovery Callbacks ausführen
        if category in self.recovery_callbacks:
            try:
                await self.recovery_callbacks[category](error, error_info)
                return f'recovery_callback_{category.value}'
            except Exception as e:
                self.logger.error(f"Recovery callback für {category.value} fehlgeschlagen: {e}")
        
        # Standard Recovery-Strategien
        if category == ErrorCategory.SELENIUM:
            return await self._recover_selenium_error(error, error_info)
        elif category == ErrorCategory.NETWORK:
            return await self._recover_network_error(error, error_info)
        elif category == ErrorCategory.DATABASE:
            return await self._recover_database_error(error, error_info)
        elif category == ErrorCategory.MEMORY:
            return await self._recover_memory_error(error, error_info)
        
        return None
    
    async def _recover_selenium_error(self, error: Exception, error_info: Dict) -> str:
        """Recovery für Selenium-Fehler"""
        try:
            # Chrome Driver neu starten (wird durch Memory Manager gemacht)
            from .memory_manager import get_memory_manager
            memory_manager = get_memory_manager()
            memory_manager.emergency_cleanup()
            
            await asyncio.sleep(2)  # Kurz warten
            return 'selenium_driver_restart'
            
        except Exception as e:
            self.logger.error(f"Selenium Recovery fehlgeschlagen: {e}")
            return 'selenium_recovery_failed'
    
    async def _recover_network_error(self, error: Exception, error_info: Dict) -> str:
        """Recovery für Netzwerk-Fehler"""
        try:
            # Kurz warten bei Netzwerkproblemen
            wait_time = self._calculate_wait_time(1)
            await asyncio.sleep(wait_time)
            
            return f'network_wait_{wait_time:.1f}s'
            
        except Exception as e:
            self.logger.error(f"Network Recovery fehlgeschlagen: {e}")
            return 'network_recovery_failed'
    
    async def _recover_database_error(self, error: Exception, error_info: Dict) -> str:
        """Recovery für Datenbank-Fehler"""
        try:
            # Database Connection Reset versuchen
            if 'locked' in str(error).lower():
                await asyncio.sleep(1)  # Warten bei Lock
                return 'database_wait_lock'
            else:
                # Connection Pool Reset (implementierungsabhängig)
                return 'database_connection_reset'
                
        except Exception as e:
            self.logger.error(f"Database Recovery fehlgeschlagen: {e}")
            return 'database_recovery_failed'
    
    async def _recover_memory_error(self, error: Exception, error_info: Dict) -> str:
        """Recovery für Memory-Fehler"""
        try:
            from .memory_manager import get_memory_manager
            memory_manager = get_memory_manager()
            memory_manager.emergency_cleanup()
            
            return 'memory_emergency_cleanup'
            
        except Exception as e:
            self.logger.error(f"Memory Recovery fehlgeschlagen: {e}")
            return 'memory_recovery_failed'
    
    async def _should_send_alert(self, category: ErrorCategory, severity: ErrorSeverity) -> bool:
        """Prüft ob Alert gesendet werden soll (Rate Limiting)"""
        
        # Kritische Fehler immer melden
        if severity == ErrorSeverity.CRITICAL:
            return True
        
        # High Severity Fehler mit Rate Limiting
        if severity == ErrorSeverity.HIGH:
            alert_key = f"{category.value}_{severity.value}"
            
            if alert_key in self.last_alerts:
                time_since_last = datetime.now() - self.last_alerts[alert_key]
                if time_since_last < self.alert_rate_limit:
                    return False
            
            self.last_alerts[alert_key] = datetime.now()
            return True
        
        # Medium/Low nur bei vielen Fehlern
        if category in self.error_counts and self.error_counts[category] % 10 == 0:
            return True
        
        return False
    
    async def _send_alerts(self, error_info: Dict) -> bool:
        """Sendet Alerts via Email und Telegram"""
        alerts_sent = False
        
        # Email Alert
        if self.email_alerts_enabled:
            try:
                email_sent = await self._send_email_alert(error_info)
                if email_sent:
                    alerts_sent = True
            except Exception as e:
                self.logger.error(f"Email Alert fehlgeschlagen: {e}")
        
        # Telegram Alert (wird separat implementiert)
        if self.telegram_alerts_enabled:
            try:
                telegram_sent = await self._send_telegram_alert(error_info)
                if telegram_sent:
                    alerts_sent = True
            except Exception as e:
                self.logger.error(f"Telegram Alert fehlgeschlagen: {e}")
        
        return alerts_sent
    
    async def _send_email_alert(self, error_info: Dict) -> bool:
        """Sendet Email-Alert"""
        try:
            # Email-Konfiguration aus Environment
            import os
            smtp_server = os.getenv('EMAIL_SMTP_SERVER', 'smtp.gmail.com')
            smtp_port = int(os.getenv('EMAIL_SMTP_PORT', '587'))
            email_from = os.getenv('EMAIL_FROM')
            email_password = os.getenv('EMAIL_PASSWORD')
            email_to = os.getenv('EMAIL_TO')
            
            if not all([email_from, email_password, email_to]):
                return False
            
            # Email-Inhalt
            subject = f"[Reselling-Bot] {error_info['severity'].upper()} Error: {error_info['category']}"
            
            body = f"""
Reselling-Bot Error Alert

Error Details:
- Type: {error_info['error_type']}
- Category: {error_info['category']}
- Severity: {error_info['severity']}
- Message: {error_info['error_message']}
- Context: {error_info['context']}
- Timestamp: {error_info['timestamp']}

Recovery Actions: {', '.join(error_info.get('recovery_actions', []))}

Error Statistics:
- Total Errors: {sum(self.error_counts.values())}
- Recent Errors: {len([e for e in self.error_history if (datetime.now() - datetime.fromisoformat(e['timestamp'])).total_seconds() < 3600])}

Traceback:
{error_info['traceback']}
            """
            
            # Email senden
            msg = MIMEMultipart()
            msg['From'] = email_from
            msg['To'] = email_to
            msg['Subject'] = subject
            msg.attach(MIMEText(body, 'plain'))
            
            server = smtplib.SMTP(smtp_server, smtp_port)
            server.starttls()
            server.login(email_from, email_password)
            text = msg.as_string()
            server.sendmail(email_from, email_to, text)
            server.quit()
            
            self.logger.info("Email Alert gesendet")
            return True
            
        except Exception as e:
            self.logger.error(f"Email Alert Fehler: {e}")
            return False
    
    async def _send_telegram_alert(self, error_info: Dict) -> bool:
        """Sendet Telegram-Alert (Placeholder)"""
        # Wird durch Telegram Bot implementiert
        return False
    
    def register_recovery_callback(self, category: ErrorCategory, callback: Callable):
        """Registriert Recovery-Callback für Error-Kategorie"""
        self.recovery_callbacks[category] = callback
        self.logger.info(f"Recovery callback für {category.value} registriert")
    
    def get_error_statistics(self) -> Dict:
        """Gibt Error-Statistiken zurück"""
        now = datetime.now()
        
        # Recent errors (letzte Stunde)
        recent_errors = [
            e for e in self.error_history 
            if (now - datetime.fromisoformat(e['timestamp'])).total_seconds() < 3600
        ]
        
        # Error counts by category
        category_counts = {}
        severity_counts = {}
        
        for error in recent_errors:
            category = error['category']
            severity = error['severity']
            
            category_counts[category] = category_counts.get(category, 0) + 1
            severity_counts[severity] = severity_counts.get(severity, 0) + 1
        
        return {
            'total_errors': len(self.error_history),
            'recent_errors_1h': len(recent_errors),
            'error_counts_by_category': dict(self.error_counts),
            'recent_category_counts': category_counts,
            'recent_severity_counts': severity_counts,
            'circuit_breakers_open': list(self.circuit_breakers.keys()),
            'alert_rate_limits': {k: v.isoformat() for k, v in self.last_alerts.items()}
        }
    
    async def handle_critical_error(self, error: Exception, component: str, extra_data: Dict = None):
        """Spezielle Behandlung für kritische System-Fehler"""
        self.logger.critical(f"CRITICAL ERROR in {component}: {error}")
        
        error_info = await self.handle_error(
            error, 
            context=f"critical_{component}",
            extra_data=extra_data,
            auto_retry=False
        )
        
        # Sofortige Alerts bei kritischen Fehlern
        await self._send_alerts(error_info)
        
        # Emergency Memory Cleanup
        try:
            from .memory_manager import get_memory_manager
            memory_manager = get_memory_manager()
            memory_manager.emergency_cleanup()
        except:
            pass
        
        return error_info
    
    async def handle_scraping_error(self, error: Exception, product_type: str, url: str):
        """Spezielle Behandlung für Scraping-Fehler"""
        extra_data = {
            'product_type': product_type,
            'url': url,
            'user_agent': 'unknown'  # Könnte aus Scraper kommen
        }
        
        return await self.handle_error(
            error,
            context=f"scraping_{product_type}",
            extra_data=extra_data
        )
    
    def get_health_status(self) -> Dict:
        """Gibt Error Handler Health Status zurück"""
        stats = self.get_error_statistics()
        
        # Health Score berechnen (0-100)
        recent_errors = stats['recent_errors_1h']
        total_errors = stats['total_errors']
        circuit_breakers = len(stats['circuit_breakers_open'])
        
        health_score = max(0, 100 - (recent_errors * 5) - (circuit_breakers * 20))
        
        if health_score >= 80:
            status = 'healthy'
        elif health_score >= 60:
            status = 'warning'
        elif health_score >= 40:
            status = 'degraded'
        else:
            status = 'critical'
        
        return {
            'status': status,
            'health_score': health_score,
            'recent_errors': recent_errors,
            'total_errors': total_errors,
            'circuit_breakers_open': circuit_breakers,
            'error_categories': list(self.error_counts.keys())
        }


# Retry Decorator mit Error Handler Integration
def resilient_operation(max_attempts: int = 3, 
                       error_categories: List[ErrorCategory] = None,
                       context: str = ""):
    """
    Decorator für resiliente Operationen mit Error Handler
    """
    def decorator(func):
        async def wrapper(*args, **kwargs):
            error_handler = ErrorHandler()
            
            for attempt in range(max_attempts):
                try:
                    return await func(*args, **kwargs)
                    
                except Exception as e:
                    category, severity = error_handler._classify_error(e)
                    
                    # Nur retry wenn erlaubt
                    if attempt < max_attempts - 1 and error_handler._should_retry(e, attempt):
                        wait_time = error_handler._calculate_wait_time(attempt)
                        
                        error_handler.logger.info(
                            f"Retry {attempt + 1}/{max_attempts} für {func.__name__} nach {wait_time:.1f}s"
                        )
                        
                        await asyncio.sleep(wait_time)
                        continue
                    else:
                        # Final error handling
                        await error_handler.handle_error(e, context=f"{context}_{func.__name__}")
                        raise
            
        return wrapper
    return decorator


# Test-Funktion
async def test_error_handler():
    """Test-Funktion für Error Handler"""
    error_handler = ErrorHandler()
    
    # Test verschiedene Error-Typen
    try:
        raise requests.ConnectionError("Test network error")
    except Exception as e:
        result = await error_handler.handle_error(e, "test_network")
        print(f"Network Error handled: {result}")
    
    try:
        raise MemoryError("Test memory error")
    except Exception as e:
        result = await error_handler.handle_critical_error(e, "test_component")
        print(f"Critical Error handled: {result}")
    
    # Statistics
    stats = error_handler.get_error_statistics()
    print(f"Error Statistics: {stats}")
    
    # Health Status
    health = error_handler.get_health_status()
    print(f"Health Status: {health}")


if __name__ == "__main__":
    asyncio.run(test_error_handler())