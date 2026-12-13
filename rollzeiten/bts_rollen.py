#!/usr/bin/env python3
"""
Rollzeiten an US-Flughäfen aus BTS „Reporting Carrier On-Time Performance“ (U.S. Government Works, gemeinfrei).

Was es tut: Lädt einen Monat (ZIP mit CSV), zählt je Flughafen, wie oft jede Rollzeit in Minuten vorkommt.
  start   = TaxiOut  (Off-Block → Abheben)
  landung = TaxiIn   (Aufsetzen → On-Block)
  plan    = DepDelay + TaxiOut (Planabflug → Abheben; = WheelsOff − CRSDepTime ohne Mitternachts-Problem)
Gespeichert werden Häufigkeiten statt Mittelwerte, damit sich Monate exakt zu einem Median zusammenrechnen lassen.

Aufruf: python3 bts_rollen.py 2026 9 --ziel ausgabe/
Ergebnis: ausgabe/bts_rollen_2026_09.json.gz
"""
import argparse, csv, gzip, io, json, os, subprocess, sys, time, zipfile
from collections import defaultdict

URL = "https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{j}_{m}.zip"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jahr", type=int); ap.add_argument("monat", type=int)
    ap.add_argument("--ziel", required=True)
    a = ap.parse_args()
    os.makedirs(a.ziel, exist_ok=True)
    zipdatei = os.path.join(a.ziel, f"bts_{a.jahr}_{a.monat}.zip")
    t0 = time.time()
    r = subprocess.run(["curl", "-sSfL", "--retry", "5", "--retry-delay", "20", "-o", zipdatei, URL.format(j=a.jahr, m=a.monat)])
    if r.returncode != 0:
        print(f"Monat {a.jahr}-{a.monat} nicht verfügbar (curl {r.returncode})"); sys.exit(3)
    h = {k: defaultdict(lambda: defaultdict(int)) for k in ("start", "landung", "plan")}
    n = 0; nicht = 0
    with zipfile.ZipFile(zipdatei) as z:
        name = next(x for x in z.namelist() if x.lower().endswith(".csv"))
        with z.open(name) as f:
            for row in csv.DictReader(io.TextIOWrapper(f, encoding="latin-1")):
                n += 1
                if row["Cancelled"].startswith("1") or row["Diverted"].startswith("1"):
                    nicht += 1; continue
                try:
                    to = int(float(row["TaxiOut"])); ti = int(float(row["TaxiIn"]))
                except ValueError:
                    nicht += 1; continue
                h["start"][row["Origin"]][to] += 1
                h["landung"][row["Dest"]][ti] += 1
                try:
                    h["plan"][row["Origin"]][int(float(row["DepDelay"])) + to] += 1
                except ValueError:
                    pass
    os.remove(zipdatei)
    aus = {"monat": f"{a.jahr}-{a.monat:02d}",
           "quellen": ["U.S. DOT Bureau of Transportation Statistics, Reporting Carrier On-Time Performance (U.S. Government Works, gemeinfrei)"],
           "erklaerung": "je Art und Flughafen (IATA): {Minuten: Anzahl Flüge}; start = TaxiOut, landung = TaxiIn, plan = DepDelay + TaxiOut",
           "fluege": n, "ausgelassen": nicht,
           "haeufigkeiten": {k: {ap: {str(m): c for m, c in sorted(v.items())} for ap, v in d.items()} for k, d in h.items()}}
    ziel = os.path.join(a.ziel, f"bts_rollen_{a.jahr}_{a.monat:02d}.json.gz")
    json.dump(aus, gzip.open(ziel, "wt"))
    print(f"FERTIG {n} Flüge, {nicht} ausgelassen, {len(h['start'])} Startflughäfen, {int(time.time() - t0)} s")


if __name__ == "__main__":
    main()
