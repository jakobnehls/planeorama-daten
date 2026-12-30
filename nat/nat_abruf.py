#!/usr/bin/env python3
"""
NAT-Tracks (Nordatlantik) von der FAA-Seite holen und an den Worker schicken.

Übernommen aus dem privaten Repo (Pull Request 17, Zweig routen/stufen-vorbereitung, Stand cbdbbed, werkzeuge/nat_abruf.py).
Änderungen hier: (1) Ohne die Geheimnisse NAT_URL/NAT_SCHLUESSEL wird nur abgerufen und geprüft, nichts gesendet.
(2) Im Protokoll steht nur eine kurze Zusammenfassung (Teile, Track-Buchstaben, Gültigkeit, TMI), nie der ganze Meldungstext:
    Das Protokoll eines öffentlichen Repos kann jeder lesen, und den Meldungstext verbreiten wir nicht weiter
    (Lizenzstand GELB, offene-fragen.md Nr. 9: nur Tatsachen nutzen, Quelle „NATS/NAV CANADA über FAA“).

Die Seite https://notams.aim.faa.gov/nat.html (leitet auf https://nms.aim.faa.gov/nat um) wird per JavaScript aufgebaut, deshalb
wird sie in einem echten (unsichtbaren) Browser geöffnet. Der Text aller Meldungen geht an POST /api/nat des Workers; dort wird er
gelesen (src/nat.js) und je Richtung und Tag abgelegt. Mehr als zwei bis vier Abrufe pro Tag nicht (öffentlicher Dienst).

Aufruf:
  NAT_URL=https://…/api/nat NAT_SCHLUESSEL=… python3 nat_abruf.py     # holt die Seite und schickt sie
  python3 nat_abruf.py                                                 # ohne Geheimnisse: nur holen und prüfen
  NAT_URL=… NAT_SCHLUESSEL=… python3 nat_abruf.py --datei meldung.txt  # schickt einen vorhandenen Text (Test)
Voraussetzung für den Seitenabruf: pip install playwright && python -m playwright install --with-deps chromium
Rückgabe: 0 = gesendet, oder ohne Geheimnisse: Abruf in Ordnung (dann nur ein Hinweis im Protokoll, kein Fehler);
          1 = echter Fehler (Seite nicht erreichbar, keine NAT-Meldung gefunden, Senden fehlgeschlagen).
"""
import json, os, re, sys, urllib.error, urllib.request

SEITE = "https://notams.aim.faa.gov/nat.html"


def seitentext():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        s = b.new_page()
        antwort = s.goto(SEITE, wait_until="networkidle", timeout=60000)
        print(f"Seite: HTTP {antwort.status if antwort else '?'}, Adresse nach Weiterleitung: {s.url}", flush=True)
        s.wait_for_selector("text=North Atlantic Tracks", timeout=30000)
        s.wait_for_selector("article", timeout=30000)
        text = s.inner_text("main")
        b.close()
    return text


def zusammenfassung(text):
    """Nur Tatsachen fürs Protokoll, kein Meldungstext."""
    t = re.sub(r"\s+", " ", text)
    teile = re.findall(r"NAT-\d+/\d+ TRACKS", t)
    fenster = sorted(set(re.findall(r"INCLUSIVE ([A-Z]{3} \d{1,2}/\d{4}Z TO [A-Z]{3} \d{1,2}/\d{4}Z)", t)))
    tmi = sorted(set(re.findall(r"TMI IS (\d{3})", t)))
    buchstaben = sorted(set(re.findall(r"(?:^|-|\s)([A-Z]) [A-Z0-9]{3,5} (?:\d{2,4}/\d{2,4} )+.*?(?=EAST LVLS)", t)))
    return (f"{len(text)} Zeichen, {len(teile)} Meldungsteile, Gültigkeit: {', '.join(fenster) or '–'}, "
            f"TMI: {', '.join(tmi) or '–'}, Tracks: {''.join(buchstaben) or '–'}")


def senden(text):
    req = urllib.request.Request(os.environ["NAT_URL"], method="POST", data=json.dumps({"text": text}).encode(),
                                 headers={"x-schluessel": os.environ["NAT_SCHLUESSEL"], "content-type": "application/json",
                                          "User-Agent": "PlaneOrama-NAT/1.0"})  # ohne Kennung lehnt Cloudflare ab (Fehler 1010)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.read().decode("utf-8", "replace")


def main():
    if "--datei" in sys.argv:
        text = open(sys.argv[sys.argv.index("--datei") + 1], encoding="utf-8").read()
    else:
        try:
            text = seitentext()
        except Exception as e:
            print(f"FEHLER beim Seitenabruf: {type(e).__name__}: {str(e)[:300]}", flush=True)
            return 1
    if "NAT-" not in text or "TRACKS" not in text:
        print("FEHLER: Keine NAT-Meldung im Seitentext gefunden (Seite geändert?). Nichts gesendet.", flush=True)
        print(f"  (Seitentext {len(text)} Zeichen, Anfang: {text[:80]!r})", flush=True)
        return 1
    print("Abruf in Ordnung:", zusammenfassung(text), flush=True)
    fehlen = [k for k in ("NAT_URL", "NAT_SCHLUESSEL") if not os.environ.get(k)]
    if fehlen:
        # Kein Fehler (sonst bei jedem Lauf eine Mail), aber als Hinweis in der Zusammenfassung des Laufs sichtbar
        print(f"::warning::Geheimnisse fehlen: {', '.join(fehlen)} → Abruf in Ordnung, nichts gesendet.", flush=True)
        return 0
    try:
        status, antwort = senden(text)
    except urllib.error.HTTPError as e:
        hinweis = " (Endpunkt nicht gefunden – ist /api/nat schon live?)" if e.code == 404 else \
                  " (Schlüssel falsch?)" if e.code in (401, 403) else ""
        print(f"FEHLER beim Senden: HTTP {e.code}{hinweis}: {e.read().decode('utf-8', 'replace')[:300]}", flush=True)
        return 1
    except Exception as e:
        print(f"FEHLER beim Senden: {type(e).__name__}: {str(e)[:300]}", flush=True)
        return 1
    print(f"Gesendet: HTTP {status}, Antwort des Workers: {antwort[:500]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
