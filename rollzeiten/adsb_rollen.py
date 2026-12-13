#!/usr/bin/env python3
"""
Rollzeiten aus einem adsb.lol-Tagesarchiv (Lizenz ODbL) – für Flughäfen außerhalb der USA.

Was es tut (einfach gesagt):
  Für jedes Flugzeug, das an diesem Tag abhebt oder landet, schauen wir auf die Bodenpunkte davor/danach.
  Start:   „Wann hat es aufgehört zu stehen (Gate bzw. Triebwerkstart nach dem Zurückschieben)?“ bis „Abheben“.
  Landung: „Aufsetzen“ bis „Wann steht es wieder (Parkposition)?“.
  Stehen am Rollhalt kurz vor der Bahn zählt nicht als „Stehen“ (Abstand zur Bahn ≤ 250 m).
  Nur Linienflüge (Rufzeichen aus 3 Buchstaben + Ziffer) und nur lückenlos empfangene Rollwege.

Aufruf:
  python3 adsb_rollen.py 2026-12-10 --oa ordner_mit_airports_und_runways --ziel ausgabe/ [--quelle staging] [--datei -]
Ergebnis: ausgabe/adsb_rollen_2026-12-10.json.gz (ein Eintrag pro Start/Landung, ohne Rufzeichen/Kennzeichen)
"""
import argparse, csv, gzip, json, math, os, re, subprocess, sys, tarfile, time

REPO = "https://github.com/adsblol/globe_history_2026/releases/download"
LINIE = re.compile(r"^[A-Z]{3}\d")

# Regeln (siehe Projektdokument chat-wetter-daten.md)
LUECKE_KETTE = 120      # s: größte erlaubte Lücke zwischen zwei Bodenpunkten im Rollweg
LUECKE_ABHEBEN = 60     # s: letzter Bodenpunkt → erster Luftpunkt (bzw. umgekehrt beim Aufsetzen)
STEHEN_KN = 2.0         # kn: darunter gilt das Flugzeug als stehend
STEHEN_MIN_S = 120      # s: Mindestdauer einer Standphase
BAHN_ABSTAND_M = 250    # m: Standphasen näher an einer Bahnmittellinie zählen nicht (Rollhalt)
PUSHBACK_M = 200        # m: frühere Standphase so nah dran = Gate vor dem Zurückschieben
LANDUNG_STEHEN_S = (120, 300, 600)  # Varianten für „Parkposition erreicht“ (Prüfung gegen BTS)
LUECKE_GATE_S = 1200    # s: Funkloch am Gate darf so lang sein, wenn das Flugzeug davor/danach am Gate steht (Variante c)
ROLL_MS = 8.0           # m/s: übliches Rolltempo (~15 kn), um ein Funkloch zu überbrücken
PUSH_S = 120            # s: Zurückschieben + Triebwerkstart, wenn im Funkloch passiert
PUSHBACK_MAX_S = 600
STEIG_FTMIN = 2500      # ft/min: Steigen nach dem Start (Abheben aus erstem Luftpunkt zurückrechnen, Variante d)
SINK_FTMIN = 750        # ft/min: Sinken im Endanflug (3°-Gleitweg), Aufsetzen aus letztem Luftpunkt (Variante d)
LUFT_MAX_FT = 3000      # ft über Platz: höher gilt der Luftpunkt nicht mehr als „gerade gestartet/kurz vor Landung“
GATE_FLUGHAFEN_M = 3000 # m: Bodenpunkte (Gate) dürfen so weit von einer Bahn entfernt sein    # s: länger als 10 Min. „Zurückschieben + Triebwerkstart“ ist unplausibel → nur Variante a


def dist_m(a, b):
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot((b[0] - a[0]) * 111195.0, (b[1] - a[1]) * 111195.0 * k)


def seg_abstand_m(p, s0, s1):
    """Abstand Punkt → Strecke (Bahnmittellinie), flach gerechnet."""
    k = math.cos(math.radians(s0[0])) * 111195.0
    ax, ay = (s1[1] - s0[1]) * k, (s1[0] - s0[0]) * 111195.0
    px, py = (p[1] - s0[1]) * k, (p[0] - s0[0]) * 111195.0
    L2 = ax * ax + ay * ay
    t = 0 if L2 == 0 else max(0.0, min(1.0, (px * ax + py * ay) / L2))
    return math.hypot(px - t * ax, py - t * ay)


