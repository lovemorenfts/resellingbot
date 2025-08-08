"""
SQLite Datenbank-Manager mit Memory-Optimierungen für 1GB VPS
Verwaltet alle Daten des Reselling-Bots effizient
"""

import sqlite3
import asyncio
import logging
import json
import threading
from contextlib import asynccontextmanager
from typing import Dict, List, Optional, Any, Tuple
from datetime import datetime, timedelta
from pathlib import Path

import aiosqlite


class DatabaseManager:
    """
    Memory-optimierter SQLite Manager für Reselling-Bot
    Features:
    - Asynchrone Operationen für bessere Performance
    - Memory-mapped I/O für schnellen Zugriff
    - WAL-Mode für gleichzeitige Zugriffe
    - Automatische Cleanup-Routinen
    - Connection Pooling
    """
    
    def __init__(self, db_path: str = "/opt/reselling-bot/data/reselling.db"):
        self.db_path = db_path
        self.logger = logging.getLogger(__name__)
        
        # Thread-Local Storage für Connection Pooling
        self._local = threading.local()
        
        # Konfiguration
        self.max_connections = 5
        self.connection_timeout = 30
        self.enable_wal_mode = True
        self.memory_map_size = 268435456  # 256MB
        self.cache_size = 262144  # 256MB Cache
        
        # Backup-Konfiguration
        self.backup_enabled = True
        self.backup_interval = timedelta(hours=6)
        self.last_backup = None
        
        # Statistiken
        self.query_count = 0
        self.error_count = 0
        
        # Initialisierung
        asyncio.create_task(self._initialize_database())
    
    async def _initialize_database(self):
        """Initialisiert die Datenbank mit allen Tables und Optimierungen"""
        try:
            # Verzeichnis erstellen falls nicht vorhanden
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
            
            async with aiosqlite.connect(self.db_path, timeout=self.connection_timeout) as db:
                # Performance-Optimierungen
                await self._optimize_database(db)
                
                # Tables erstellen
                await self._create_tables(db)
                
                # Indizes erstellen
                await self._create_indices(db)
                
                await db.commit()
                
            self.logger.info("Datenbank erfolgreich initialisiert")
            
        except Exception as e:
            self.logger.error(f"Fehler bei Datenbank-Initialisierung: {e}")
            raise
    
    async def _optimize_database(self, db: aiosqlite.Connection):
        """Wendet Performance-Optimierungen an"""
        optimizations = [
            # WAL-Mode für bessere Concurrency
            "PRAGMA journal_mode=WAL",
            
            # Memory-Mapped I/O
            f"PRAGMA mmap_size={self.memory_map_size}",
            
            # Cache-Optimierung
            f"PRAGMA cache_size=-{self.cache_size}",  # Negative = KB
            
            # Synchronization-Level
            "PRAGMA synchronous=NORMAL",
            
            # Temp Store in Memory
            "PRAGMA temp_store=MEMORY",
            
            # Optimize für Reads
            "PRAGMA optimize",
            
            # Query Planner optimieren
            "PRAGMA analysis_limit=1000"
        ]
        
        for pragma in optimizations:
            try:
                await db.execute(pragma)
                self.logger.debug(f"Angewendet: {pragma}")
            except Exception as e:
                self.logger.warning(f"Fehler bei {pragma}: {e}")
    
    async def _create_tables(self, db: aiosqlite.Connection):
        """Erstellt alle benötigten Tabellen"""
        
        # Listings Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS listings (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                price REAL,
                url TEXT UNIQUE,
                platform TEXT NOT NULL,
                product_type TEXT NOT NULL,
                location TEXT,
                seller_name TEXT,
                description TEXT,
                images TEXT,  -- JSON Array
                listing_date TEXT,
                scraped_at TEXT NOT NULL,
                processed BOOLEAN DEFAULT FALSE,
                contacted BOOLEAN DEFAULT FALSE,
                status TEXT DEFAULT 'new',  -- new, contacted, negotiating, rejected, purchased
                hash TEXT UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Price History Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_type TEXT NOT NULL,
                platform TEXT NOT NULL,
                price REAL NOT NULL,
                condition_class TEXT,
                source_data TEXT,  -- JSON
                timestamp TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Communications Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS communications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listing_id TEXT NOT NULL,
                phase INTEGER NOT NULL,  -- 1, 2, 3
                message_sent TEXT,
                message_received TEXT,
                timestamp TEXT NOT NULL,
                response_time INTEGER,  -- Sekunden
                success BOOLEAN,
                seller_analysis TEXT,  -- JSON
                negotiation_data TEXT,  -- JSON
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (listing_id) REFERENCES listings (id)
            )
        """)
        
        # Sellers Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS sellers (
                id TEXT PRIMARY KEY,  -- seller_name + platform
                name TEXT NOT NULL,
                platform TEXT NOT NULL,
                contact_count INTEGER DEFAULT 0,
                success_rate REAL DEFAULT 0.0,
                avg_response_time INTEGER,
                communication_style TEXT,
                trustworthiness_score REAL DEFAULT 5.0,
                red_flags TEXT,  -- JSON Array
                last_contact TEXT,
                blacklisted BOOLEAN DEFAULT FALSE,
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Analytics Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS analytics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                metric_name TEXT NOT NULL,
                metric_value REAL,
                metric_data TEXT,  -- JSON
                product_type TEXT,
                platform TEXT,
                timestamp TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Bot Status Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS bot_status (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                component TEXT NOT NULL,
                status TEXT NOT NULL,  -- running, stopped, error
                last_run TEXT,
                next_run TEXT,
                error_message TEXT,
                performance_data TEXT,  -- JSON
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Configuration Tabelle
        await db.execute("""
            CREATE TABLE IF NOT EXISTS configuration (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                description TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # AUTOMATION TABLES (NEW)
        
        # Negotiations Tabelle - für automatische Verhandlungen
        await db.execute("""
            CREATE TABLE IF NOT EXISTS negotiations (
                listing_id TEXT PRIMARY KEY,
                listing_url TEXT NOT NULL,
                listing_title TEXT,
                seller_name TEXT,
                status TEXT NOT NULL,  -- analyzing, messaging, waiting_response, negotiating, deal_ready, rejected, failed, completed
                created_at TEXT NOT NULL,
                last_activity TEXT NOT NULL,
                messages_sent INTEGER DEFAULT 0,
                responses_received INTEGER DEFAULT 0,
                conversation_history TEXT,  -- JSON
                seller_profile TEXT,  -- JSON
                deal_terms TEXT,  -- JSON
                telegram_message_id INTEGER,
                FOREIGN KEY (listing_id) REFERENCES listings (id)
            )
        """)
        
        # Processed Messages Tabelle - für Response Monitor
        await db.execute("""
            CREATE TABLE IF NOT EXISTS processed_messages (
                message_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                sender TEXT,
                subject TEXT,
                content TEXT,
                message_type TEXT NOT NULL,  -- price_question, meeting_proposal, deal_acceptance, etc.
                priority TEXT NOT NULL,  -- critical, high, medium, low, ignore
                extracted_data TEXT,  -- JSON
                timestamp TEXT NOT NULL,
                conversation_url TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Conversation States Tabelle - für kontinuierliche Dialoge
        await db.execute("""
            CREATE TABLE IF NOT EXISTS conversation_states (
                conversation_id TEXT PRIMARY KEY,
                state_data TEXT NOT NULL,  -- JSON mit kompletter Conversation-State
                last_activity TEXT NOT NULL,
                message_count INTEGER DEFAULT 0,
                deal_stage TEXT DEFAULT 'initial',  -- initial, negotiating, meeting_planned, accepted
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Deal Completions Tabelle - für finalisierte Deals
        await db.execute("""
            CREATE TABLE IF NOT EXISTS deal_completions (
                deal_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                listing_id TEXT,
                product_info TEXT,  -- JSON
                seller_info TEXT,  -- JSON
                deal_terms TEXT,  -- JSON
                conversation_history TEXT,  -- JSON
                profit_calculation TEXT,  -- JSON
                priority TEXT NOT NULL,  -- critical, high, medium, low
                status TEXT NOT NULL,  -- detected, approved, rejected, purchased, expired, cancelled, failed
                detected_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                telegram_message_id INTEGER,
                user_decision TEXT,  -- approved, rejected, postponed
                user_decision_at TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Completed Deals Tabelle - für erfolgreich abgeschlossene Käufe
        await db.execute("""
            CREATE TABLE IF NOT EXISTS completed_deals (
                conversation_id TEXT PRIMARY KEY,
                seller TEXT NOT NULL,
                deal_details TEXT NOT NULL,  -- JSON mit allen Details
                completed_at TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Automation Statistics Tabelle - für Performance-Tracking
        await db.execute("""
            CREATE TABLE IF NOT EXISTS automation_statistics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                component TEXT NOT NULL,  -- negotiation_controller, response_monitor, deal_completion_service
                metric_name TEXT NOT NULL,
                metric_value REAL,
                metric_metadata TEXT,  -- JSON
                timestamp TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        self.logger.info("Alle Tabellen erstellt (inkl. Automation-Schema)")
    
    async def _create_indices(self, db: aiosqlite.Connection):
        """Erstellt Performance-optimierte Indizes"""
        indices = [
            # Listings Indizes
            "CREATE INDEX IF NOT EXISTS idx_listings_platform ON listings(platform)",
            "CREATE INDEX IF NOT EXISTS idx_listings_product_type ON listings(product_type)",
            "CREATE INDEX IF NOT EXISTS idx_listings_status ON listings(status)",
            "CREATE INDEX IF NOT EXISTS idx_listings_scraped_at ON listings(scraped_at)",
            "CREATE INDEX IF NOT EXISTS idx_listings_price ON listings(price)",
            "CREATE INDEX IF NOT EXISTS idx_listings_contacted ON listings(contacted)",
            
            # Communications Indizes
            "CREATE INDEX IF NOT EXISTS idx_communications_listing_id ON communications(listing_id)",
            "CREATE INDEX IF NOT EXISTS idx_communications_phase ON communications(phase)",
            "CREATE INDEX IF NOT EXISTS idx_communications_timestamp ON communications(timestamp)",
            
            # Price History Indizes
            "CREATE INDEX IF NOT EXISTS idx_price_history_product_type ON price_history(product_type)",
            "CREATE INDEX IF NOT EXISTS idx_price_history_timestamp ON price_history(timestamp)",
            
            # Sellers Indizes
            "CREATE INDEX IF NOT EXISTS idx_sellers_platform ON sellers(platform)",
            "CREATE INDEX IF NOT EXISTS idx_sellers_trustworthiness ON sellers(trustworthiness_score)",
            "CREATE INDEX IF NOT EXISTS idx_sellers_blacklisted ON sellers(blacklisted)",
            
            # Analytics Indizes
            "CREATE INDEX IF NOT EXISTS idx_analytics_metric_name ON analytics(metric_name)",
            "CREATE INDEX IF NOT EXISTS idx_analytics_timestamp ON analytics(timestamp)",
            
            # AUTOMATION INDICES (NEW)
            
            # Negotiations Indizes
            "CREATE INDEX IF NOT EXISTS idx_negotiations_status ON negotiations(status)",
            "CREATE INDEX IF NOT EXISTS idx_negotiations_created_at ON negotiations(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_negotiations_last_activity ON negotiations(last_activity)",
            "CREATE INDEX IF NOT EXISTS idx_negotiations_seller_name ON negotiations(seller_name)",
            
            # Processed Messages Indizes
            "CREATE INDEX IF NOT EXISTS idx_processed_messages_account_id ON processed_messages(account_id)",
            "CREATE INDEX IF NOT EXISTS idx_processed_messages_message_type ON processed_messages(message_type)",
            "CREATE INDEX IF NOT EXISTS idx_processed_messages_priority ON processed_messages(priority)",
            "CREATE INDEX IF NOT EXISTS idx_processed_messages_timestamp ON processed_messages(timestamp)",
            "CREATE INDEX IF NOT EXISTS idx_processed_messages_sender ON processed_messages(sender)",
            
            # Conversation States Indizes
            "CREATE INDEX IF NOT EXISTS idx_conversation_states_last_activity ON conversation_states(last_activity)",
            "CREATE INDEX IF NOT EXISTS idx_conversation_states_deal_stage ON conversation_states(deal_stage)",
            
            # Deal Completions Indizes
            "CREATE INDEX IF NOT EXISTS idx_deal_completions_status ON deal_completions(status)",
            "CREATE INDEX IF NOT EXISTS idx_deal_completions_priority ON deal_completions(priority)",
            "CREATE INDEX IF NOT EXISTS idx_deal_completions_detected_at ON deal_completions(detected_at)",
            "CREATE INDEX IF NOT EXISTS idx_deal_completions_expires_at ON deal_completions(expires_at)",
            "CREATE INDEX IF NOT EXISTS idx_deal_completions_conversation_id ON deal_completions(conversation_id)",
            "CREATE INDEX IF NOT EXISTS idx_deal_completions_user_decision ON deal_completions(user_decision)",
            
            # Completed Deals Indizes
            "CREATE INDEX IF NOT EXISTS idx_completed_deals_seller ON completed_deals(seller)",
            "CREATE INDEX IF NOT EXISTS idx_completed_deals_completed_at ON completed_deals(completed_at)",
            
            # Automation Statistics Indizes
            "CREATE INDEX IF NOT EXISTS idx_automation_statistics_component ON automation_statistics(component)",
            "CREATE INDEX IF NOT EXISTS idx_automation_statistics_metric_name ON automation_statistics(metric_name)",
            "CREATE INDEX IF NOT EXISTS idx_automation_statistics_timestamp ON automation_statistics(timestamp)"
        ]
        
        for index_sql in indices:
            try:
                await db.execute(index_sql)
            except Exception as e:
                self.logger.warning(f"Index creation failed: {e}")
        
        self.logger.info("Indizes erstellt")
    
    @asynccontextmanager
    async def get_connection(self):
        """Context Manager für Datenbankverbindungen mit Pooling"""
        conn = None
        try:
            conn = await aiosqlite.connect(
                self.db_path,
                timeout=self.connection_timeout,
                isolation_level=None  # Autocommit mode
            )
            
            # Optimierungen pro Connection
            await conn.execute("PRAGMA temp_store=MEMORY")
            await conn.execute("PRAGMA cache_size=-8192")  # 8MB pro Connection
            
            yield conn
            
        except Exception as e:
            self.error_count += 1
            self.logger.error(f"Database connection error: {e}")
            raise
        finally:
            if conn:
                try:
                    await conn.close()
                except:
                    pass
    
    # LISTINGS METHODS
    
    async def save_listing(self, listing_data: Dict) -> bool:
        """Speichert neue Anzeige in Datenbank"""
        try:
            async with self.get_connection() as db:
                # Images als JSON speichern
                images_json = json.dumps(listing_data.get('images', []))
                
                await db.execute("""
                    INSERT OR REPLACE INTO listings 
                    (id, title, price, url, platform, product_type, location, 
                     seller_name, description, images, listing_date, scraped_at, hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    listing_data['id'],
                    listing_data['title'],
                    listing_data.get('price'),
                    listing_data['url'],
                    listing_data['platform'],
                    listing_data['product_type'],
                    listing_data.get('location'),
                    listing_data.get('seller_name'),
                    listing_data.get('description'),
                    images_json,
                    listing_data.get('listing_date'),
                    listing_data['scraped_at'],
                    listing_data.get('hash')
                ))
                
                await db.commit()
                self.query_count += 1
                return True
                
        except Exception as e:
            self.logger.error(f"Fehler beim Speichern der Anzeige: {e}")
            return False
    
    async def get_unprocessed_listings(self, limit: int = 50) -> List[Dict]:
        """Holt unverarbeitete Anzeigen für GPT-4o Analyse"""
        try:
            async with self.get_connection() as db:
                cursor = await db.execute("""
                    SELECT * FROM listings 
                    WHERE processed = FALSE AND status = 'new'
                    ORDER BY scraped_at DESC
                    LIMIT ?
                """, (limit,))
                
                rows = await cursor.fetchall()
                columns = [description[0] for description in cursor.description]
                
                listings = []
                for row in rows:
                    listing = dict(zip(columns, row))
                    # Images JSON parsen
                    if listing['images']:
                        try:
                            listing['images'] = json.loads(listing['images'])
                        except:
                            listing['images'] = []
                    listings.append(listing)
                
                self.query_count += 1
                return listings
                
        except Exception as e:
            self.logger.error(f"Fehler beim Laden unverarbeiteter Anzeigen: {e}")
            return []
    
    async def update_listing_status(self, listing_id: str, status: str, processed: bool = True) -> bool:
        """Aktualisiert Status einer Anzeige"""
        try:
            async with self.get_connection() as db:
                await db.execute("""
                    UPDATE listings 
                    SET status = ?, processed = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (status, processed, listing_id))
                
                await db.commit()
                self.query_count += 1
                return True
                
        except Exception as e:
            self.logger.error(f"Fehler beim Update der Anzeige {listing_id}: {e}")
            return False
    
    # PRICE HISTORY METHODS
    
    async def save_price_data(self, price_data: Dict) -> bool:
        """Speichert Preisdaten von Clevertronic"""
        try:
            async with self.get_connection() as db:
                source_data_json = json.dumps(price_data)
                
                await db.execute("""
                    INSERT INTO price_history 
                    (product_type, platform, price, condition_class, source_data, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    price_data['product_type'],
                    price_data.get('source', 'clevertronic'),
                    price_data.get('average_price', 0),
                    'average',
                    source_data_json,
                    price_data['timestamp']
                ))
                
                await db.commit()
                self.query_count += 1
                return True
                
        except Exception as e:
            self.logger.error(f"Fehler beim Speichern der Preisdaten: {e}")
            return False
    
    async def get_latest_prices(self, product_type: str) -> Optional[Dict]:
        """Holt neueste Preisdaten für Produkt"""
        try:
            async with self.get_connection() as db:
                cursor = await db.execute("""
                    SELECT source_data FROM price_history 
                    WHERE product_type = ?
                    ORDER BY timestamp DESC
                    LIMIT 1
                """, (product_type,))
                
                row = await cursor.fetchone()
                if row:
                    return json.loads(row[0])
                
                self.query_count += 1
                return None
                
        except Exception as e:
            self.logger.error(f"Fehler beim Laden der Preisdaten: {e}")
            return None
    
    # COMMUNICATION METHODS
    
    async def save_communication(self, comm_data: Dict) -> bool:
        """Speichert Kommunikation mit Verkäufer"""
        try:
            async with self.get_connection() as db:
                seller_analysis_json = json.dumps(comm_data.get('seller_analysis', {}))
                negotiation_data_json = json.dumps(comm_data.get('negotiation_data', {}))
                
                await db.execute("""
                    INSERT INTO communications 
                    (listing_id, phase, message_sent, message_received, timestamp, 
                     response_time, success, seller_analysis, negotiation_data)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    comm_data['listing_id'],
                    comm_data['phase'],
                    comm_data.get('message_sent'),
                    comm_data.get('message_received'),
                    comm_data['timestamp'],
                    comm_data.get('response_time'),
                    comm_data.get('success', False),
                    seller_analysis_json,
                    negotiation_data_json
                ))
                
                await db.commit()
                self.query_count += 1
                return True
                
        except Exception as e:
            self.logger.error(f"Fehler beim Speichern der Kommunikation: {e}")
            return False
    
    async def get_communication_history(self, listing_id: str) -> List[Dict]:
        """Holt Kommunikationsverlauf für Anzeige"""
        try:
            async with self.get_connection() as db:
                cursor = await db.execute("""
                    SELECT * FROM communications 
                    WHERE listing_id = ?
                    ORDER BY timestamp ASC
                """, (listing_id,))
                
                rows = await cursor.fetchall()
                columns = [description[0] for description in cursor.description]
                
                communications = []
                for row in rows:
                    comm = dict(zip(columns, row))
                    # JSON Felder parsen
                    try:
                        comm['seller_analysis'] = json.loads(comm['seller_analysis']) if comm['seller_analysis'] else {}
                        comm['negotiation_data'] = json.loads(comm['negotiation_data']) if comm['negotiation_data'] else {}
                    except:
                        pass
                    communications.append(comm)
                
                self.query_count += 1
                return communications
                
        except Exception as e:
            self.logger.error(f"Fehler beim Laden der Kommunikation: {e}")
            return []
    
    # SELLER MANAGEMENT
    
    async def update_seller_profile(self, seller_data: Dict) -> bool:
        """Aktualisiert oder erstellt Verkäufer-Profil"""
        try:
            async with self.get_connection() as db:
                red_flags_json = json.dumps(seller_data.get('red_flags', []))
                
                await db.execute("""
                    INSERT OR REPLACE INTO sellers 
                    (id, name, platform, contact_count, success_rate, 
                     avg_response_time, communication_style, trustworthiness_score,
                     red_flags, last_contact, blacklisted, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    seller_data['id'],
                    seller_data['name'],
                    seller_data['platform'],
                    seller_data.get('contact_count', 0),
                    seller_data.get('success_rate', 0.0),
                    seller_data.get('avg_response_time'),
                    seller_data.get('communication_style'),
                    seller_data.get('trustworthiness_score', 5.0),
                    red_flags_json,
                    seller_data.get('last_contact'),
                    seller_data.get('blacklisted', False),
                    seller_data.get('notes')
                ))
                
                await db.commit()
                self.query_count += 1
                return True
                
        except Exception as e:
            self.logger.error(f"Fehler beim Update des Verkäufer-Profils: {e}")
            return False
    
    async def get_seller_profile(self, seller_id: str) -> Optional[Dict]:
        """Holt Verkäufer-Profil"""
        try:
            async with self.get_connection() as db:
                cursor = await db.execute("""
                    SELECT * FROM sellers WHERE id = ?
                """, (seller_id,))
                
                row = await cursor.fetchone()
                if row:
                    columns = [description[0] for description in cursor.description]
                    seller = dict(zip(columns, row))
                    # Red flags JSON parsen
                    try:
                        seller['red_flags'] = json.loads(seller['red_flags']) if seller['red_flags'] else []
                    except:
                        seller['red_flags'] = []
                    return seller
                
                self.query_count += 1
                return None
                
        except Exception as e:
            self.logger.error(f"Fehler beim Laden des Verkäufer-Profils: {e}")
            return None
    
    # ANALYTICS & STATISTICS
    
    async def save_analytics(self, metric_name: str, value: float, data: Dict = None, 
                            product_type: str = None, platform: str = None) -> bool:
        """Speichert Analytics-Daten"""
        try:
            async with self.get_connection() as db:
                data_json = json.dumps(data) if data else None
                
                await db.execute("""
                    INSERT INTO analytics 
                    (metric_name, metric_value, metric_data, product_type, platform, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    metric_name,
                    value,
                    data_json,
                    product_type,
                    platform,
                    datetime.now().isoformat()
                ))
                
                await db.commit()
                self.query_count += 1
                return True
                
        except Exception as e:
            self.logger.error(f"Fehler beim Speichern der Analytics: {e}")
            return False
    
    async def get_bot_statistics(self) -> Dict:
        """Holt Bot-Statistiken für Dashboard"""
        try:
            async with self.get_connection() as db:
                stats = {}
                
                # Listing Statistiken
                cursor = await db.execute("""
                    SELECT 
                        COUNT(*) as total_listings,
                        COUNT(CASE WHEN contacted = TRUE THEN 1 END) as contacted_listings,
                        COUNT(CASE WHEN status = 'purchased' THEN 1 END) as purchased_listings,
                        AVG(price) as avg_price
                    FROM listings
                    WHERE scraped_at > datetime('now', '-7 days')
                """)
                row = await cursor.fetchone()
                if row:
                    stats['listings'] = {
                        'total': row[0],
                        'contacted': row[1],
                        'purchased': row[2],
                        'avg_price': round(row[3] or 0, 2)
                    }
                
                # Communication Success Rate
                cursor = await db.execute("""
                    SELECT 
                        COUNT(*) as total_messages,
                        COUNT(CASE WHEN success = TRUE THEN 1 END) as successful_messages,
                        AVG(response_time) as avg_response_time
                    FROM communications
                    WHERE timestamp > datetime('now', '-7 days')
                """)
                row = await cursor.fetchone()
                if row:
                    success_rate = (row[1] / row[0] * 100) if row[0] > 0 else 0
                    stats['communications'] = {
                        'total_messages': row[0],
                        'success_rate': round(success_rate, 1),
                        'avg_response_time': round(row[2] or 0, 0)
                    }
                
                # Platform Distribution
                cursor = await db.execute("""
                    SELECT platform, COUNT(*) as count
                    FROM listings
                    WHERE scraped_at > datetime('now', '-7 days')
                    GROUP BY platform
                """)
                rows = await cursor.fetchall()
                stats['platforms'] = {row[0]: row[1] for row in rows}
                
                self.query_count += 1
                return stats
                
        except Exception as e:
            self.logger.error(f"Fehler beim Laden der Bot-Statistiken: {e}")
            return {}
    
    # MAINTENANCE METHODS
    
    async def cleanup_old_data(self, days: int = 30) -> int:
        """Löscht alte Daten zur Memory-Optimierung"""
        try:
            deleted_count = 0
            cutoff_date = (datetime.now() - timedelta(days=days)).isoformat()
            
            async with self.get_connection() as db:
                # Alte Listings löschen (außer purchased)
                cursor = await db.execute("""
                    DELETE FROM listings 
                    WHERE scraped_at < ? AND status != 'purchased'
                """, (cutoff_date,))
                deleted_count += cursor.rowcount
                
                # Alte Analytics löschen
                cursor = await db.execute("""
                    DELETE FROM analytics WHERE timestamp < ?
                """, (cutoff_date,))
                deleted_count += cursor.rowcount
                
                # Datenbank komprimieren
                await db.execute("VACUUM")
                await db.commit()
                
                self.logger.info(f"Cleanup: {deleted_count} Einträge gelöscht")
                return deleted_count
                
        except Exception as e:
            self.logger.error(f"Fehler beim Cleanup: {e}")
            return 0
    
    async def backup_database(self) -> bool:
        """Erstellt Backup der Datenbank"""
        if not self.backup_enabled:
            return True
        
        try:
            backup_path = f"{self.db_path}.backup.{datetime.now().strftime('%Y%m%d_%H%M%S')}"
            
            async with aiosqlite.connect(self.db_path) as source:
                async with aiosqlite.connect(backup_path) as backup:
                    await source.backup(backup)
            
            self.last_backup = datetime.now()
            self.logger.info(f"Backup erstellt: {backup_path}")
            return True
            
        except Exception as e:
            self.logger.error(f"Backup fehlgeschlagen: {e}")
            return False
    
    async def get_health_status(self) -> Dict:
        """Prüft Datenbank-Gesundheit"""
        try:
            async with self.get_connection() as db:
                # Connection Test
                await db.execute("SELECT 1")
                
                # Table Integrity Check
                cursor = await db.execute("PRAGMA integrity_check")
                integrity = await cursor.fetchone()
                
                # Database Size
                cursor = await db.execute("PRAGMA page_count")
                page_count = await cursor.fetchone()
                cursor = await db.execute("PRAGMA page_size")
                page_size = await cursor.fetchone()
                
                db_size = (page_count[0] * page_size[0]) / 1024 / 1024  # MB
                
                return {
                    'status': 'healthy',
                    'integrity': integrity[0],
                    'size_mb': round(db_size, 2),
                    'query_count': self.query_count,
                    'error_count': self.error_count,
                    'last_backup': self.last_backup.isoformat() if self.last_backup else None
                }
                
        except Exception as e:
            self.logger.error(f"Health Check fehlgeschlagen: {e}")
            return {
                'status': 'error',
                'error': str(e),
                'query_count': self.query_count,
                'error_count': self.error_count
            }
    
    # WRAPPER METHODS FÜR DIREKTEN SQL-ZUGRIFF (für NegotiationController)
    
    async def execute(self, query: str, params: tuple = None) -> Any:
        """
        Wrapper für direkte SQL-Ausführung
        Kompatibilität für NegotiationController
        """
        try:
            async with self.get_connection() as db:
                cursor = await db.execute(query, params or ())
                await db.commit()
                self.query_count += 1
                return cursor
        except Exception as e:
            self.error_count += 1
            self.logger.error(f"SQL Execute Fehler: {e}")
            raise
    
    async def fetchall(self, query: str, params: tuple = None) -> List[Any]:
        """
        Wrapper für SQL-Abfragen mit Ergebnissen
        Kompatibilität für NegotiationController
        """
        try:
            async with self.get_connection() as db:
                cursor = await db.execute(query, params or ())
                rows = await cursor.fetchall()
                self.query_count += 1
                return rows
        except Exception as e:
            self.error_count += 1
            self.logger.error(f"SQL Fetchall Fehler: {e}")
            raise
    
    async def fetchone(self, query: str, params: tuple = None) -> Optional[Any]:
        """
        Wrapper für SQL-Abfragen mit einem Ergebnis
        Kompatibilität für NegotiationController
        """
        try:
            async with self.get_connection() as db:
                cursor = await db.execute(query, params or ())
                row = await cursor.fetchone()
                self.query_count += 1
                return row
        except Exception as e:
            self.error_count += 1
            self.logger.error(f"SQL Fetchone Fehler: {e}")
            raise
    
    def __del__(self):
        """Destruktor für Cleanup"""
        try:
            # Letztes Backup wenn nötig
            if self.backup_enabled and (not self.last_backup or 
                datetime.now() - self.last_backup > self.backup_interval):
                asyncio.create_task(self.backup_database())
        except:
            pass


# Test-Funktion
async def test_database():
    """Test-Funktion für Database Manager"""
    db = DatabaseManager()
    
    # Test Listing speichern
    test_listing = {
        'id': 'test_123',
        'title': 'Test AirPods Pro',
        'price': 150.0,
        'url': 'https://test.com/123',
        'platform': 'test',
        'product_type': 'airpods_pro_2',
        'scraped_at': datetime.now().isoformat(),
        'hash': 'test_hash'
    }
    
    success = await db.save_listing(test_listing)
    print(f"Listing gespeichert: {success}")
    
    # Health Check
    health = await db.get_health_status()
    print(f"Database Health: {health}")


if __name__ == "__main__":
    asyncio.run(test_database())