# PlaneOrama – offene Daten-Abläufe

Öffentliche Hilfsabläufe für [PlaneOrama](https://fensterblick.yprwyj2r9t.workers.dev/):

- **Wettervorrat** (`wetter/vorrat_ecmwf.py`): lädt zweimal täglich die Vorhersage und legt einen Auszug im Cloudflare-Speicher der Seite ab.

- **Prüfung der Seite** (`pruefung/`): prüft täglich die Live-Seite in einem echten Browser (Playwright: Seite lädt, Flugsuche, Karte, keine Fehler in der Konsole, Schnittstelle gültig) und misst Tempo, Barrierefreiheit und SEO (Lighthouse CI). Vor dem Live-Schalten auf Knopfdruck auch gegen eine Vorschau-Adresse: Actions → „Prüfung der Seite“ → Run workflow → Adresse eintragen. Werkzeuge: Playwright und Lighthouse CI, beide Apache-2.0.

## Quellen und Lizenzen
- ECMWF IFS Open Data, © ECMWF, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Wir verwenden einen veränderten Auszug (Wolken, Wind am Boden und in 250 hPa, Niederschlagsart, Temperatur; Raster 0,25°).
- NOAA GFS (gemeinfrei). Sicht und Wolkenuntergrenze. NOAA unterstützt dieses Projekt nicht und steht nicht dahinter.

Der Code in diesem Repo steht unter der MIT-Lizenz.