def kurs(a, b):
    la1, la2 = math.radians(a[0]), math.radians(b[0]); dl = math.radians(b[1] - a[1])
    x = math.sin(dl) * math.cos(la2); y = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def lade_oa(ordner):
    """Flughäfen (groß/mittel mit Linienverkehr) mit ihren Bahnen, in einem 1°-Raster."""
    flugh = {}
    for r in csv.DictReader(open(os.path.join(ordner, "airports.csv"), encoding="utf-8")):
        if r["type"] not in ("large_airport", "medium_airport"):
            continue
        if r["scheduled_service"] != "yes" and r["type"] != "large_airport":
            continue
        code = r["icao_code"] or r["gps_code"] or r["ident"]
        try:
            hoehe = float(r["elevation_ft"])
        except ValueError:
            hoehe = None
        flugh[r["ident"]] = {"code": code, "bahnen": [], "hoehe": hoehe}
    for r in csv.DictReader(open(os.path.join(ordner, "runways.csv"), encoding="utf-8")):
        f = flugh.get(r["airport_ident"])
        if not f or r["closed"] == "1":
            continue
        try:
            le = (float(r["le_latitude_deg"]), float(r["le_longitude_deg"]))
            he = (float(r["he_latitude_deg"]), float(r["he_longitude_deg"]))
        except ValueError:
            continue
        k = kurs(le, he)
        f["bahnen"].append((r["le_ident"], r["he_ident"], le, he, k))
    raster = {}
    for f in flugh.values():
        if not f["bahnen"]:
            continue  # ohne Bahnkoordinaten kein Rollhalt-Test möglich
        for b in f["bahnen"]:
            for p in (b[2], b[3]):
                raster.setdefault((math.floor(p[0]), math.floor(p[1])), set()).add(id(f))
        f["_id"] = id(f)
    nach_id = {f["_id"]: f for f in flugh.values() if "_id" in f}
    return {k: [nach_id[i] for i in v] for k, v in raster.items()}, len(nach_id)


def flughafen_an(raster, p, max_m=600):
    """Flughafen, dessen Bahn höchstens max_m vom Punkt entfernt ist (Abheben/Aufsetzen passiert auf der Bahn)."""
    best = None; bd = max_m
    gi, gj = math.floor(p[0]), math.floor(p[1])
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for f in raster.get((gi + di, gj + dj), ()):
                for b in f["bahnen"]:
                    d = seg_abstand_m(p, b[2], b[3])
                    if d < bd:
                        bd = d; best = f
    return best


def bahn_abstand(f, p):
    return min(seg_abstand_m(p, b[2], b[3]) for b in f["bahnen"])


def welche_bahn(f, punkte, start):
    """Bahn aus Kurs beim Startlauf/Ausrollen + Seitenabstand. punkte: schnelle Bodenpunkte nahe Abheben/Aufsetzen."""
    if len(punkte) < 2:
        return None
    a, b = punkte[0], punkte[-1]
    if dist_m(a[1:3], b[1:3]) < 300:
        return None
    k = kurs(a[1:3], b[1:3])
    best = None; bd = 120.0  # m
    for le_id, he_id, le, he, kb in f["bahnen"]:
        for ident, kk in ((le_id, kb), (he_id, (kb + 180) % 360)):
            if abs((k - kk + 180) % 360 - 180) > 20:
                continue
            d = max(seg_abstand_m(a[1:3], le, he), seg_abstand_m(b[1:3], le, he))
            if d < bd:
                bd = d; best = ident
    return best


def gs(p):
    v = p[4] if len(p) > 4 else None
    return v if isinstance(v, (int, float)) else None


def standphasen(kette):
    """Zusammenhängende Läufe stehender Punkte: Liste (i0, i1) in der Kette."""
    out = []; i = 0; n = len(kette)
    while i < n:
        if (gs(kette[i]) or 0) <= STEHEN_KN:
            j = i
            while j + 1 < n and (gs(kette[j + 1]) or 0) <= STEHEN_KN:
                j += 1
            out.append((i, j)); i = j + 1
        else:
            i += 1
    return out


