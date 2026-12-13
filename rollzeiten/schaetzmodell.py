#!/usr/bin/env python3
"""
Schätzmodell für Flughäfen ohne eigene Messung (kaum Bodenempfang, z. B. Peking, Rom, Doha, Delhi).

Idee: Rollzeiten hängen davon ab, wie voll und wie groß ein Flughafen ist. Das Modell lernt aus allen gemessenen
Flughäfen (BTS + adsb.lol) eine einfache Formel (lineare Regression) mit Merkmalen, die es weltweit gibt:
  - log10(Passagiere pro Jahr)  – Wikidata (CC0)
  - Anzahl offener Bahnen        – OurAirports (gemeinfrei)
  - Ausdehnung (größter Abstand zwischen Bahnenden, km) – OurAirports
  - großer Flughafen ja/nein, USA ja/nein (US-Flughäfen sind im Mittel anders organisiert)
Ehrliche Prüfung: 5-fach-Kreuzvalidierung (jeder Flughafen wird von einem Modell geschätzt, das ihn nicht kannte),
verglichen mit dem bisherigen Pauschalwert (15 / 7 Min.). Nur wenn das Modell besser ist, wird es benutzt.

Aufruf: python3 schaetzmodell.py rollzeiten.json airports.csv runways.csv passagiere.json vergleich.txt
Ergänzt rollzeiten.json (quelle "schätzung") und hängt den Prüfbericht an vergleich.txt an.
"""
import csv, json, math, statistics, sys, zlib
import numpy as np

PAUSCHAL = {"start": 15.0, "landung": 7.0}


def dist_km(a, b):
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((b[0] - a[0]) * 111.2, (b[1] - a[1]) * 111.2 * k)


