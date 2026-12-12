"""Bekanntheit der Städte aus Wikidata holen (Lizenz CC0, keine Pflichten).

Bekanntheit = in wie vielen Wikipedia-Sprachen es einen Artikel gibt (Wikidata „sitelinks“).
Die Städte kommen aus Natural Earth (gemeinfrei), die dort schon die Wikidata-Nummer mitbringt.
Läuft einmal im Monat als GitHub Action im öffentlichen Repo planeorama-daten (.github/workflows/wikidata.yml).
Das Ergebnis landet im Zweig „wikidata“ (wikidata_staedte.json). Von dort holt das private Repo die Datei nach
data/wikidata_staedte.json (siehe README).
Aufruf: python3 wikidata/bekanntheit.py [AUSGABEDATEI]   (Standard: wikidata_staedte.json)
"""
import json, sys, time, urllib.request, urllib.parse

NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_populated_places.geojson"
AUSGABE = sys.argv[1] if len(sys.argv) > 1 else "wikidata_staedte.json"
UA = "PlaneOrama/0.1 (https://github.com/jakobnehls/planeorama-daten; Abruf einmal im Monat)"


def hole(url, daten=None):
    req = urllib.request.Request(url, data=daten, headers={"User-Agent": UA, "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


ne = json.loads(hole(NE))
qids = sorted({f["properties"].get("WIKIDATAID") for f in ne["features"]} - {None, ""})
print(len(qids), "Wikidata-Nummern")
erg = {}
for i in range(0, len(qids), 300):
    teil = " ".join("wd:" + q for q in qids[i:i + 300])
    q = (f"SELECT ?s ?n ?de WHERE {{ VALUES ?s {{ {teil} }} ?s wikibase:sitelinks ?n . "
         f"OPTIONAL {{ ?s rdfs:label ?de FILTER(LANG(?de)='de') }} }}")
    for versuch in range(4):
        try:
            d = json.loads(hole("https://query.wikidata.org/sparql", urllib.parse.urlencode({"query": q}).encode()))
            break
        except Exception as e:
            print("Fehler, neuer Versuch:", e)
            time.sleep(20)
    else:
        sys.exit("Wikidata nicht erreichbar")
    for b in d["results"]["bindings"]:
        qid = b["s"]["value"].rsplit("/", 1)[1]
        erg[qid] = {"sprachen": int(b["n"]["value"]), "name_de": b.get("de", {}).get("value")}
    time.sleep(2)

json.dump({"quellen": "Wikidata (CC0), Abruf " + time.strftime("%Y-%m-%d") + "; Auswahl der Orte: Natural Earth (gemeinfrei)",
           "staedte": erg}, open(AUSGABE, "w"), ensure_ascii=False, separators=(",", ":"))
print(len(erg), "Städte gespeichert")
