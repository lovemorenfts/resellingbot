# 🚀 RESELLING-BOT - Setup für 2GB Server

## 📋 Komplette Anleitung für Server-Transfer

### 1. **System Requirements**
- **RAM**: Mindestens 2GB (empfohlen 4GB+)
- **Disk**: ~1GB für Projekt + OS
- **OS**: Ubuntu 20.04+ oder ähnlich
- **Python**: 3.10+

### 2. **Initial Server Setup**

```bash
# System updaten
sudo apt update && sudo apt upgrade -y

# Python und Dependencies installieren
sudo apt install -y python3 python3-pip python3-venv git curl

# Chrome für Selenium installieren
sudo apt install -y google-chrome-stable

# ChromeDriver installieren
sudo apt install -y chromium-chromedriver

# Optional: Node.js für zusätzliche Tools
curl -fsSL https://deb.nodesource.com/setup_18.x | sudo -E bash -
sudo apt install -y nodejs
```

### 3. **Projekt Setup**

```bash
# Projekt clonen
cd /opt
sudo git clone https://github.com/lovemorenfts/resellingbot.git reselling-bot
cd reselling-bot

# Permissions setzen
sudo chown -R root:root /opt/reselling-bot
sudo chmod +x start_bot.sh

# Virtual Environment erstellen
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 4. **Environment Configuration**

```bash
# .env Datei erstellen (von Backup kopieren)
cp .env.example .env
nano .env
```

**Wichtige Environment Variables:**
```bash
# OpenAI API
OPENAI_API_KEY=sk-...

# eBay Kleinanzeigen Login
EBAY_USERNAME=sturmcedric2000
EBAY_PASSWORD=...
EBAY_MASTER_PASSWORD=...

# Telegram Bot
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# Clevertronic (optional)
CLEVERTRONIC_LOGIN=...
CLEVERTRONIC_PASSWORD=...
```

### 5. **Systemd Service Installation**

```bash
# Service file kopieren
sudo cp /opt/reselling-bot/reselling-bot.service /etc/systemd/system/

# Für 2GB Server: Memory Limits erhöhen
sudo nano /etc/systemd/system/reselling-bot.service
```

**Empfohlene Service-Konfiguration für 2GB Server:**

```ini
[Unit]
Description=Reselling-Bot - Vollautomatischer eBay Kleinanzeigen Bot
Documentation=https://github.com/reselling-bot/docs
After=network.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=3

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/reselling-bot
Environment=PATH=/opt/reselling-bot/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
Environment=PYTHONPATH=/opt/reselling-bot
Environment=PYTHONUNBUFFERED=1

# Environment Variables aus .env
EnvironmentFile=/opt/reselling-bot/.env
ExecStart=/opt/reselling-bot/venv/bin/python /opt/reselling-bot/main.py

# Memory Limits für 2GB Server (großzügiger)
MemoryMax=1.5G
MemoryHigh=1.2G
MemorySwapMax=500M

# Restart Policy
Restart=always
RestartSec=10
KillMode=mixed
KillSignal=SIGTERM
TimeoutStopSec=30

# Logging
StandardOutput=journal
StandardError=journal
SyslogIdentifier=reselling-bot

# Resource Limits
LimitNOFILE=65536
LimitNPROC=4096

[Install]
WantedBy=multi-user.target
```

### 6. **Service starten**

```bash
# Service aktivieren und starten
sudo systemctl daemon-reload
sudo systemctl enable reselling-bot.service
sudo systemctl start reselling-bot.service

# Status prüfen
sudo systemctl status reselling-bot.service

# Logs verfolgen
journalctl -u reselling-bot.service -f
```

### 7. **Database Setup**

```bash
# Database initialisieren
cd /opt/reselling-bot
source venv/bin/activate
python3 init_database.py

# Test ob alles funktioniert
python3 test_all_products.py
```

### 8. **Firewall & Security**

```bash
# UFW Firewall konfigurieren
sudo ufw enable
sudo ufw allow ssh
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
```

## 🎯 **Performance Optimierung für 2GB Server**

### Chrome Settings optimiert:
- **Headless Mode**: Aktiviert (spart RAM)
- **Singleton Pattern**: Nur 1 Chrome-Instanz
- **Disabled Features**: Images, CSS, etc.
- **Memory Limits**: ~300-400MB für Chrome

### Memory Monitoring:
```bash
# Memory Usage überwachen
watch -n 5 'free -h && echo "---" && ps aux --sort=-%mem | head -10'

# Service Memory verfolgen
sudo systemctl status reselling-bot.service | grep Memory
```

## 🚨 **Troubleshooting**

### Service crasht mit Memory-Error:
```bash
# Memory Limits erhöhen
sudo nano /etc/systemd/system/reselling-bot.service
# MemoryMax=1.8G

sudo systemctl daemon-reload
sudo systemctl restart reselling-bot.service
```

### Chrome Driver Probleme:
```bash
# Chrome Version prüfen
google-chrome --version
chromedriver --version

# Falls Mismatch: ChromeDriver updaten
sudo apt remove chromium-chromedriver
wget -O /tmp/chromedriver.zip https://chromedriver.storage.googleapis.com/LATEST_RELEASE/chromedriver_linux64.zip
sudo unzip /tmp/chromedriver.zip -d /usr/local/bin/
sudo chmod +x /usr/local/bin/chromedriver
```

## ✅ **Verify Setup**

```bash
# Alle Tests durchlaufen
cd /opt/reselling-bot
source venv/bin/activate

python3 test_all_products.py          # Produktkonfiguration
python3 test_complete_pipeline.py     # Kompletter Bot-Flow
python3 production_test.py            # Production-readiness

# Telegram Test
python3 -c "
import asyncio
from src.notifications.telegram_bot import TelegramBot
async def test():
    bot = TelegramBot()
    await bot.start_bot()
    await bot.send_test_message()
asyncio.run(test())
"
```

## 🎯 **Final Checklist**

- [ ] Server hat mindestens 2GB RAM
- [ ] Alle Dependencies installiert
- [ ] .env Datei korrekt konfiguriert
- [ ] Database initialisiert
- [ ] Service läuft stabil (>30min)
- [ ] Memory Usage <1.5GB
- [ ] Telegram Notifications funktionieren
- [ ] eBay Login funktioniert
- [ ] Clevertronic Preise werden abgerufen

---

**🎉 SUCCESS: Bot läuft perfekt auf 2GB Server mit optimierten Memory-Settings!**