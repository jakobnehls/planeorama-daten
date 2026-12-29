#!/usr/bin/env python3
"""
Wettervorrat für die Seite, Version 2: ECMWF-IFS-Vorhersage im 0,25°-Raster (doppelt so fein wie GFS 0,5°),
bis 144 h alle 3 Stunden, danach bis 204 h alle 6 Stunden (gut 7 Tage voraus), in Kacheln (15° × 15°) in den Cloudflare-Speicher WETTER (Workers KV).

Quellen und Lizenzen (geprüft 07.12.2026):
  - ECMWF IFS Open Data, © ECMWF, CC BY 4.0 – kommerzielle Nutzung und Weitergabe erlaubt, Quellenangabe Pflicht.
    Abgerufen über das ECMWF-Portal data.ecmwf.int (nur eine Verbindung gleichzeitig, weit unter der Grenze von
    500–2000), ersatzweise über die AWS-Kopie (s3://ecmwf-forecasts; antwortete im Test oft mit 503). Felder: Wolken tief/mittel/hoch (lcc/mcc/hcc), Wind 10 m (10u/10v),
    Niederschlagsart (ptype) und -stärke (tprate), Temperatur 2 m (2t), Höhenwind 250 hPa (u/v, ca. 10–11 km Höhe), Gewitterenergie (mucape).
  - NOAA GFS 0,25° (CC0 / gemeinfrei, Quellenangabe erbeten): nur Sicht (VIS) und Wolkenuntergrenze
    (HGT cloud ceiling minus Geländehöhe), weil ECMWF Open Data beides nicht enthält.

Kachelformat genau wie bei vorrat_gfs.py (der Worker liest beide gleich), nur anderer Schlüssel-Anfang „ec:“:
Felder je Punkt und Zeitschritt, je 1 Byte:
  0 Wolken tief %   1 Wolken mittel %   2 Wolken hoch %   (255 = fehlt)
  3 Wind u 10 m (kn, +128)   4 Wind v 10 m (kn, +128)
  5 Sicht (100 m, höchstens 25 km; 255 = fehlt)
  6 Wolkenuntergrenze über Grund (100 m; 254 = keine Wolkendecke, 255 = fehlt/unsicher)
  7 Niederschlagsart (Bits: 1 Regen, 2 Schnee, 4 gefrierender Regen)
  8 Temperatur 2 m (°C + 100; 255 = fehlt)   (neu 12.12.2026, hinten angehängt: alte Felder behalten ihre Nummer)
  9 Höhenwind u 250 hPa  10 Höhenwind v 250 hPa   (neu 12.12.2026, für die Korridor-Wahl nach Rückenwind)
    je in 2-Knoten-Schritten: Wert = round(kn / 2) + 128, also −254 … +254 kn; 0 = fehlt.
    (Strahlströme erreichen über 200 kn, deshalb gröber als der Bodenwind.)
  11 Gewitterenergie „cape“ = ECMWF mucape (most unstable CAPE) in Schritten von 20 J/kg: J/kg = Wert × 20
     (0 … 5.080 J/kg, darüber abgeschnitten); 255 = fehlt.   (neu 24.12.2026, hinten angehängt)
Kachel = gzip( Bytes [Feld][Zeitschritt][Zeile Süd→Nord][Spalte West→Ost] ).

Vorsicht bei der Wolkenuntergrenze: Sie stammt aus einem anderen Modell (GFS). Passt sie nicht zu den
ECMWF-Wolken (z. B. ECMWF meldet dichte tiefe Wolken, GFS eine Untergrenze in 4 km Höhe), wird sie als
„unsicher“ (255) gespeichert. Die Seite rechnet dann ohne Untergrenze, also vorsichtiger.

Kachelgröße 15°: 288 Kacheln je Lauf. Bei 2 Läufen am Tag 576 Schreibzugriffe (kostenloser Rahmen: 1.000/Tag).

Umgebung: CF_API_TOKEN, CF_ACCOUNT_ID (GitHub Secrets), KV_NAMESPACE.
Aufruf: python3 vorrat_ecmwf.py [--trocken]   (--trocken: nichts hochladen, nur Größen und Stichproben ausgeben)
"""
import base64, datetime, gzip, json, os, re, sys, time, urllib.error, urllib.request
import numpy as np

