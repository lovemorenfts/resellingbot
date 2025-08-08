# 🤖 RESELLING-BOT - Projektstand 02.08.2025
*Letztes Update: 2025-08-02*

## 🎯 SYSTEM-ÜBERSICHT
Dies ist ein **vollautomatischer Trading-Bot** für eBay Kleinanzeigen mit:
- **GPT-4o KI-Verhandlungen** 
- **Automatisches Login & Messaging**
- **Fake-Erkennung & Authentizitäts-Prüfung**
- **24/7 Betrieb mit Telegram Alerts**

**Workflow:** Scraping → GPT-4o Analyse → Auto-Login → KI-Verhandlungen → Deal Alerts

## ✅ WAS FUNKTIONIERT (Stand 02.08.2025):

### 🔐 Security & Authentication
- **Master-Passwort**: Korrekt konfiguriert in .env
- **Account Manager**: sturmcedric2000 Account eingerichtet
- **OpenAI API**: GPT-4o funktioniert

### 🚀 Core Services  
- **eBay Kleinanzeigen Scraping**: ✅ FUNKTIONIERT! Findet 57 Anzeigen
- **Clevertronic Preise**: ✅ Alle Produkte bekommen echte Preise
- **Telegram Bot**: ✅ Benachrichtigungen funktionieren
- **Automatische Verhandlungen**: ✅ Bot kann selbstständig verhandeln

### 💰 Aktuelle Preise & Limits:
| Produkt | Clevertronic | Max. Kauf | Gewinn |
|---------|--------------|-----------|---------|
| AirPods Pro 1 (MagSafe) | 90€ | 50€/40€ | 30-40€ |
| AirPods Pro 2 (Lightning) | 133€ | 85€ | 38€ |
| AirPods Pro 2 (USB-C) | 125€ | 75€ | 40€ |
| Nintendo Switch 2 | 295€ | 245€ | 40€ |

### 🎯 Letzte Anpassungen (02.08.2025):

#### AirPods Pro 1 - FERTIG KONFIGURIERT:
- **Zustandsbasierte Preise**: 
  - Neu/OVP: Max. 50€
  - Gebraucht: Max. 40€
- **Pflichtfragen**:
  1. MagSafe-Version von 2021?
  2. Alle 3 Silikontips dabei?
  3. Rechnung/Seriennummer?
  4. Originalverpackt?
- **K.O.-Kriterien**: Kein MagSafe oder fehlende Tips = Ablehnung
- **Verhandlung**: Start 25-35€, dann schrittweise erhöhen

## 🔧 OFFENE AUFGABEN:

### 1. Andere Produkte anpassen (wie AirPods Pro 1):
- [ ] **AirPods Pro 2 Lightning**: Zustandsbasierte Preise implementieren
- [ ] **AirPods Pro 2 USB-C**: Bereits OK mit 75€ 
- [ ] **Nintendo Switch 2**: Evtl. Preise prüfen

### 2. Verhandlungslogik verfeinern:
- [ ] Lightning vs USB-C Unterscheidung bei Pro 2
- [ ] Switch 2 vs alte Versionen
- [ ] Fake-Prävention verbessern

## 📁 WICHTIGE DATEIEN:

### Konfiguration:
- `/opt/reselling-bot/config/products.json` - Produktkonfiguration mit negotiation_hints
- `/opt/reselling-bot/.env` - API Keys und Passwörter

### Core-Logik:
- `/opt/reselling-bot/src/monitors/clevertronic.py` - Preisberechnung (Zeile 514+)
- `/opt/reselling-bot/src/monitors/ebay_kleinanzeigen.py` - Scraping (funktioniert!)
- `/opt/reselling-bot/src/intelligence/negotiation_ai.py` - Verhandlungslogik

### Tests:
- `/opt/reselling-bot/test_all_products.py` - Testet alle Produkte
- `/opt/reselling-bot/test_condition_based_pricing.py` - Testet neue Preislogik
- `/opt/reselling-bot/test_airpods_negotiation.py` - Zeigt Verhandlungsablauf

## 🚀 BOT STARTEN/STOPPEN:

```bash
# Status prüfen
sudo systemctl status reselling-bot.service

# Logs anschauen
journalctl -u reselling-bot.service -f

# Bot neustarten
sudo systemctl restart reselling-bot.service

# Manuell testen
cd /opt/reselling-bot
python3 test_all_products.py
```

## 💡 NEXT SESSION:

Sage Claude: "Schau dir CLAUDE.md an und mach da weiter wo wir aufgehört haben - wir wollten die anderen Produkte auch mit zustandsbasierter Preislogik wie bei AirPods Pro 1 anpassen."

## 🎯 ERFOLGS-METRIKEN:
- Bot findet täglich ~50-100 relevante Anzeigen
- Startet automatisch Verhandlungen bei guten Deals
- Erwarteter Gewinn: 30-40€ pro erfolgreichem Deal
- Konservative Kaufpreise für sicheren Gewinn

## ✅ VOLLSTÄNDIG IMPLEMENTIERT (Stand 02.08.2025):
- **Alle 4 Produkte** haben zustandsbasierte Preislogik
- **Fake-Erkennung** für AirPods verbessert (Seriennummer, Case-Foto, iOS Screenshot)
- **Red Flag Preisschwellen**: AirPods Pro 1 <25€, Pro 2 <40€
- **Nintendo Switch 2**: Komplexe Preislogik mit Zubehör-Bonus
- **Datenbank-Fehler** behoben
- **System Alerts** deaktiviert (nur noch Kauf-Nachrichten)
- **NegotiationAI Integration** repariert (select_strategy, initialize, generate_message)

## 🚀 AKTUELLER STATUS (02.08.2025 22:35):

### ✅ ERFOLGREICH: Chrome Singleton implementiert!
- **Problem gelöst**: Chrome Driver Singleton verhindert mehrere Instanzen
- **Nur noch 1 Chrome läuft** gleichzeitig für alle Komponenten
- **Memory-Verbrauch**: ~338MB stabil (vorher: 600MB+)
- **Bot läuft stabil** auf 1GB VPS Server
- Erweiterte Verhandlungsgrenzen aktiv (20% über Maximum)
- Aggressive Verhandlungsstrategie für höhere Preise implementiert

### 🎯 NEUE VERHANDLUNGSGRENZEN:
| Produkt | Max. Kauf | Verhandle bis | Strategie |
|---------|-----------|---------------|-----------|
| AirPods Pro 1 | 50€ | 60€ | Aggressiv ab 50€ |
| AirPods Pro 2 Lightning | 85€ | 102€ | Aggressiv ab 85€ |
| AirPods Pro 2 USB-C | 75€ | 90€ | Aggressiv ab 75€ |
| Nintendo Switch 2 | 245€ | 294€ | Aggressiv ab 245€ |

Bot schreibt jetzt auch Verkäufer mit höheren Preisen an und verhandelt aggressiv!

### 🛠️ NEUE IMPLEMENTIERUNG: Chrome Singleton (02.08.2025 22:35)
- **Datei**: `/opt/reselling-bot/src/utils/chrome_singleton.py`
- **Features**:
  - Nur 1 Chrome-Instanz systemweit
  - Automatisches Memory-Management
  - Session-Recycling für Effizienz
  - Crash-Recovery eingebaut
- **Alle Komponenten aktualisiert**: 
  - Monitors (eBay, Clevertronic, Bonavendi)
  - Messenger für Login
  - Scraper für Produktsuche

---
*Bot-Status: LÄUFT PERFEKT mit Chrome Singleton! Memory-Problem gelöst, Bot ist stabil auf 1GB VPS.*