def mittelpunkt(kette, i0, i1):
    pts = kette[i0:i1 + 1]
    return (sum(p[1] for p in pts) / len(pts), sum(p[2] for p in pts) / len(pts))


def rufzeichen_bei(rz, t, max_s=1800):
    best = None; bd = max_s
    for tt, f in rz:
        if abs(tt - t) < bd:
            bd = abs(tt - t); best = f
    return best


def werte_aus(tr, t0, raster, out, stat):
    # absolute Zeit + Rufzeichenliste
    rz = []
    for p in tr:
        if len(p) > 8 and isinstance(p[8], dict) and p[8].get("flight"):
            rz.append((t0 + p[0], p[8]["flight"].strip()))
    n = len(tr)
    for i in range(1, n):
        a, b = tr[i - 1], tr[i]
        ab_boden, b_boden = a[3] == "ground", b[3] == "ground"
        # ---------- Start: Boden → Luft ----------
        if ab_boden and isinstance(b[3], (int, float)):
            stat["abheben"] += 1
            cs = rufzeichen_bei(rz, t0 + b[0])
            if not cs or not LINIE.match(cs):
                stat["s_kein_linienflug"] += 1; continue
            f = flughafen_an(raster, a[1:3], GATE_FLUGHAFEN_M)
            if not f:
                stat["s_kein_flughafen"] += 1; continue
            t_ab = b[0]; geschaetzt = 0
            if b[0] - a[0] > LUECKE_ABHEBEN:
                # Empfang reißt im Startlauf ab: zuletzt schnell auf der Bahn gesehen → Abheben ≈ beim Weiterbeschleunigen
                # mit ~2,5 kn/s auf ~150 kn (höchstens ~50 s später)
                if (gs(a) or 0) >= 30 and bahn_abstand(f, a[1:3]) <= 60 and b[0] - a[0] <= 600:
                    t_ab = a[0] + max(0.0, 150 - gs(a)) / 2.5; geschaetzt = 1; stat["s_abheben_geschaetzt"] += 1
                elif (gs(a) or 0) <= STEHEN_KN and bahn_abstand(f, a[1:3]) > BAHN_ABSTAND_M and b[0] - a[0] <= 3600 \
                        and -500 <= b[3] - (f["hoehe"] or 0) <= LUFT_MAX_FT and dist_m(a[1:3], b[1:3]) <= 25000:
                    # Variante d: am Gate gesehen, Rollen unsichtbar, kurz nach dem Start wieder gesehen
                    t_ab = b[0] - max(0, b[3] - (f["hoehe"] or 0)) / STEIG_FTMIN * 60
                    md = (t_ab - a[0]) / 60
                    if 2 <= md <= 60:
                        out.append({"a": "S", "f": f["code"], "b": None, "m": None, "mb": None, "mc": None, "md": round(md, 2),
                                    "g": 2, "t": int(t0 + t_ab)})
                        stat["s_ok_gate_luft"] += 1
                    else:
                        stat["s_unplausibel"] += 1
                    continue
                else:
                    stat["s_luecke_abheben"] += 1; continue
            j = i - 1
            while j > 0 and tr[j - 1][3] == "ground" and tr[j][0] - tr[j - 1][0] <= LUECKE_KETTE:
                j -= 1
            kette = tr[j:i]
            # Variante c: Funkloch am Gate überbrücken (davor steht es abseits der Bahnen, Lücke ≤ 20 Min.)
            beginn_c = None
            if j > 0 and tr[j - 1][3] == "ground" and tr[j][0] - tr[j - 1][0] <= LUECKE_GATE_S \
                    and (gs(tr[j - 1]) or 0) <= STEHEN_KN and bahn_abstand(f, tr[j - 1][1:3]) > BAHN_ABSTAND_M:
                weg = dist_m(tr[j - 1][1:3], tr[j][1:3])
                beginn_c = max(tr[j - 1][0], tr[j][0] - weg / ROLL_MS - PUSH_S)
            phasen = [(i0, i1) for i0, i1 in standphasen(kette)]
            gute = [(i0, i1) for i0, i1 in phasen
                    if kette[i1][0] - kette[i0][0] >= STEHEN_MIN_S and bahn_abstand(f, mittelpunkt(kette, i0, i1)) > BAHN_ABSTAND_M]
            if not gute:
                if beginn_c is not None and 1 <= (t_ab - beginn_c) / 60 <= 90:
                    schnell = [p for p in kette if (gs(p) or 0) >= 40 and t_ab - p[0] <= 120] + ([b] if not geschaetzt else [])
                    out.append({"a": "S", "f": f["code"], "b": welche_bahn(f, schnell, True), "m": None, "mb": None,
                                "mc": round((t_ab - beginn_c) / 60, 2), "md": None, "g": geschaetzt, "t": int(t0 + t_ab)})
                    stat["s_ok_funkloch"] += 1; continue
                stat["s_kein_stand"] += 1; continue
            p0, p1 = gute[-1]
            pos = mittelpunkt(kette, p0, p1)
            # Variante a: Ende der letzten Standphase (Triebwerkstart / Gate ohne Zurückschieben)
            beginn_a = kette[p1][0]
            # Variante b: davor zurückgehen, solange ≤ 200 m entfernt (Zurückschieben); steht es dort am Anfang
            # (Gate), zählt das Ende dieser Gate-Phase = Beginn des Zurückschiebens (≈ Off-Block)
            k = p0 - 1; beginn_b = None
            while k >= 0 and dist_m(kette[k][1:3], pos) <= PUSHBACK_M:
                if (gs(kette[k]) or 0) <= STEHEN_KN:
                    beginn_b = kette[k][0]; break  # letzter stehender Punkt am Gate
                k -= 1
            if beginn_b is None:
                # Kettenanfang erreicht: Transponder erst beim Zurückschieben an; sonst kam es von weiter weg
                beginn_b = kette[0][0] if k < 0 else beginn_a
            min_a = (t_ab - beginn_a) / 60; min_b = (t_ab - beginn_b) / 60
            if kette[p0][0] - beginn_b > PUSHBACK_MAX_S:
                min_b = None
            if not (1 <= min_a <= 90):
                stat["s_unplausibel"] += 1; continue
            schnell = [p for p in kette if (gs(p) or 0) >= 40 and t_ab - p[0] <= 120] + ([b] if not geschaetzt else [])
            bahn = welche_bahn(f, schnell, True)
            # Variante c = b; liegt vor der Kette ein Funkloch am Gate und fand sich nur eine Standphase nahe der Kettenmitte,
            # bleibt c = b (die Kette enthält schon einen Stand abseits der Bahn)
            mb_ = None if min_b is None else round(min_b, 2)
            # m/mb nur mit gesehenem Abheben (wie bisher), mc auch mit geschätztem Abheben
            out.append({"a": "S", "f": f["code"], "b": bahn, "m": None if geschaetzt else round(min_a, 2),
                        "mb": None if geschaetzt else mb_, "mc": mb_, "md": mb_,
                        "g": geschaetzt, "t": int(t0 + t_ab)})
            stat["s_ok"] += 1
        # ---------- Landung: Luft → Boden ----------
        elif isinstance(a[3], (int, float)) and b_boden:
            stat["aufsetzen"] += 1
            f = flughafen_an(raster, b[1:3], GATE_FLUGHAFEN_M)
            if not f:
                stat["l_kein_flughafen"] += 1; continue
            ueber = a[3] - (f["hoehe"] or 0)   # Höhe über dem Flughafen (barometrisch, grob)
            if b[0] - a[0] > LUECKE_ABHEBEN and (gs(b) or 0) <= STEHEN_KN and bahn_abstand(f, b[1:3]) > BAHN_ABSTAND_M \
                    and b[0] - a[0] <= 3600 and -500 <= ueber <= LUFT_MAX_FT and dist_m(a[1:3], b[1:3]) <= 25000:
                # Variante d: kurz vor der Landung gesehen, Rollen unsichtbar, dann stehend am Gate gesehen
                cs = rufzeichen_bei(rz, t0 + a[0])
                if not cs or not LINIE.match(cs):
                    stat["l_kein_linienflug"] += 1; continue
                t_auf = a[0] + max(0, ueber) / SINK_FTMIN * 60
                md = (b[0] - t_auf) / 60
                if 1 <= md <= 60:
                    out.append({"a": "L", "f": f["code"], "b": None, "m": None, "m300": None, "m600": None, "mc": None,
                                "md": round(md, 2), "t": int(t0 + t_auf), "g": 2})
                    stat["l_ok_gate_luft"] += 1
                else:
                    stat["l_unplausibel"] += 1
                continue
            if ueber >= 1500 or b[0] - a[0] > LUECKE_ABHEBEN:
                stat["l_luecke_aufsetzen"] += 1; continue
            t_auf = b[0]
            if (gs(b) or 0) < 50:
                # Manche Transponder melden „Boden“ erst nach dem Abbremsen: dann zählt der letzte Luftpunkt,
                # wenn er knapp über dem Platz und höchstens 30 s vorher war
                if ueber > 300 or b[0] - a[0] > 30:
                    stat["l_zu_langsam"] += 1; continue
                t_auf = a[0]; stat["l_aufsetzen_geschaetzt"] += 1
            cs = rufzeichen_bei(rz, t0 + b[0])
            if not cs or not LINIE.match(cs):
                stat["l_kein_linienflug"] += 1; continue
            j = i
            while j + 1 < n and tr[j + 1][3] == "ground" and tr[j + 1][0] - tr[j][0] <= LUECKE_KETTE:
                j += 1
            kette = tr[i:j + 1]
            phasen = standphasen(kette)
            werte = {}
            for schwelle in LANDUNG_STEHEN_S:
                for i0, i1 in phasen:
                    if kette[i1][0] - kette[i0][0] >= schwelle and bahn_abstand(f, mittelpunkt(kette, i0, i1)) > BAHN_ABSTAND_M:
                        werte[schwelle] = round((kette[i0][0] - t_auf) / 60, 2); break
            if STEHEN_MIN_S not in werte:
                # Variante c: nach Funkloch (≤ 20 Min.) steht es abseits der Bahnen → Ende ≈ Ankunft mit Rolltempo
                if j + 1 < n and tr[j + 1][3] == "ground" and tr[j + 1][0] - tr[j][0] <= LUECKE_GATE_S \
                        and (gs(tr[j + 1]) or 0) <= STEHEN_KN and bahn_abstand(f, tr[j + 1][1:3]) > BAHN_ABSTAND_M:
                    ende = min(tr[j + 1][0], tr[j][0] + dist_m(tr[j][1:3], tr[j + 1][1:3]) / ROLL_MS)
                    mc = (ende - t_auf) / 60
                    if 0.5 <= mc <= 60:
                        schnell = [b] + [p for p in kette[1:] if (gs(p) or 0) >= 40 and p[0] - b[0] <= 90]
                        out.append({"a": "L", "f": f["code"], "b": welche_bahn(f, schnell, False), "m": None, "m300": None, "m600": None,
                                    "mc": round(mc, 2), "md": None, "t": int(t0 + t_auf), "g": int(t_auf != b[0])})
                        stat["l_ok_funkloch"] += 1; continue
                stat["l_kein_stand"] += 1; continue
            if not (0.5 <= werte[STEHEN_MIN_S] <= 60):
                stat["l_unplausibel"] += 1; continue
            schnell = [b] + [p for p in kette[1:] if (gs(p) or 0) >= 40 and p[0] - b[0] <= 90]
            bahn = welche_bahn(f, schnell, False)
            out.append({"a": "L", "f": f["code"], "b": bahn, "m": werte[STEHEN_MIN_S],
                        "m300": werte.get(300), "m600": werte.get(600), "mc": werte[STEHEN_MIN_S], "md": werte[STEHEN_MIN_S], "t": int(t0 + t_auf), "g": int(t_auf != b[0])})
            stat["l_ok"] += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("datum")
    ap.add_argument("--oa", required=True, help="Ordner mit OurAirports airports.csv und runways.csv")
    ap.add_argument("--ziel", required=True)
    ap.add_argument("--quelle", default="prod", help="prod oder staging")
    ap.add_argument("--datei", help="statt Download: lokale .tar-Datei oder - für stdin")
    ap.add_argument("--max", type=int, default=0, help="nur so viele Flugzeuge (Test)")
    ap.add_argument("--teilweise", action="store_true", help="beschädigtes Archiv bis zur Bruchstelle lesen")
    a = ap.parse_args()
    os.makedirs(a.ziel, exist_ok=True)
    raster, nf = lade_oa(a.oa)
    print(f"{nf} Flughäfen mit Bahnen geladen", flush=True)

    t_s = time.time(); proc = None
    tag = "v" + a.datum.replace("-", ".") + f"-planes-readsb-{a.quelle}-0"
    if a.datei == "-":
        strom = sys.stdin.buffer
    elif a.datei:
        strom = open(a.datei, "rb")
    else:
        roh = os.path.join(a.ziel, "roh_" + a.datum); os.makedirs(roh, exist_ok=True)
        for teil in ("aa", "ab"):
            for versuch in range(6):
                r = subprocess.run(["curl", "-sfL", "-C", "-", "--retry", "5", "-o", f"{roh}/{teil}", f"{REPO}/{tag}/{tag}.tar.{teil}"])
                if r.returncode == 0:
                    break
                print(f"Download {teil}: Versuch {versuch + 1} fehlgeschlagen ({r.returncode})", flush=True); time.sleep(20)
            else:
                print("FEHLER: Download nicht möglich", flush=True); sys.exit(1)
        print(f"Download fertig, {int(time.time() - t_s)} s", flush=True)
        proc = subprocess.Popen(["cat", f"{roh}/aa", f"{roh}/ab"], stdout=subprocess.PIPE, bufsize=1 << 20)
        strom = proc.stdout

    out = []; stat = {k: 0 for k in ("abheben", "aufsetzen", "s_ok", "l_ok")}
    from collections import defaultdict
    stat = defaultdict(int, stat)
    nflz = 0
    tf = tarfile.open(fileobj=strom, mode="r|")
    try:
        for m in tf:
            if not m.isfile() or "trace_full_" not in m.name:
                continue
            raw = tf.extractfile(m).read()
            if b'"ground"' not in raw and raw[:2] != b"\x1f\x8b":
                continue
            try:
                d = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
            except Exception:
                continue
            nflz += 1
            tr = d.get("trace") or []
            if any(p[3] == "ground" for p in tr):
                werte_aus(tr, d.get("timestamp", 0), raster, out, stat)
            if nflz % 20000 == 0:
                print(f"{nflz} Flugzeuge, {stat['s_ok']} Starts, {stat['l_ok']} Landungen, {int(time.time() - t_s)} s", flush=True)
            if a.max and nflz >= a.max:
                break
    except (tarfile.ReadError, EOFError, OSError) as e:
        print(f"FEHLER: Archiv beschädigt ({e}) nach {nflz} Flugzeugen", flush=True)
        if not a.teilweise:
            sys.exit(2)
        stat["teilweise"] = 1; a.max = a.max or 1  # Rest wie bei einem Testlauf behandeln
    if proc:
        proc.stdout.close(); proc.wait()
        if proc.returncode not in (0, None) and not a.max:
            print("FEHLER: Lesen abgebrochen", flush=True); sys.exit(2)
        subprocess.run(["rm", "-rf", os.path.join(a.ziel, "roh_" + a.datum)])
    ziel = os.path.join(a.ziel, f"adsb_rollen_{a.datum}.json.gz")
    json.dump({"tag": a.datum, "archiv": a.quelle,
               "quellen": ["adsb.lol globe_history (ODbL 1.0, https://opendatacommons.org/licenses/odbl/1-0/)",
                           "OurAirports (gemeinfrei)"],
               "erklaerung": "a=S Start (m = Minuten Ende Standphase → Abheben, mb = mit Zurückschieben), "
                             "a=L Landung (m/m300/m600 = Minuten Aufsetzen → erste Standphase ≥120/300/600 s; g=1: Aufsetzen aus letztem Luftpunkt geschätzt); "
                             "f = Flughafen (ICAO), b = Bahn, t = Abheben/Aufsetzen (Unix-Zeit)",
               "statistik": dict(stat), "ereignisse": out}, gzip.open(ziel, "wt"))
    print("FERTIG", nflz, "Flugzeuge", json.dumps(dict(stat)), f"{int(time.time() - t_s)} s", flush=True)


if __name__ == "__main__":
    main()