KN = 1.943844
SCHRITTE_KURZ = list(range(0, 145, 3))   # 0–144 h im 3-Stunden-Takt aus dem neuesten Lauf (00/06/12/18 UTC)
# Dahinter 150–204 h im 6-Stunden-Takt. Diese Zeiten gibt es nur in den Läufen 00 und 12 UTC (die reichen bis 360 h).
# Ist der neueste Lauf 06/18 UTC, kommen sie aus dem 6 Stunden älteren 00/12-UTC-Lauf (gleiche Gültigkeitszeiten).
# So reicht der Vorrat auch kurz vor dem nächsten Lauf noch gut 7 Tage voraus (neu 25.12.2026, vorher 144 h).
SCHRITTE_LANG = list(range(150, 205, 6))
SCHRITTE = SCHRITTE_KURZ + SCHRITTE_LANG
RES = 0.25
KACHEL = 15
NX = NY = int(KACHEL / RES)
FELDER = ["low", "mid", "high", "u", "v", "vis", "ceil", "art", "t2", "u250", "v250", "cape"]
EC_PORTAL = "https://data.ecmwf.int/forecasts"
EC = "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
QUELLE = ("ECMWF IFS Open Data © ECMWF, CC BY 4.0 (Wolken, Wind, Höhenwind 250 hPa, Niederschlagsart, Temperatur, CAPE); "
          "NOAA GFS, CC0 (Sicht, Wolkenuntergrenze); verändert (Auszug, Raster 0,25°)")


LETZTER_FEHLER = {}


def hole(url, a=None, b=None, versuche=5):
    for v in range(versuche):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PlaneOrama-Wetter/1.0"})
            if a is not None:
                req.add_header("Range", f"bytes={a}-{'' if b is None else b}")
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            LETZTER_FEHLER["x"] = f"HTTP {e.code}"
            if e.code in (403, 404):
                return None
            time.sleep(3 * (v + 1))
        except Exception as e:
            LETZTER_FEHLER["x"] = type(e).__name__
            time.sleep(3 * (v + 1))
    return None



def ec_url(lauf, s):
    return f"{EC_PORTAL}/{lauf:%Y%m%d}/{lauf:%H}z/ifs/0p25/oper/{lauf:%Y%m%d%H}0000-{s}h-oper-fc"


def gfs_url(lauf, s):
    return f"{GFS}/gfs.{lauf:%Y%m%d}/{lauf:%H}/atmos/gfs.t{lauf:%H}z.pgrb2.0p25.f{s:03d}"


