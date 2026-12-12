# PlaneOrama – offene Daten-Abläufe

Öffentliche Hilfsabläufe für [PlaneOrama](https://fensterblick.yprwyj2r9t.workers.dev/):

- **Wettervorrat** (`wetter/vorrat_ecmwf.py`): lädt zweimal täglich die Vorhersage und legt einen Auszug im Cloudflare-Speicher der Seite ab.

## Quellen und Lizenzen
- ECMWF IFS Open Data, © ECMWF, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Wir verwenden einen veränderten Auszug (Wolken, Wind, Niederschlagsart; Raster 0,25°).
- NOAA GFS (gemeinfrei). Sicht und Wolkenuntergrenze. NOAA unterstützt dieses Projekt nicht und steht nicht dahinter.

Der Code in diesem Repo steht unter der MIT-Lizenz.
