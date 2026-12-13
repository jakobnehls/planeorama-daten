#!/usr/bin/env python3
"""
Führt BTS (USA) und adsb.lol (übrige Welt) zu rollzeiten.json zusammen und prüft adsb.lol ehrlich gegen BTS.

Aufruf: python3 zusammen.py ROH_ORDNER airports.csv STICHTAG(JJJJ-MM-TT) AUSGABE_ORDNER
  - BTS: die letzten 3 vorhandenen Monate
  - adsb.lol: alle Stichproben-Tage der letzten 90 Tage vor dem Stichtag
Ergebnis: rollzeiten.json und vergleich.txt

Ehrliche Prüfung: An US-Flughäfen gibt es beides. Die US-Flughäfen werden fest in zwei Hälften geteilt
(A/B nach ICAO-Reihenfolge). Die Messvariante von adsb.lol wurde nur mit Hälfte A ausgewählt;
die Abweichung, die wir nennen, stammt aus Hälfte B (nicht zum Einstellen benutzt).
"""
import csv, datetime, glob, gzip, json, os, statistics, sys
from collections import defaultdict

MIN_FLUGHAFEN = 15
MIN_BAHN = 10
MIN_BTS_VERGLEICH = 300
# Gewählte Messvarianten (Auswahl auf Hälfte A, siehe vergleich.txt)
START_FELD = os.environ.get("START_FELD", "md")
LANDUNG_FELD = os.environ.get("LANDUNG_FELD", "md")
VARIANTEN = {"S": ["m", "mb", "mc", "md"], "L": ["m", "m300", "m600", "mc", "md"]}