def letzter_lauf(url_fn, letzter_schritt):
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    for h in range(0, 60, 6):
        t = jetzt - datetime.timedelta(hours=h)
        lauf = t.replace(hour=t.hour // 6 * 6, minute=0, second=0, microsecond=0)
        endung = ".index" if url_fn is ec_url else ".idx"
        if hole(url_fn(lauf, letzter_schritt) + endung):
            return lauf
    return None


def grib_feld(daten):
    """GRIB2-Nachricht → Raster [Süd→Nord][Spalte 0 = −180°], 0,25°, 720 Zeilen (−90 … 89,75)."""
    import eccodes
    gid = eccodes.codes_new_from_message(daten)
    try:
        ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        la0 = eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")
        lo0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
        di = eccodes.codes_get(gid, "iDirectionIncrementInDegrees")
        miss = eccodes.codes_get(gid, "missingValue")
        v = eccodes.codes_get_values(gid).reshape(nj, ni).astype(np.float32)
    finally:
        eccodes.codes_release(gid)
    if abs(di - RES) > 1e-6 or ni != 1440:
        raise SystemExit(f"Unerwartetes Raster: Ni={ni} Nj={nj} di={di}")
    v = np.where(v == miss, np.nan, v)
    if la0 > 0:
        v = v[::-1]
    v = np.roll(v, int(round(((lo0 + 180) % 360) / RES)), axis=-1)
    return v[:720]


def ec_schritt(lauf, s):
    url = ec_url(lauf, s)
    idx = hole(url + ".index")
    if not idx:
        # Ersatzweg: dieselben Daten direkt bei ECMWF (gleiche Lizenz), nur eine Verbindung gleichzeitig
        print(f"    Portal-Index +{s} h fehlt ({LETZTER_FEHLER.get('x')}), versuche AWS-Kopie", flush=True)
        url = url.replace(EC_PORTAL, EC)
        idx = hole(url + ".index", versuche=2)
    if not idx:
        print(f"    auch AWS: {LETZTER_FEHLER.get('x')}", flush=True)
        return None
    ber = {}
    for z in idx.decode().strip().split("\n"):
        e = json.loads(z)
        if e.get("levtype") == "pl" and str(e.get("levelist")) == "250" and e.get("param") in ("u", "v"):
            name = e["param"] + "250"
            if name not in ber:
                ber[name] = (e["_offset"], e["_offset"] + e["_length"] - 1)
            continue
        if e.get("levtype") != "sfc":
            continue
        name = {"lcc": "low", "mcc": "mid", "hcc": "high", "10u": "u", "10v": "v", "ptype": "ptype", "tprate": "rate", "2t": "t2", "mucape": "cape"}.get(e.get("param"))
        if name and name not in ber:
            ber[name] = (e["_offset"], e["_offset"] + e["_length"] - 1)
    F = {}
    for name, (a, b) in ber.items():
        d = hole(url + ".grib2", a, b)
        if not d or len(d) != b - a + 1:
            print(f"    +{s} h {name}: {LETZTER_FEHLER.get('x')} / {len(d) if d else 0} von {b - a + 1} Bytes, versuche andere Quelle", flush=True)
            anders = url.replace(EC_PORTAL, EC) if url.startswith(EC_PORTAL) else url.replace(EC, EC_PORTAL)
            d = hole(anders + ".grib2", a, b, versuche=3)
        if d and len(d) == b - a + 1:
            F[name] = grib_feld(d)
        else:
            print(f"    +{s} h {name}: auch andere Quelle fehlgeschlagen ({LETZTER_FEHLER.get('x')})", flush=True)
    return F


GFS_GESUCHT = {("VIS", "surface"): "vis", ("HGT", "cloud ceiling"): "ceil", ("HGT", "surface"): "sfc"}


def gfs_schritt(lauf, s):
    url = gfs_url(lauf, s)
    idx = hole(url + ".idx")
    if not idx:
        return {}
    zeilen = idx.decode().strip().split("\n")
    ber = {}
    for i, z in enumerate(zeilen):
        t = z.split(":")
        name = GFS_GESUCHT.get((t[3], t[4]))
        if name and name not in ber:
            ende = int(zeilen[i + 1].split(":")[1]) - 1 if i + 1 < len(zeilen) else None
            ber[name] = (int(t[1]), ende)
    F = {}
    for name, (a, b) in ber.items():
        d = hole(url, a, b)
        if d:
            F[name] = grib_feld(d)
    return F


def kodieren(E, G, sfc):
    form = (720, 1440)
    leer = np.full(form, np.nan, np.float32)
    def pct(x):
        if np.nanmax(x) <= 1.01:          # ECMWF liefert Anteile 0 … 1
            x = x * 100
        return np.where(np.isnan(x), 255, np.clip(np.rint(x), 0, 100)).astype(np.uint8)
    def wind(x):
        return np.where(np.isnan(x), 128, np.clip(np.rint(x * KN), -127, 127) + 128).astype(np.uint8)
    out = {k: pct(E.get(k, leer)) for k in ("low", "mid", "high")}
    out["u"], out["v"] = wind(E.get("u", leer)), wind(E.get("v", leer))
    vis = G.get("vis", leer)
    out["vis"] = np.where(np.isnan(vis), 255, np.clip(np.rint(vis / 100), 0, 250)).astype(np.uint8)
    ceil = G.get("ceil", leer)
    agl = ceil - (sfc if sfc is not None else 0)
    c = np.where(np.isnan(ceil) | (ceil > 15000), 254, np.clip(np.rint(agl / 100), 0, 253)).astype(np.uint8)
    if "ceil" not in G or sfc is None:
        c[:] = 255
    # Abgleich mit den ECMWF-Wolken: dichte tiefe Wolken liegen unter ca. 2 km, dichte mittlere unter ca. 7 km.
    # Meldet GFS eine höhere (oder gar keine) Untergrenze, ist sie unsicher → 255.
    hm = np.where(c >= 254, 1e9, c.astype(np.float64) * 100)
    widerspruch = ((out["low"] != 255) & (out["low"] >= 50) & (hm > 2500)) | \
                  ((out["mid"] != 255) & (out["mid"] >= 50) & (hm > 7500))
    c[widerspruch] = 255
    out["ceil"] = c
    art = np.zeros(form, np.uint8)
    p = np.nan_to_num(E.get("ptype", leer), nan=0).astype(int)
    # ECMWF setzt die Niederschlagsart schon bei Spuren von Niederschlag. Erst ab 0,1 mm/h zählt es als Regen/Schnee.
    if "rate" in E:
        p = np.where(np.nan_to_num(E["rate"], nan=0) * 3600 >= 0.1, p, 0)
    art |= np.isin(p, [1, 7]).astype(np.uint8) * 1            # Regen, Regen/Schnee gemischt
    art |= np.isin(p, [5, 6, 7, 8]).astype(np.uint8) * 2      # Schnee, nasser Schnee, Mischung, Eiskörner
    art |= np.isin(p, [3, 12]).astype(np.uint8) * 4           # gefrierender Regen / Niesel
    out["art"] = art
    # Temperatur in 2 m Höhe: ECMWF liefert Kelvin. Gespeichert als ganze °C + 100 (also −100 … +150 °C), 255 = fehlt.
    t = E.get("t2", leer) - 273.15
    out["t2"] = np.where(np.isnan(t), 255, np.clip(np.rint(t) + 100, 0, 250)).astype(np.uint8)
    # Höhenwind 250 hPa (m/s → kn), in 2-Knoten-Schritten, damit auch starke Strahlströme passen. 0 = fehlt.
    for k in ("u250", "v250"):
        x = E.get(k, leer)
        out[k] = np.where(np.isnan(x), 0, np.clip(np.rint(x * KN / 2), -127, 127) + 128).astype(np.uint8)
    # Gewitterenergie: mucape (most unstable CAPE, J/kg) in Schritten von 20 J/kg (0 … 5.080 J/kg), 255 = fehlt.
    x = E.get("cape", leer)
    out["cape"] = np.where(np.isnan(x), 255, np.clip(np.rint(np.maximum(x, 0) / 20), 0, 254)).astype(np.uint8)
    return out, int(widerspruch.sum())


def stichprobe(A, lauf, schritte):
    orte = {"Frankfurt": (50.03, 8.57), "London": (51.47, -0.45), "Keflavik": (63.98, -22.6), "Singapur": (1.36, 103.99)}
    for name, (la, lo) in orte.items():
        j, i = int(round((la + 90) / RES)), int(round((lo + 180) / RES))
        z = []
        for s in (0, 2, 4, len(schritte) - 1):
            w = A[:, s, j, i]
            z.append(f"+{schritte[s]}h tief {w[0]} mittel {w[1]} hoch {w[2]} Wind {int(w[3]) - 128}/{int(w[4]) - 128} "
                     f"Sicht {w[5]} Basis {w[6]} Art {w[7]} Höhenwind {(int(w[9]) - 128) * 2}/{(int(w[10]) - 128) * 2} kn "
                     f"CAPE {'fehlt' if w[11] == 255 else str(int(w[11]) * 20) + ' J/kg'}")
        print(f"  {name}: " + " | ".join(z), flush=True)


def token_holen():
    token = os.environ["CF_API_TOKEN"].strip()
    if "Bearer" in token:
        token = token.split("Bearer", 1)[1].strip().split()[0].strip('"\'')
        print("Token aus eingefügtem Text herausgelöst", flush=True)
    elif re.search(r"\s", token):
        teile = [t for t in re.split(r"\s+", token) if re.fullmatch(r"[A-Za-z0-9_\-]{30,}", t)]
        if teile:
            token = max(teile, key=len)
            print("Token aus mehrteiligem Text herausgelöst", flush=True)
    return token


def hochladen(eintraege, meta_eintrag):
    konto, ns = os.environ["CF_ACCOUNT_ID"].strip(), os.environ["KV_NAMESPACE"].strip()
    token = token_holen()
    url = f"https://api.cloudflare.com/client/v4/accounts/{konto}/storage/kv/namespaces/{ns}/bulk"
    def senden(p):
        req = urllib.request.Request(url, data=json.dumps(p).encode(), method="PUT",
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        for v in range(4):
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    antwort = json.loads(r.read())
                if antwort.get("success"):
                    return
                fehler = antwort.get("errors")
            except urllib.error.HTTPError as e:
                fehler = f"{e.code}: {e.read().decode()[:300]}"
            time.sleep(5 * (v + 1))
        raise SystemExit(f"Hochladen fehlgeschlagen: {fehler}")
    paket, groesse = [], 0
    for e in eintraege:
        paket.append(e); groesse += len(e["value"])
        if groesse > 20e6 or len(paket) >= 50:
            senden(paket); paket, groesse = [], 0
    if paket:
        senden(paket)
    senden([meta_eintrag])        # Meta zuletzt
    print("hochgeladen", flush=True)


def schluessel_pruefen():
    """Vor dem langen Herunterladen prüfen, ob Konto, Speicher und Schlüssel zusammenpassen."""
    konto = os.environ.get("CF_ACCOUNT_ID", "").strip()
    ns = os.environ.get("KV_NAMESPACE", "").strip()
    if not os.environ.get("CF_API_TOKEN", "").strip():
        raise SystemExit("Secret CF_API_TOKEN fehlt oder ist leer (GitHub: Settings → Secrets → Actions)")
    if not konto:
        raise SystemExit("Secret CF_ACCOUNT_ID fehlt oder ist leer")
    url = f"https://api.cloudflare.com/client/v4/accounts/{konto}/storage/kv/namespaces/{ns}/keys?limit=10"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token_holen()}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            ok = json.load(r).get("success")
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Cloudflare lehnt den Schlüssel ab ({e.code}): {e.read()[:300]!r}")
    if not ok:
        raise SystemExit("Cloudflare-Prüfung fehlgeschlagen")
    print("Cloudflare-Schlüssel geprüft: Zugriff auf den Wetterspeicher klappt", flush=True)


# ===== Höhenwind als kleine Weltkarten für die Routen-Auswahl (übernommen aus fensterblick, Zweig routen/datenbank-neu,
# werkzeuge/hoehenwind_kompakt.py, 29.12.2026) =====
# Schlüssel h250:<Gültigkeitszeit in Stunden seit 1970, UTC, durch 6 teilbar>, Wert unkomprimiert 129.600 Bytes:
# Bytes [Feld u, v][Zeile −90 … +89][Spalte −180 … +179] im 1°-Raster, Byte = round(kn / 2) + 128, 0 = fehlt.
# 35 Schreibzugriffe je Lauf (70 am Tag). Der Speicher löscht alte Karten selbst (expiration_ttl).
def hoehenwind_kompakt(u, v, schritte, lauf_s):
    """u, v: uint8 [Schritt][720 Zeilen ab −90°][1440 Spalten ab −180°], 0,25°. lauf_s: Startzeit des Laufs (Sekunden)."""
    aus = []
    for i, h in enumerate(schritte):
        stunde = lauf_s // 3600 + h
        if stunde % 6:
            continue
        if (u[i][::4, ::4] == 0).any() or (v[i][::4, ::4] == 0).any():
            print(f"  Höhenwind +{h} h unvollständig: Karte nicht geschrieben, die ältere bleibt", flush=True)
            continue
        roh = u[i][::4, ::4].tobytes() + v[i][::4, ::4].tobytes()
        assert len(roh) == 129600
        aus.append({"key": f"h250:{stunde}", "value": base64.b64encode(roh).decode(), "base64": True,
                    "expiration_ttl": (h + 48) * 3600})
    return aus


def h250_pruefen(eintraege):
    """Nach dem Hochladen: liegen die h250-Karten im Speicher und haben sie 129.600 Bytes? (3 Lesezugriffe)"""
    konto, ns = os.environ["CF_ACCOUNT_ID"].strip(), os.environ["KV_NAMESPACE"].strip()
    basis = f"https://api.cloudflare.com/client/v4/accounts/{konto}/storage/kv/namespaces/{ns}"
    kopf = {"Authorization": f"Bearer {token_holen()}"}
    geschrieben = [e["key"] for e in eintraege if e["key"].startswith("h250:")]
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{basis}/keys?prefix=h250:&limit=1000", headers=kopf), timeout=60) as r:
            da = {k["name"] for k in json.load(r).get("result", [])}
        fehlen = [k for k in geschrieben if k not in da]
        print(f"h250-Prüfung: {len(da)} Schlüssel h250:… im Speicher, von {len(geschrieben)} geschriebenen fehlen {len(fehlen)}",
              flush=True)
        for k in (geschrieben[:1] + geschrieben[-1:]):
            with urllib.request.urlopen(urllib.request.Request(f"{basis}/values/{k}", headers=kopf), timeout=60) as r:
                n = len(r.read())
            print(f"  {k}: {n} Bytes {'(richtig)' if n == 129600 else '(FALSCH, erwartet 129600)'}", flush=True)
    except Exception as e:          # Prüfung darf den Vorrat nicht kaputtmachen
        print(f"h250-Prüfung nicht möglich: {type(e).__name__}: {str(e)[:200]}", flush=True)


def main():
    trocken = "--trocken" in sys.argv
    if not trocken:
        schluessel_pruefen()
    ec = letzter_lauf(ec_url, SCHRITTE_KURZ[-1])
    if not ec:
        raise SystemExit("Kein vollständiger ECMWF-Lauf gefunden")
    gfs = letzter_lauf(gfs_url, 120)
    # Lauf für 150–204 h: der neueste 00/12-UTC-Lauf, der 204 h (+ Versatz) schon hat
    lang = None
    for zurueck in (0, 6, 12, 18):
        kand = ec - datetime.timedelta(hours=zurueck)
        if kand.hour in (0, 12) and hole(ec_url(kand, SCHRITTE_LANG[-1] + zurueck) + ".index"):
            lang = kand
            break
    print("ECMWF-Lauf", ec.isoformat(), "| für 150–204 h:", lang.isoformat() if lang else "keiner (Vorrat nur bis 144 h)",
          "| GFS-Lauf (Sicht/Untergrenze)", gfs.isoformat() if gfs else "keiner", flush=True)
    schritte = SCHRITTE_KURZ + (SCHRITTE_LANG if lang else [])
    stapel = {k: [] for k in FELDER}
    sfc, zweifel = None, 0
    gfs_cache = {}
    for s in list(schritte):
        if s > SCHRITTE_KURZ[-1]:
            versatz = int((ec - lang).total_seconds() // 3600)
            E = ec_schritt(lang, s + versatz)
            if not E or not all(k in E for k in ("low", "mid", "high", "u", "v")):
                # Lieber ein kürzerer Vorrat als halbe Werte: die langen Schritte ganz weglassen
                print(f"  +{s} h (Lauf {lang:%d.%m. %H} UTC, +{s + versatz} h) unvollständig: {sorted(E or {})} → Vorrat nur bis "
                      f"{SCHRITTE_KURZ[-1]} h", flush=True)
                schritte = [x for x in schritte if x <= SCHRITTE_KURZ[-1]]
                for k in FELDER:
                    del stapel[k][len(schritte):]
                lang = None
                break
        else:
            E = ec_schritt(ec, s)
        if not E or not all(k in E for k in ("low", "mid", "high", "u", "v")):
            raise SystemExit(f"ECMWF-Schritt {s} unvollständig: {sorted(E or {})}")
        G = {}
        if gfs:
            t = ec + datetime.timedelta(hours=s)
            sg = max(0, int((t - gfs).total_seconds() // 3600))
            sg = sg // 3 * 3
            if sg not in gfs_cache:
                gfs_cache[sg] = gfs_schritt(gfs, sg)
            G = gfs_cache[sg]
            if "sfc" in G:
                sfc = G["sfc"]
        K, w = kodieren(E, G, sfc)
        zweifel += w
        for k in FELDER:
            stapel[k].append(K[k])
        print(f"  +{s:3d} h: ECMWF {sorted(E)} GFS {sorted(G)}", flush=True)
    print(f"Wolkenuntergrenze als unsicher markiert: {zweifel / len(schritte) / (720 * 1440) * 100:.1f} % der Punkte", flush=True)
    A = np.stack([np.stack(stapel[k]) for k in FELDER])     # [Feld][Schritt][720][1440]
    del stapel
    stichprobe(A, ec, schritte)
    ic = FELDER.index("cape")
    fehlt = float((A[ic] == 255).mean()) * 100
    print(f"CAPE: fehlt bei {fehlt:.1f} % der Werte, größter Wert {int(A[ic][A[ic] != 255].max(initial=0)) * 20} J/kg", flush=True)
    eintraege, gesamt = [], 0
    for la in range(-90, 90, KACHEL):
        for lo in range(-180, 180, KACHEL):
            j0, i0 = int((la + 90) / RES), int((lo + 180) / RES)
            T = np.ascontiguousarray(A[:, :, j0:j0 + NY, i0:i0 + NX])
            z = gzip.compress(T.tobytes(), 6)
            gesamt += len(z)
            eintraege.append({"key": f"ec:{la}:{lo}", "value": base64.b64encode(z).decode(), "base64": True})
    meta = {"lauf": ec.strftime("%Y-%m-%dT%H:%MZ"), "lauf_gfs": gfs.strftime("%Y-%m-%dT%H:%MZ") if gfs else None,
            "t0": int(ec.timestamp() * 1000), "schritte_h": schritte,
            "lauf_lang": lang.strftime("%Y-%m-%dT%H:%MZ") if lang else None, "res": RES, "kachel": KACHEL,
            "nx": NX, "ny": NY, "felder": FELDER, "quelle": QUELLE}
    print(f"{len(eintraege) + 1} Einträge, zusammen {gesamt / 1e6:.1f} MB (größte Kachel "
          f"{max(len(e['value']) for e in eintraege) * 3 / 4 / 1e6:.2f} MB)", flush=True)
    eintraege += hoehenwind_kompakt(A[FELDER.index("u250")], A[FELDER.index("v250")], schritte, int(ec.timestamp()))
    h = [e for e in eintraege if e["key"].startswith("h250:")]
    print(f"Höhenwind-Karten: {len(h)} Einträge h250:… ({h[0]['key'] if h else '–'} … {h[-1]['key'] if h else '–'}), "
          f"zusammen {len(eintraege) + 1} Schreibzugriffe", flush=True)
    if trocken:
        return
    hochladen(eintraege, {"key": "ec:meta", "value": json.dumps(meta)})
    h250_pruefen(eintraege)


if __name__ == "__main__":
    main()
