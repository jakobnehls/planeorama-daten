#!/usr/bin/env python3
"""
Passagiere pro Jahr je Flughafen (ICAO) aus Wikidata (CC0) – Merkmal für das Rollzeiten-Schätzmodell.
Eigenschaften: P239 (ICAO-Code), P3872 (Fluggastaufkommen) mit Zeitpunkt P585; es zählt der neueste Wert.
Aufruf: python3 wikidata_passagiere.py AUSGABE.json
"""
import json, sys, time, urllib.parse, urllib.request

UA = "PlaneOrama-Daten/1.0 (https://github.com/jakobnehls/planeorama-daten)"
Q = """
SELECT ?icao ?pax ?zeit WHERE {
  ?flughafen wdt:P239 ?icao ; p:P3872 ?st .
  ?st ps:P3872 ?pax .
  OPTIONAL { ?st pq:P585 ?zeit }
}"""


def main():
    for v in range(5):
        try:
            req = urllib.request.Request("https://query.wikidata.org/sparql",
                                         data=urllib.parse.urlencode({"query": Q}).encode(),
                                         headers={"User-Agent": UA, "Accept": "application/sparql-results+json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                d = json.load(r); break
        except Exception as e:
            print("Wikidata:", e, flush=True); time.sleep(20 * (v + 1))
    else:
        raise SystemExit("Wikidata nicht erreichbar")
    best = {}
    for b in d["results"]["bindings"]:
        icao = b["icao"]["value"].strip().upper()
        try:
            pax = float(b["pax"]["value"])
        except ValueError:
            continue
        zeit = b.get("zeit", {}).get("value", "")
        if pax <= 0 or len(icao) != 4:
            continue
        if icao not in best or zeit > best[icao][1]:
            best[icao] = (pax, zeit)
    json.dump({"quelle": "Wikidata (CC0), P3872 Fluggastaufkommen, neuester Wert",
               "passagiere": {k: [v[0], v[1][:4]] for k, v in sorted(best.items())}}, open(sys.argv[1], "w"))
    print(f"{len(best)} Flughäfen mit Passagierzahl")


if __name__ == "__main__":
    main()
