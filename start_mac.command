#!/bin/bash
# Messplatz am Mac starten (Doppelklick im Finder oder: bash start_mac.command)
cd "$(dirname "$0")"
echo "Starte Messplatz ... (Fenster offen lassen, Ctrl+C beendet)"
python3 -m messplatz "$@"