def median_hist(h):
    """Median aus {Minuten: Anzahl}."""
    items = sorted((int(k), c) for k, c in h.items())
    n = sum(c for _, c in items)
    if n == 0:
        return None, 0
    def wert(pos):
        s = 0
        for k, c in items:
            s += c
            if s > pos:
                return k
    return ((wert((n - 1) // 2) + wert(n // 2)) / 2), n


def r1(x):
    return None if x is None else round(x, 1)


def main():
    roh, airports, stichtag, aus = sys.argv[1:5]
    stich = datetime.date.fromisoformat(stichtag)
    os.makedirs(aus, exist_ok=True)

    iata2icao = {}; land = {}
    for r in csv.DictReader(open(airports, encoding="utf-8")):
        code = r["icao_code"] or r["gps_code"] or r["ident"]
        land[code] = r["iso_country"]
        if r["iata_code"] and r["type"] in ("large_airport", "medium_airport", "small_airport"):
            # große Plätze gewinnen bei doppelten IATA-Codes
            if r["iata_code"] not in iata2icao or r["type"] == "large_airport":
                iata2icao[r["iata_code"]] = code

    # ---------- BTS ----------
    bts_dateien = sorted(glob.glob(os.path.join(roh, "bts_rollen_*.json.gz")))[-3:]
    bts = {k: defaultdict(lambda: defaultdict(int)) for k in ("start", "landung", "plan")}
    bts_monate = []
    for d in bts_dateien:
        j = json.load(gzip.open(d, "rt")); bts_monate.append(j["monat"])
        for art, proap in j["haeufigkeiten"].items():
            for iata, h in proap.items():
                icao = iata2icao.get(iata)
                if not icao:
                    continue
                for m, c in h.items():
                    bts[art][icao][m] += c

    # ---------- adsb.lol ----------
    ereig = defaultdict(lambda: {"S": [], "L": []})
    ereig_v = defaultdict(lambda: {"S": [], "L": []})   # nur Tage in den BTS-Monaten (fairer Vergleich)
    tage = []; tage_v = []; stat_ges = defaultdict(int)
    for d in sorted(glob.glob(os.path.join(roh, "adsb_rollen_*.json.gz"))):
        tag = datetime.date.fromisoformat(os.path.basename(d)[12:22])
        neu = stich - datetime.timedelta(days=90) <= tag <= stich
        vgl = tag.strftime("%Y-%m") in bts_monate
        if not (neu or vgl):
            continue
        j = json.load(gzip.open(d, "rt"))
        if neu:
            tage.append(str(tag))
            for k, v in j.get("statistik", {}).items():
                stat_ges[k] += v
        if vgl:
            tage_v.append(str(tag))
        for e in j["ereignisse"]:
            if neu:
                ereig[e["f"]][e["a"]].append(e)
            if vgl:
                ereig_v[e["f"]][e["a"]].append(e)

    def adsb_median(liste, feld):
        w = [e[feld] for e in liste if e.get(feld) is not None]
        return (statistics.median(w), len(w)) if w else (None, 0)

    # ---------- Ehrliche Prüfung: adsb.lol gegen BTS ----------
    zeilen = []
    us = []
    for icao in sorted(bts["start"]):
        bs, bn = median_hist(bts["start"][icao]); bl, bln = median_hist(bts["landung"].get(icao, {}))
        if bn < MIN_BTS_VERGLEICH:
            continue
        us.append((icao, bs, bn, bl, bln))
    haelfte = {icao: "AB"[i % 2] for i, (icao, *_) in enumerate(us)}
    diffs = defaultdict(list)  # (art, feld, hälfte) → [adsb − BTS]
    zeilen.append(f"{'ICAO':6} H  {'BTS Start':>9} {'adsb m':>7} {'adsb mb':>7} {'adsb mc':>7} {'adsb md':>7} {'n':>5} {'n md':>5} | {'BTS Land':>8} {'m120':>6} {'m300':>6} {'m600':>6} {'mc':>6} {'md':>6} {'n':>5} {'n md':>5}")
    for icao, bs, bn, bl, bln in us:
        e = ereig_v.get(icao)
        if not e:
            continue
        sp = {f: adsb_median(e["S"], f) for f in VARIANTEN["S"]}
        lp = {f: adsb_median(e["L"], f) for f in VARIANTEN["L"]}
        if sp["md"][1] < MIN_FLUGHAFEN and lp["md"][1] < MIN_FLUGHAFEN:
            continue
        h = haelfte[icao]
        for f, (v, n) in sp.items():
            if n >= MIN_FLUGHAFEN:
                diffs[("S", f, h)].append(v - bs)
        for f, (v, n) in lp.items():
            if n >= MIN_FLUGHAFEN and bl is not None:
                diffs[("L", f, h)].append(v - bl)
        fmt = lambda x: f"{x:6.1f}" if x is not None else "     –"
        zeilen.append(f"{icao:6} {h}  {bs:9.1f} {fmt(sp['m'][0]):>7} {fmt(sp['mb'][0]):>7} {fmt(sp['mc'][0]):>7} {fmt(sp['md'][0]):>7} {sp['m'][1]:5d} {sp['md'][1]:5d} | "
                      f"{fmt(bl):>8} {fmt(lp['m'][0])} {fmt(lp['m300'][0])} {fmt(lp['m600'][0])} {fmt(lp['mc'][0])} {fmt(lp['md'][0])} {lp['m'][1]:5d} {lp['md'][1]:5d}")

    # Korrektur für adsb.lol-Flughäfen: systematische Abweichung nur aus Hälfte A gelernt (Hälfte B bleibt Prüfung)
    def med_a(art, feld):
        d = diffs.get((art, feld, "A"), [])
        return -statistics.median(d) if len(d) >= 10 else 0.0
    KORR = {"S": round(med_a("S", START_FELD), 1), "L": round(med_a("L", LANDUNG_FELD), 1)}

    # ---------- Zusammenführen ----------
    fl = {}
    for icao in sorted(set(bts["start"]) | set(ereig)):
        e = ereig.get(icao, {"S": [], "L": []})
        bs, bn = median_hist(bts["start"].get(icao, {}))
        bl, bln = median_hist(bts["landung"].get(icao, {}))
        bp, _ = median_hist(bts["plan"].get(icao, {}))
        as_, an = adsb_median(e["S"], START_FELD)
        al, aln = adsb_median(e["L"], LANDUNG_FELD)
        eintrag = None
        if bn >= MIN_FLUGHAFEN:
            eintrag = {"start": r1(bs), "n": bn, "quelle": "BTS"}
            if bln >= MIN_FLUGHAFEN:
                eintrag.update(landung=r1(bl), n_landung=bln)
            if bp is not None:
                eintrag["plan_bis_abheben"] = r1(bp)
            verschub_s = (bs - as_) if as_ is not None and an >= MIN_FLUGHAFEN else None
            verschub_l = (bl - al) if bl is not None and al is not None and aln >= MIN_FLUGHAFEN else None
        elif an >= MIN_FLUGHAFEN:
            eintrag = {"start": r1(as_ + KORR["S"]), "n": an, "quelle": "adsb.lol"}
            if aln >= MIN_FLUGHAFEN:
                eintrag.update(landung=r1(al + KORR["L"]), n_landung=aln)
            verschub_s, verschub_l = KORR["S"], KORR["L"]
        if not eintrag:
            continue
        # Bahnen (immer aus adsb.lol); an BTS-Flughäfen auf BTS-Niveau verschoben (gleicher Abstand zum Gesamtmedian)
        for art, feld, verschub, name in (("S", START_FELD, verschub_s, "bahnen"), ("L", LANDUNG_FELD, verschub_l, "bahnen_landung")):
            if verschub is None:
                continue
            pro = defaultdict(list)
            for x in e[art]:
                if x.get("b") and x.get(feld) is not None:
                    pro[x["b"]].append(x[feld])
            bah = {b: r1(statistics.median(v) + verschub) for b, v in sorted(pro.items()) if len(v) >= MIN_BAHN}
            if bah:
                eintrag[name] = bah
                eintrag["n_" + name] = {b: len(v) for b, v in sorted(pro.items()) if len(v) >= MIN_BAHN}
        fl[icao] = eintrag

    jetzt = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    ergebnis = {
        "quellen": [
            "USA: U.S. DOT Bureau of Transportation Statistics, Reporting Carrier On-Time Performance "
            f"({', '.join(bts_monate)}; U.S. Government Works, gemeinfrei)",
            f"Übrige Flughäfen und alle Bahnwerte: abgeleitet aus adsb.lol globe_history ({len(tage)} Stichprobentage: "
            f"{', '.join(tage)}), lizenziert unter ODbL 1.0 (https://opendatacommons.org/licenses/odbl/1-0/)",
            "Flughäfen/Bahnen: OurAirports (gemeinfrei)",
        ],
        "lizenz": "Diese Tabelle enthält aus adsb.lol abgeleitete Daten und steht unter der Open Database License (ODbL) 1.0: "
                  "https://opendatacommons.org/licenses/odbl/1-0/ – Quelle: PlaneOrama (planeorama-daten), adsb.lol, BTS, OurAirports.",
        "stand": jetzt,
        "format": "flughaefen[ICAO] = { start: Minuten Off-Block → Abheben (Median), landung: Minuten Aufsetzen → Parkposition (Median), "
                  "n / n_landung: Anzahl Flüge, quelle: BTS oder adsb.lol, bahnen / bahnen_landung: { Bahn: Minuten } (adsb.lol, "
                  "an BTS-Flughäfen auf BTS-Niveau verschoben), plan_bis_abheben: nur BTS, Minuten Planabflug → Abheben (Median, inkl. Verspätung) }",
        "messung_adsb": {"start": START_FELD, "landung": LANDUNG_FELD},
        "korrektur_adsb_min": {"start": KORR["S"], "landung": KORR["L"],
                               "erklaerung": "zu adsb.lol-Werten addiert (systematische Abweichung gegen BTS, gelernt an Hälfte A der US-Flughäfen)"},
        "flughaefen": fl,
    }
    json.dump(ergebnis, open(os.path.join(aus, "rollzeiten.json"), "w"), ensure_ascii=False, indent=1)

    def zusammenfassung(art, f, h, korr=0.0):
        d = [x + korr for x in diffs.get((art, f, h), [])]
        if not d:
            return f"{art} {f:5} Hälfte {h}: keine Flughäfen"
        mae = statistics.median([abs(x) for x in d])
        innerhalb = sum(1 for x in d if abs(x) <= 3) / len(d) * 100
        return (f"{art} {f:5} Hälfte {h}: {len(d):3d} Flughäfen, Abweichung typisch (Median |adsb−BTS|) {mae:4.1f} Min., "
                f"systematisch (Median adsb−BTS) {statistics.median(d):+5.1f} Min., innerhalb ±3 Min.: {innerhalb:3.0f} %")

    kopf = [
        "Ehrliche Prüfung: adsb.lol-Rollzeiten gegen BTS (amtlich gemessen) an US-Flughäfen",
        f"Stand {jetzt}. BTS-Monate: {', '.join(bts_monate)}. Verglichen mit adsb.lol-Tagen aus denselben Monaten: {', '.join(tage_v)}.",
        f"Nur Flughäfen mit BTS n ≥ {MIN_BTS_VERGLEICH} und adsb.lol n ≥ {MIN_FLUGHAFEN}. BTS = alle Flüge der Monate, adsb.lol = 4 Stichprobentage",
        "je Monat; BTS misst Off-Block/On-Block mit Bordsensoren, adsb.lol sieht nur, was empfangen wird (Transponder oft erst beim Zurückschieben an).",
        "",
        "Varianten Start:  m  = Ende der letzten Standphase (z. B. Triebwerkstart) → Abheben",
        "                  mb = wie m, aber inkl. Zurückschieben vom Gate (näher an BTS „Off-Block“)",
        "                  mc = wie mb, zusätzlich mit überbrücktem Funkloch am Gate (Rolltempo 8 m/s + 2 Min.) und",
        "                       geschätztem Abheben, wenn der Empfang im Startlauf abreißt",
        "                  md = wie mb, zusätzlich: am Gate gesehen, Rollen unsichtbar, kurz nach dem Start in der Luft wieder",
        "                       gesehen (Abheben aus Höhe zurückgerechnet, 2.500 ft/min)",
        "Varianten Landung: m / m300 / m600 = Aufsetzen → erste Standphase ≥ 120 / 300 / 600 s abseits der Bahn",
        "                  mc = wie m, zusätzlich mit überbrücktem Funkloch auf dem Weg zur Parkposition",
        "                  md = wie m, zusätzlich: kurz vor der Landung gesehen, dann erst stehend am Gate (Aufsetzen aus Höhe, 750 ft/min)",
        "",
        f"Gewählt (nur mit Hälfte A eingestellt): Start = {START_FELD}, Landung = {LANDUNG_FELD}",
        "",
        f"Korrektur (nur aus Hälfte A gelernt, zu adsb.lol addiert): Start {KORR['S']:+.1f} Min., Landung {KORR['L']:+.1f} Min.",
        "",
        "== ERGEBNIS (Hälfte B, nicht zum Einstellen benutzt) ==",
        "ohne Korrektur:",
        zusammenfassung("S", START_FELD, "B"),
        zusammenfassung("L", LANDUNG_FELD, "B"),
        "mit Korrektur (so steht es in rollzeiten.json):",
        zusammenfassung("S", START_FELD, "B", KORR["S"]),
        zusammenfassung("L", LANDUNG_FELD, "B", KORR["L"]),
        "",
        "== Alle Varianten ==",
    ]
    for art in ("S", "L"):
        for f in VARIANTEN[art]:
            for h in "AB":
                kopf.append(zusammenfassung(art, f, h))
    kopf += ["", f"rollzeiten.json nutzt die adsb.lol-Tage der letzten 90 Tage: {', '.join(tage)}",
             "adsb.lol-Filter (Summe dieser Tage): " + json.dumps(dict(stat_ges), ensure_ascii=False), "",
             f"Ergebnis rollzeiten.json: {len(fl)} Flughäfen, davon BTS {sum(1 for v in fl.values() if v['quelle'] == 'BTS')}, "
             f"adsb.lol {sum(1 for v in fl.values() if v['quelle'] == 'adsb.lol')}; mit Landung {sum(1 for v in fl.values() if 'landung' in v)}; "
             f"mit Startbahnen {sum(1 for v in fl.values() if 'bahnen' in v)}", "", "== Je Flughafen (Minuten, Median) =="]
    open(os.path.join(aus, "vergleich.txt"), "w").write("\n".join(kopf + zeilen) + "\n")
    print("\n".join(kopf[:22]))


if __name__ == "__main__":
    main()
