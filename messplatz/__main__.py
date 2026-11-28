"""Start: python -m messplatz [--port 8080] [--no-browser] [--no-demo]"""

from __future__ import annotations

import argparse
import logging
import signal
import socket
import sys
import time
import webbrowser

from . import __version__
from .config import DATA_DIR, Config
from .server import App, serve
from .storage import Storage


def free_port(preferred: int) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 20)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if sys.platform != "win32":       # wie der Webserver selbst: kurz belegte Ports wiederverwenden
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return preferred


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="messplatz", description="Messplatz für Micro-Epsilon-Sensoren")
    parser.add_argument("--port", type=int, default=None, help="Port (Standard aus data/config.json, sonst 8080)")
    parser.add_argument("--host", default=None, help="0.0.0.0 = auch für andere Rechner im Netz erreichbar "
                        "(Standard: nur dieser PC, außer Netzzugang ist in den Einstellungen eingeschaltet)")
    parser.add_argument("--no-browser", action="store_true", help="Browser nicht automatisch öffnen")
    parser.add_argument("--no-demo", action="store_true", help="keine Demo-Sensoren anzeigen")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    config = Config()
    if args.no_demo:
        config.update({"demo": False})
    storage = Storage(DATA_DIR / "messplatz.db")
    app = App(config, storage)
    app.start()
    port = free_port(args.port or int(config.get("port", 8080)))
    host = args.host or ("0.0.0.0" if config.get("lan_access") else "127.0.0.1")
    serve(app, host, port)
    url = f"http://localhost:{port}/"
    print(f"\n  Sensor Cockpit {__version__} läuft:  {url}")
    if app.lan:
        print("  Im Netz erreichbar (Handy): Adresse und QR-Code unter Linie → Handy koppeln")
    print(f"  Daten: {DATA_DIR}")
    print("  Beenden: dieses Fenster schließen oder Strg+C\n")
    if not args.no_browser and config.get("open_browser", True):
        webbrowser.open(url)
    def stop(*_: object) -> None:
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)          # sauber beenden: laufende Messungen werden abgeschlossen
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)     # Windows: Konsolenfenster wird geschlossen
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Beende …")
    finally:
        app.shutdown()
        if app.httpd:
            app.httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
