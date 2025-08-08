"""
Memory Manager für 1GB VPS
Überwacht und optimiert RAM-Verbrauch des Reselling-Bots
"""

import gc
import logging
import psutil
import threading
import time
from typing import Dict, Optional, Callable
from datetime import datetime, timedelta


class MemoryManager:
    """
    Memory Manager optimiert für 1GB VPS
    Features:
    - Real-time Memory Monitoring
    - Automatische Garbage Collection
    - Chrome Driver Restart bei Memory-Leaks
    - Memory Usage Alerts
    - Process Memory Tracking
    """
    
    def __init__(self):
        self.logger = logging.getLogger(__name__)
        
        # Memory Limits (in MB)
        self.max_memory_mb = 800  # 800MB von 1GB VPS
        self.warning_threshold = 600  # 600MB Warning
        self.critical_threshold = 750  # 750MB Critical
        
        # Monitoring Configuration
        self.check_interval = 30  # Sekunden
        self.force_gc_threshold = 80  # Prozent
        self.cleanup_callbacks = []
        
        # Statistics
        self.start_time = time.time()
        self.max_memory_used = 0
        self.gc_count = 0
        self.cleanup_count = 0
        self.alert_count = 0
        
        # Monitoring Thread
        self.monitoring_active = False
        self.monitor_thread = None
        
        # Chrome Driver Process Tracking
        self.chrome_processes = set()
        
        # Start Monitoring
        self.start_monitoring()
    
    def start_monitoring(self):
        """Startet Memory Monitoring Thread"""
        if not self.monitoring_active:
            self.monitoring_active = True
            self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
            self.monitor_thread.start()
            self.logger.info("Memory Monitoring gestartet")
    
    def stop_monitoring(self):
        """Stoppt Memory Monitoring"""
        self.monitoring_active = False
        if self.monitor_thread:
            self.monitor_thread.join(timeout=5)
        self.logger.info("Memory Monitoring gestoppt")
    
    def _monitor_loop(self):
        """Haupt-Monitoring Loop"""
        while self.monitoring_active:
            try:
                self.check_memory_usage()
                time.sleep(self.check_interval)
            except Exception as e:
                self.logger.error(f"Fehler im Memory Monitor: {e}")
                time.sleep(10)  # Längere Pause bei Fehlern
    
    def get_memory_info(self) -> Dict:
        """Holt aktuelle Memory-Informationen"""
        try:
            # System Memory
            system_memory = psutil.virtual_memory()
            
            # Prozess Memory
            process = psutil.Process()
            process_memory = process.memory_info()
            
            # Chrome Processes
            chrome_memory = self._get_chrome_memory_usage()
            
            memory_info = {
                'system': {
                    'total_mb': round(system_memory.total / 1024 / 1024, 1),
                    'available_mb': round(system_memory.available / 1024 / 1024, 1),
                    'used_mb': round(system_memory.used / 1024 / 1024, 1),
                    'percent': system_memory.percent
                },
                'process': {
                    'rss_mb': round(process_memory.rss / 1024 / 1024, 1),  # Resident Set Size
                    'vms_mb': round(process_memory.vms / 1024 / 1024, 1),  # Virtual Memory Size
                    'percent': round(process.memory_percent(), 2)
                },
                'chrome': {
                    'total_mb': round(chrome_memory, 1),
                    'process_count': len(self.chrome_processes)
                },
                'limits': {
                    'max_mb': self.max_memory_mb,
                    'warning_mb': self.warning_threshold,
                    'critical_mb': self.critical_threshold
                },
                'stats': {
                    'max_used_mb': round(self.max_memory_used, 1),
                    'gc_count': self.gc_count,
                    'cleanup_count': self.cleanup_count,
                    'uptime_hours': round((time.time() - self.start_time) / 3600, 1)
                }
            }
            
            # Update max memory
            current_usage = memory_info['process']['rss_mb']
            if current_usage > self.max_memory_used:
                self.max_memory_used = current_usage
            
            return memory_info
            
        except Exception as e:
            self.logger.error(f"Fehler beim Laden der Memory-Info: {e}")
            return {}
    
    def _get_chrome_memory_usage(self) -> float:
        """Berechnet Memory-Verbrauch aller Chrome-Prozesse"""
        total_memory = 0
        
        try:
            for proc in psutil.process_iter(['pid', 'name', 'memory_info']):
                try:
                    if 'chrome' in proc.info['name'].lower() or 'chromium' in proc.info['name'].lower():
                        total_memory += proc.info['memory_info'].rss
                        self.chrome_processes.add(proc.info['pid'])
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            
            return total_memory / 1024 / 1024  # MB
            
        except Exception as e:
            self.logger.debug(f"Fehler beim Chrome Memory Check: {e}")
            return 0
    
    def cleanup_if_needed(self):
        """
        Wrapper-Methode für Kompatibilität
        Führt Memory-Check und Cleanup bei Bedarf durch
        """
        self.check_memory_usage()
    
    def check_memory_usage(self) -> Dict:
        """
        Prüft Memory-Verbrauch und löst entsprechende Aktionen aus
        Returns: Memory Info mit Status
        """
        memory_info = self.get_memory_info()
        
        if not memory_info:
            return {'status': 'error'}
        
        current_mb = memory_info['process']['rss_mb']
        system_percent = memory_info['system']['percent']
        
        # Status bestimmen
        status = 'normal'
        actions_taken = []
        
        # Critical Level (>750MB or >90% system)
        if current_mb > self.critical_threshold or system_percent > 90:
            status = 'critical'
            self.alert_count += 1
            
            self.logger.warning(f"CRITICAL: Memory-Verbrauch {current_mb}MB (System: {system_percent}%)")
            
            # Aggressive Cleanup
            actions_taken.extend(self._critical_cleanup())
            
        # Warning Level (>600MB or >75% system)
        elif current_mb > self.warning_threshold or system_percent > 75:
            status = 'warning'
            
            self.logger.info(f"WARNING: Memory-Verbrauch {current_mb}MB (System: {system_percent}%)")
            
            # Standard Cleanup
            actions_taken.extend(self._standard_cleanup())
        
        # Force GC bei hohem Verbrauch
        if system_percent > self.force_gc_threshold:
            self.force_garbage_collection()
            actions_taken.append('forced_gc')
        
        memory_info['status'] = status
        memory_info['actions_taken'] = actions_taken
        
        return memory_info
    
    def _standard_cleanup(self) -> list:
        """Standard Memory Cleanup"""
        actions = []
        
        try:
            # Garbage Collection
            self.force_garbage_collection()
            actions.append('garbage_collection')
            
            # Cleanup Callbacks ausführen
            for callback in self.cleanup_callbacks:
                try:
                    callback('standard')
                    actions.append(f'callback_{callback.__name__}')
                except Exception as e:
                    self.logger.warning(f"Cleanup callback failed: {e}")
            
            self.cleanup_count += 1
            
        except Exception as e:
            self.logger.error(f"Standard cleanup failed: {e}")
        
        return actions
    
    def _critical_cleanup(self) -> list:
        """Kritische Memory Cleanup-Maßnahmen"""
        actions = []
        
        try:
            # Aggressive Garbage Collection
            self.force_garbage_collection()
            actions.append('aggressive_gc')
            
            # Chrome Processes beenden
            chrome_killed = self._kill_chrome_processes()
            if chrome_killed > 0:
                actions.append(f'killed_{chrome_killed}_chrome_processes')
            
            # Critical Cleanup Callbacks
            for callback in self.cleanup_callbacks:
                try:
                    callback('critical')
                    actions.append(f'critical_callback_{callback.__name__}')
                except Exception as e:
                    self.logger.warning(f"Critical cleanup callback failed: {e}")
            
            # Python Memory Optimization
            self._optimize_python_memory()
            actions.append('python_optimization')
            
            self.cleanup_count += 1
            
        except Exception as e:
            self.logger.error(f"Critical cleanup failed: {e}")
        
        return actions
    
    def force_garbage_collection(self):
        """Führt aggressive Garbage Collection durch"""
        try:
            # Alle Generationen sammeln
            collected = gc.collect()
            
            # Nochmal für hartnäckige Objekte
            gc.collect()
            gc.collect()
            
            self.gc_count += 1
            self.logger.debug(f"Garbage Collection: {collected} Objekte gesammelt")
            
        except Exception as e:
            self.logger.error(f"Garbage Collection failed: {e}")
    
    def _kill_chrome_processes(self) -> int:
        """Beendet Chrome-Prozesse bei kritischem Memory-Verbrauch"""
        killed_count = 0
        
        try:
            for pid in list(self.chrome_processes):
                try:
                    proc = psutil.Process(pid)
                    if 'chrome' in proc.name().lower() or 'chromium' in proc.name().lower():
                        proc.terminate()
                        killed_count += 1
                        self.logger.info(f"Chrome Process {pid} beendet")
                        
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
                except Exception as e:
                    self.logger.warning(f"Fehler beim Beenden von Chrome Process {pid}: {e}")
            
            # Chrome Process Liste leeren
            self.chrome_processes.clear()
            
        except Exception as e:
            self.logger.error(f"Fehler beim Beenden der Chrome Processes: {e}")
        
        return killed_count
    
    def _optimize_python_memory(self):
        """Optimiert Python Memory Usage"""
        try:
            # Import cache leeren
            import sys
            
            # Module cache reduzieren (vorsichtig)
            modules_to_remove = []
            for module_name in sys.modules:
                if any(pattern in module_name for pattern in ['test', 'debug', 'unused']):
                    modules_to_remove.append(module_name)
            
            for module_name in modules_to_remove[:10]:  # Max 10 Module
                try:
                    del sys.modules[module_name]
                except:
                    pass
            
            # String interning für Memory-Optimierung
            import sys
            
            self.logger.debug("Python Memory optimiert")
            
        except Exception as e:
            self.logger.error(f"Python Memory Optimierung fehlgeschlagen: {e}")
    
    def register_cleanup_callback(self, callback: Callable):
        """
        Registriert Cleanup-Callback für Memory-Druck
        Callback bekommt level ('standard' oder 'critical') als Parameter
        """
        self.cleanup_callbacks.append(callback)
        self.logger.debug(f"Cleanup callback registriert: {callback.__name__}")
    
    def unregister_cleanup_callback(self, callback: Callable):
        """Entfernt Cleanup-Callback"""
        try:
            self.cleanup_callbacks.remove(callback)
            self.logger.debug(f"Cleanup callback entfernt: {callback.__name__}")
        except ValueError:
            pass
    
    def track_chrome_process(self, pid: int):
        """Fügt Chrome-Prozess zum Tracking hinzu"""
        self.chrome_processes.add(pid)
        self.logger.debug(f"Chrome Process {pid} wird getrackt")
    
    def untrack_chrome_process(self, pid: int):
        """Entfernt Chrome-Prozess vom Tracking"""
        self.chrome_processes.discard(pid)
        self.logger.debug(f"Chrome Process {pid} nicht mehr getrackt")
    
    def get_memory_recommendations(self) -> Dict:
        """Gibt Memory-Optimierungs-Empfehlungen zurück"""
        memory_info = self.get_memory_info()
        recommendations = []
        
        if not memory_info:
            return {'recommendations': ['Memory-Info nicht verfügbar']}
        
        current_mb = memory_info['process']['rss_mb']
        chrome_mb = memory_info['chrome']['total_mb']
        system_percent = memory_info['system']['percent']
        
        # Analyse und Empfehlungen
        if current_mb > 400:
            recommendations.append("Hoher Memory-Verbrauch: Regelmäßige Garbage Collection empfohlen")
        
        if chrome_mb > 200:
            recommendations.append("Chrome-Prozesse verbrauchen viel Memory: Driver regelmäßig neustarten")
        
        if system_percent > 80:
            recommendations.append("System Memory hoch: Andere Prozesse prüfen oder VPS upgraden")
        
        if len(self.chrome_processes) > 3:
            recommendations.append("Viele Chrome-Prozesse: Parallele Scraping-Tasks reduzieren")
        
        if self.gc_count < 10 and (time.time() - self.start_time) > 3600:
            recommendations.append("Wenig Garbage Collection: Memory-Monitoring überprüfen")
        
        if not recommendations:
            recommendations.append("Memory-Verbrauch optimal")
        
        return {
            'recommendations': recommendations,
            'current_usage_mb': current_mb,
            'efficiency_score': min(100, max(0, 100 - (current_mb / 8)))  # Score basierend auf 800MB Limit
        }
    
    def get_health_status(self) -> Dict:
        """Gibt Memory-Health Status zurück"""
        memory_info = self.get_memory_info()
        
        if not memory_info:
            return {'status': 'unknown', 'error': 'Memory info unavailable'}
        
        current_mb = memory_info['process']['rss_mb']
        system_percent = memory_info['system']['percent']
        
        # Health Status bestimmen
        if current_mb > self.critical_threshold or system_percent > 90:
            status = 'critical'
            message = f"Kritischer Memory-Verbrauch: {current_mb}MB"
        elif current_mb > self.warning_threshold or system_percent > 75:
            status = 'warning'
            message = f"Erhöhter Memory-Verbrauch: {current_mb}MB"
        else:
            status = 'healthy'
            message = f"Memory-Verbrauch normal: {current_mb}MB"
        
        return {
            'status': status,
            'message': message,
            'memory_mb': current_mb,
            'system_percent': system_percent,
            'uptime_hours': round((time.time() - self.start_time) / 3600, 1),
            'cleanup_events': self.cleanup_count,
            'chrome_processes': len(self.chrome_processes)
        }
    
    def emergency_cleanup(self):
        """Notfall-Cleanup bei extremem Memory-Druck"""
        self.logger.warning("EMERGENCY: Notfall-Cleanup wird ausgeführt")
        
        try:
            # Alle Chrome-Prozesse beenden
            self._kill_chrome_processes()
            
            # Aggressive GC mehrfach
            for _ in range(5):
                self.force_garbage_collection()
                time.sleep(0.1)
            
            # Python Memory komprimieren
            self._optimize_python_memory()
            
            # Alle Critical Callbacks
            for callback in self.cleanup_callbacks:
                try:
                    callback('emergency')
                except:
                    pass
            
            self.logger.info("Notfall-Cleanup abgeschlossen")
            
        except Exception as e:
            self.logger.error(f"Notfall-Cleanup fehlgeschlagen: {e}")
    
    def __del__(self):
        """Destruktor - stoppt Monitoring"""
        try:
            self.stop_monitoring()
        except:
            pass


# Globale Memory Manager Instanz
_memory_manager = None

def get_memory_manager() -> MemoryManager:
    """Singleton Pattern für Memory Manager"""
    global _memory_manager
    if _memory_manager is None:
        _memory_manager = MemoryManager()
    return _memory_manager


# Test-Funktion
def test_memory_manager():
    """Test-Funktion für Memory Manager"""
    mm = get_memory_manager()
    
    print("Memory Manager Test")
    print("=" * 40)
    
    # Memory Info
    info = mm.get_memory_info()
    print(f"Current Memory: {info}")
    
    # Health Status
    health = mm.get_health_status()
    print(f"Health Status: {health}")
    
    # Recommendations
    recommendations = mm.get_memory_recommendations()
    print(f"Recommendations: {recommendations}")
    
    # Test Cleanup
    mm.force_garbage_collection()
    print("Garbage Collection ausgeführt")
    
    # Test Callback
    def test_callback(level):
        print(f"Cleanup callback called with level: {level}")
    
    mm.register_cleanup_callback(test_callback)
    mm._standard_cleanup()


if __name__ == "__main__":
    test_memory_manager()