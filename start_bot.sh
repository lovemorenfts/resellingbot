#!/bin/bash

# Reselling-Bot Start-Script
# Startet den Bot mit Virtual Environment und Error-Handling

set -e  # Exit bei Fehlern

# Farben für Output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Logging-Funktion
log() {
    echo -e "${BLUE}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1"
}

error() {
    echo -e "${RED}[ERROR]${NC} $1" >&2
}

warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

# Banner
echo "🤖 Reselling-Bot v1.0.0"
echo "=" $(printf "%.0s=" {1..50})

# Working Directory
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" &> /dev/null && pwd)"
cd "$SCRIPT_DIR"

log "Working Directory: $SCRIPT_DIR"

# Pre-Flight Checks
log "Führe Pre-Flight Checks durch..."

# Python Version Check
if ! command -v python3 &> /dev/null; then
    error "Python 3 ist nicht installiert!"
    exit 1
fi

PYTHON_VERSION=$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:2])))')
REQUIRED_VERSION="3.8"

if [ "$(printf '%s\n' "$REQUIRED_VERSION" "$PYTHON_VERSION" | sort -V | head -n1)" != "$REQUIRED_VERSION" ]; then
    error "Python 3.8+ erforderlich. Aktuelle Version: $PYTHON_VERSION"
    exit 1
fi

success "Python Version: $PYTHON_VERSION ✓"

# Virtual Environment Check
if [ ! -d "venv" ]; then
    warning "Virtual Environment nicht gefunden. Erstelle..."
    python3 -m venv venv
    success "Virtual Environment erstellt ✓"
fi

# Virtual Environment aktivieren
log "Aktiviere Virtual Environment..."
source venv/bin/activate

# Dependencies Check
log "Prüfe Dependencies..."
if [ -f "requirements.txt" ]; then
    # Nur installieren wenn nötig
    if [ ! -f "venv/.deps_installed" ] || [ "requirements.txt" -nt "venv/.deps_installed" ]; then
        log "Installiere/Aktualisiere Dependencies..."
        pip install --upgrade pip
        pip install -r requirements.txt
        touch venv/.deps_installed
        success "Dependencies installiert ✓"
    else
        success "Dependencies bereits aktuell ✓"
    fi
else
    error "requirements.txt nicht gefunden!"
    exit 1
fi

# Environment Variables Check
log "Prüfe Environment Variables..."

if [ ! -f ".env" ]; then
    if [ -f ".env.example" ]; then
        warning ".env Datei nicht gefunden. Kopiere .env.example..."
        cp .env.example .env
        warning "Bitte .env Datei konfigurieren und erneut starten!"
        echo ""
        echo "Erforderliche Environment Variables:"
        echo "- OPENAI_API_KEY"
        echo "- TELEGRAM_BOT_TOKEN" 
        echo "- TELEGRAM_CHAT_ID"
        exit 1
    else
        error ".env und .env.example nicht gefunden!"
        exit 1
    fi
fi

# Load .env
if [ -f ".env" ]; then
    export $(cat .env | grep -v '^#' | xargs)
fi

# Kritische Environment Variables prüfen
REQUIRED_VARS=("OPENAI_API_KEY" "TELEGRAM_BOT_TOKEN" "TELEGRAM_CHAT_ID")
MISSING_VARS=()

for var in "${REQUIRED_VARS[@]}"; do
    if [ -z "${!var}" ]; then
        MISSING_VARS+=("$var")
    fi
done

if [ ${#MISSING_VARS[@]} -ne 0 ]; then
    error "Fehlende Environment Variables: ${MISSING_VARS[*]}"
    error "Bitte .env Datei konfigurieren!"
    exit 1
fi

success "Environment Variables konfiguriert ✓"

# Directory Structure Check
log "Prüfe Verzeichnisstruktur..."
REQUIRED_DIRS=("src" "config" "data" "logs")

for dir in "${REQUIRED_DIRS[@]}"; do
    if [ ! -d "$dir" ]; then
        warning "Erstelle Verzeichnis: $dir"
        mkdir -p "$dir"
    fi
done

success "Verzeichnisstruktur bereit ✓"

# Chrome/Chromium Check für Selenium
log "Prüfe Chrome/Chromium Installation..."
if command -v google-chrome &> /dev/null; then
    CHROME_VERSION=$(google-chrome --version 2>/dev/null || echo "Unknown")
    success "Chrome gefunden: $CHROME_VERSION ✓"
elif command -v chromium-browser &> /dev/null; then
    CHROME_VERSION=$(chromium-browser --version 2>/dev/null || echo "Unknown")
    success "Chromium gefunden: $CHROME_VERSION ✓"
else
    warning "Chrome/Chromium nicht gefunden - Selenium könnte Probleme haben"
    warning "Installation mit: sudo apt install google-chrome-stable"
fi

# Memory Check
AVAILABLE_MEMORY=$(free -m | awk 'NR==2{printf "%.0f", $7}')
if [ "$AVAILABLE_MEMORY" -lt 200 ]; then
    warning "Wenig verfügbarer Speicher: ${AVAILABLE_MEMORY}MB"
    warning "Bot läuft optimiert, aber Performance könnte beeinträchtigt sein"
else
    success "Verfügbarer Speicher: ${AVAILABLE_MEMORY}MB ✓"
fi

# Permissions Check
log "Prüfe Dateiberechtigungen..."
if [ ! -w "." ]; then
    error "Keine Schreibberechtigung im aktuellen Verzeichnis!"
    exit 1
fi

success "Alle Pre-Flight Checks bestanden ✓"

# Bot starten
echo ""
log "🚀 Starte Reselling-Bot..."
echo ""

# Signal Handler für graceful shutdown
trap 'log "Shutdown Signal empfangen..."; exit 0' SIGINT SIGTERM

# Bot mit Error-Handling starten
while true; do
    log "Starte Bot-Prozess..."
    
    # Main Bot starten
    if python3 main.py; then
        log "Bot beendet sich sauber"
        break
    else
        EXIT_CODE=$?
        error "Bot-Prozess beendet mit Exit-Code: $EXIT_CODE"
        
        # Auto-Restart bei bestimmten Fehlern
        if [ $EXIT_CODE -eq 130 ]; then
            # SIGINT (Ctrl+C) - Normaler Exit
            log "Shutdown durch User-Signal"
            break
        elif [ $EXIT_CODE -eq 1 ]; then
            # Allgemeiner Fehler - Restart nach Delay
            warning "Starte Bot in 30 Sekunden neu..."
            sleep 30
        else
            # Unbekannter Exit-Code - Abbruch
            error "Kritischer Fehler - Abbruch"
            break
        fi
    fi
done

log "Bot-Prozess beendet"
success "Auf Wiedersehen! 👋"