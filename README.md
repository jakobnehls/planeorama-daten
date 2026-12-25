# PlaneOrama – offene Daten-Abläufe

Öffentliche Hilfsabläufe für [PlaneOrama](https://fensterblick.yprwyj2r9t.workers.dev/):

- **Wettervorrat** (`wetter/vorrat_ecmwf.py`): lädt zweimal täglich die Vorhersage und legt einen Auszug im Cloudflare-Speicher der Seite ab.

- **Prüfung der Seite** (`pruefung/`): prüft täglich die Live-Seite in einem echten Browser (Playwright: Seite lädt, Flugsuche, Karte, keine Fehler in der Konsole, Schnittstelle gültig) und misst Tempo, Barrierefreiheit und SEO (Lighthouse CI). Vor dem Live-Schalten auf Knopfdruck auch gegen eine Vorschau-Adresse: Actions → „Prüfung der Seite“ → Run workflow → Adresse eintragen. Werkzeuge: Playwright und Lighthouse CI, beide Apache-2.0.

- **Höhenwind-Archiv 250 hPa** (`wetter/hoehenwind_archiv.py`): sichert täglich den Wind in ca. 10 km Höhe (ECMWF, 00/06/12/18 UTC, weltweit 0,5°) ab 1.9.2026. Eine Datei pro Monat unter [Releases](../../releases) (`hoehenwind250_JJJJ-MM.npz`); das Format steht oben im Skript. Nachholen: Actions → „Höhenwind-Archiv (250 hPa)“ → Run workflow → Monat eintragen.

- **Wikidata-Bekanntheit** (`wikidata/bekanntheit.py`): holt einmal im Monat, in wie vielen Wikipedia-Sprachen es einen Artikel zu jeder Stadt gibt, und legt das Ergebnis im Zweig `wikidata` ab (`wikidata_staedte.json`). Übernehmen ins private Repo: `git fetch https://github.com/jakobnehls/planeorama-daten wikidata && git show FETCH_HEAD:wikidata_staedte.json > data/wikidata_staedte.json`.

- **Rollzeiten** (`rollzeiten/`, `.github/workflows/rollzeiten.yml`): am 6. jedes Monats Rollzeiten je Flughafen (Minuten vom Gate bis zum Abheben und vom Aufsetzen bis zur Parkposition, Median). USA aus der amtlichen BTS-Statistik, übrige Flughäfen und Bahnwerte aus adsb.lol-Bodenpositionen. Ergebnis unter [Releases](../../releases) „rollzeiten“: `rollzeiten.json` und `vergleich.txt` (ehrliche Prüfung: adsb.lol gegen BTS an US-Flughäfen).

- **NAT-Tracks** (`nat/nat_abruf.py`): holt zweimal täglich (ca. 14:30 und 22:30 UTC) die Nordatlantik-Tracks von der FAA-Seite und schickt sie an den Worker (`/api/nat`). Braucht die Geheimnisse `NAT_URL` und `NAT_SCHLUESSEL`; ohne sie wird nur abgerufen und geprüft. Im Protokoll steht nur eine Zusammenfassung, nicht der Meldungstext.

- **Lebenszeichen** (`.github/workflows/lebenszeichen.yml`): hält einmal pro Woche die Zeitpläne eingeschaltet, damit GitHub sie nicht nach 60 Tagen ohne Änderung abschaltet. Wer einen neuen Ablauf mit Zeitplan anlegt, trägt ihn dort in die Liste ein.

## Quellen und Lizenzen
- ECMWF IFS Open Data, © ECMWF, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Wir verwenden einen veränderten Auszug (Wolken, Wind am Boden und in 250 hPa, Niederschlagsart, Temperatur; Raster 0,25°). Für das Höhenwind-Archiv: nur Wind u/v 250 hPa, abgerufen über Amazon Web Services, auf 0,5° ausgedünnt und auf 2 Knoten gerundet.
- Wikidata ([CC0](https://creativecommons.org/publicdomain/zero/1.0/)); Auswahl der Orte aus Natural Earth (gemeinfrei).
- NOAA GFS (gemeinfrei). Sicht und Wolkenuntergrenze. NOAA unterstützt dieses Projekt nicht und steht nicht dahinter.

- U.S. DOT Bureau of Transportation Statistics, Reporting Carrier On-Time Performance (U.S. Government Works, gemeinfrei).
- adsb.lol globe_history ([ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)). Die daraus abgeleitete Rollzeiten-Tabelle (`rollzeiten.json`) steht ebenfalls unter ODbL 1.0.
- OurAirports (gemeinfrei). Flughäfen und Bahnen.

Der Code in diesem Repo steht unter der MIT-Lizenz.