def main():
    pfad_rz, pfad_ap, pfad_rw, pfad_pax, pfad_vgl = sys.argv[1:6]
    rz = json.load(open(pfad_rz)); fl = rz["flughaefen"]
    pax = json.load(open(pfad_pax))["passagiere"]
    ap = {}
    for r in csv.DictReader(open(pfad_ap, encoding="utf-8")):
        if r["type"] not in ("large_airport", "medium_airport") or r["scheduled_service"] != "yes":
            continue
        code = r["icao_code"] or r["gps_code"] or r["ident"]
        ap[r["ident"]] = {"code": code, "gross": r["type"] == "large_airport", "usa": r["iso_country"] in ("US", "PR", "GU", "VI", "AS", "MP"),
                          "enden": [], "bahnen": 0, "laenge": 0.0}
    for r in csv.DictReader(open(pfad_rw, encoding="utf-8")):
        a = ap.get(r["airport_ident"])
        if not a or r["closed"] == "1":
            continue
        try:
            L = float(r["length_ft"]) * 0.3048
        except ValueError:
            L = 0
        if L < 1200:
            continue
        a["bahnen"] += 1; a["laenge"] = max(a["laenge"], L)
        for e in ("le", "he"):
            try:
                a["enden"].append((float(r[f"{e}_latitude_deg"]), float(r[f"{e}_longitude_deg"])))
            except ValueError:
                pass
    merkmale = {}
    for a in ap.values():
        p = pax.get(a["code"])
        if not p or a["bahnen"] == 0:
            continue
        e = a["enden"]
        ausd = max((dist_km(x, y) for x in e for y in e), default=a["laenge"] / 1000) if len(e) >= 2 else a["laenge"] / 1000
        merkmale[a["code"]] = [1.0, math.log10(max(p[0], 1e4)), min(a["bahnen"], 8), min(ausd, 8.0), float(a["gross"]), float(a["usa"])]

    namen = ["Konstante", "log10 Passagiere", "Bahnen", "Ausdehnung km", "groß", "USA"]
    bericht = ["", "== Schätzmodell für Flughäfen ohne eigene Messung ==",
               f"Merkmale: {', '.join(namen[1:])}. Flughäfen mit Merkmalen: {len(merkmale)}."]
    neu = 0
    for ziel in ("start", "landung"):
        X, y, codes = [], [], []
        for c, v in fl.items():
            if c in merkmale and v.get(ziel) is not None and v.get("quelle") in ("BTS", "adsb.lol"):
                X.append(merkmale[c]); y.append(v[ziel]); codes.append(c)
        X, y = np.array(X), np.array(y)
        if len(y) < 50:
            bericht.append(f"{ziel}: zu wenig Lerndaten ({len(y)})"); continue
        falte = np.array([zlib.crc32(c.encode()) % 5 for c in codes])
        vorh = np.zeros(len(y))
        for k in range(5):
            w, *_ = np.linalg.lstsq(X[falte != k], y[falte != k], rcond=None)
            vorh[falte == k] = X[falte == k] @ w
        fehler_m = np.abs(vorh - y); fehler_p = np.abs(PAUSCHAL[ziel] - y)
        nichtus = X[:, 5] == 0
        def z(f, maske):
            return f"typisch {np.median(f[maske]):.1f} Min., innerhalb ±3 Min. {np.mean(f[maske] <= 3) * 100:.0f} %"
        bericht.append(f"{ziel}: {len(y)} gemessene Flughäfen (davon {nichtus.sum()} außerhalb USA). Kreuzvalidierung:")
        bericht.append(f"   Modell:    alle {z(fehler_m, slice(None))} | außerhalb USA {z(fehler_m, nichtus)}")
        bericht.append(f"   Pauschal:  alle {z(fehler_p, slice(None))} | außerhalb USA {z(fehler_p, nichtus)}")
        w, *_ = np.linalg.lstsq(X, y, rcond=None)
        bericht.append("   Formel: " + ", ".join(f"{n} {g:+.2f}" for n, g in zip(namen, w)))
        besser = np.median(fehler_m[nichtus]) < np.median(fehler_p[nichtus]) and np.median(fehler_m) < np.median(fehler_p)
        if not besser:
            bericht.append("   → Modell NICHT besser als pauschal, wird nicht benutzt."); continue
        bericht.append("   → Modell besser als pauschal, wird für Flughäfen ohne Messung benutzt.")
        lo, hi = float(np.percentile(y, 2)), float(np.percentile(y, 98))
        for c, m in merkmale.items():
            if c in fl and fl[c].get("quelle") in ("BTS", "adsb.lol") and fl[c].get(ziel) is not None:
                continue
            wert = round(min(max(float(np.array(m) @ w), lo), hi), 1)
            e = fl.setdefault(c, {"quelle": "schätzung", "n": 0})
            if e.get("quelle") == "schätzung" or ziel not in e:
                e[ziel] = wert
                if e.get("quelle") != "schätzung":
                    e.setdefault("geschaetzt", []).append(ziel)
                neu += 1
    ges = sum(1 for v in fl.values() if v.get("quelle") == "schätzung")
    bericht.append(f"Geschätzt (quelle „schätzung“, n = 0): {ges} Flughäfen ohne Messung; zusätzlich fehlende Landezeiten an "
                   f"{sum(1 for v in fl.values() if v.get('geschaetzt'))} gemessenen Flughäfen.")
    rz["flughaefen"] = dict(sorted(fl.items()))
    rz["quellen"].append("Schätzmodell für Flughäfen ohne Messung: Merkmale aus Wikidata (CC0, Fluggastaufkommen) und OurAirports")
    rz["format"] += "; quelle „schätzung“ = Schätzmodell (Passagiere, Bahnen, Ausdehnung), keine Messung; „geschaetzt“: Liste geschätzter Felder"
    json.dump(rz, open(pfad_rz, "w"), ensure_ascii=False, indent=1)
    open(pfad_vgl, "a").write("\n".join(bericht) + "\n")
    print("\n".join(bericht))


if __name__ == "__main__":
    main()
