#!/usr/bin/env python3
"""
Höhenwind-Archiv 250 hPa (ca. 10 km Höhe) für das Lernen der Flugkorridore (Routen-Chat).

Quelle: ECMWF IFS Open Data © ECMWF, CC BY 4.0, abgerufen über den AWS-Spiegel (s3://ecmwf-forecasts).
Wir nehmen von jedem Lauf (00, 06, 12, 18 UTC) den Schritt 0 („Ist-Zustand“), Wind u/v in 250 hPa,
und dünnen das 0,25°-Raster auf 0,5° aus (jeder zweite Rasterpunkt, nicht gemittelt).

Eine Datei pro Monat (.npz, mit numpy.load ohne allow_pickle lesbar):
  u, v        int8 [Zeit, Breite, Länge]  Wind in Schritten von faktor_kn Knoten: kn = Wert × faktor_kn,
              Wert fehlt = -128. u = nach Osten, v = nach Norden.
  zeiten      int64 [Zeit]  Gültigkeitszeit in Sekunden seit 1970-01-01 UTC
  zeiten_iso  str   [Zeit]  dieselbe Zeit als Text, z. B. 2026-09-01T06:00Z
  vorhanden   bool  [Zeit]  False, wenn diese Zeit (noch) nicht geholt werden konnte
  breiten     float32 [361] 90 … -90 (Nord → Süd), laengen float32 [720] -180 … 179,5
  faktor_kn   2, fehlt -128, quellen (Text), stand (Text)

Aufruf:
  python3 hoehenwind_archiv.py MONAT AUSGABE.npz [--alt ALT.npz]   (MONAT = JJJJ-MM)
Vorhandene Zeiten aus --alt werden übernommen, nur fehlende werden geholt. Schreibt die Ausgabe nur,
wenn etwas Neues dazugekommen ist; Rückgabe 0 = neu geschrieben, 3 = nichts Neues, 1 = Fehler.
"""
import concurrent.futures, datetime, json, os, random, sys, time, urllib.error, urllib.request
import numpy as np

EC = "https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com"
BEGINN = datetime.datetime(2026, 9, 1, tzinfo=datetime.timezone.utc)  # Beginn der adsb.lol-Spuren
FAKTOR = 2
FEHLT = -128
QUELLEN = ("ECMWF IFS Open Data, © European Centre for Medium-Range Weather Forecasts (ECMWF), accessed via "
           "Amazon Web Services (s3://ecmwf-forecasts). Licensed under CC BY 4.0 "
           "(https://creativecommons.org/licenses/by/4.0/). Verändert: nur Wind u/v 250 hPa, Schritt 0 der Läufe "
           "00/06/12/18 UTC, Raster auf 0,5° ausgedünnt, in Knoten auf 2-kn-Schritte gerundet.")
KN = 1.943844
BREITEN = np.linspace(90, -90, 361).astype(np.float32)
LAENGEN = (np.arange(720) * 0.5 - 180).astype(np.float32)


def hole(url, a=None, b=None, versuche=8):
    """AWS antwortet bei vielen Abrufen zeitweise mit 503 („langsamer bitte“) → mit wachsenden Pausen neu versuchen."""
    for v in range(versuche):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "PlaneOrama-Hoehenwind/1.0"})
            if a is not None:
                req.add_header("Range", f"bytes={a}-{b}")
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return None
        except Exception:
            pass
        time.sleep(min(60, 2 ** v * 2) + random.random() * 3)
    return None


def lauf_url(t):
    # Alle vier Läufe (auch 06/18 UTC) liegen auf AWS unter „oper“ (geprüft 13.12.2026; Daten ab 18.1.2023)
    return f"{EC}/{t:%Y%m%d}/{t:%H}z/ifs/0p25/oper/{t:%Y%m%d%H}0000-0h-oper-fc"


def feld(daten):
    """GRIB2-Nachricht → float32 [361, 720] in Knoten, Nord → Süd, Länge ab -180°, 0,5°."""
    import eccodes
    gid = eccodes.codes_new_from_message(daten)
    try:
        ni, nj = eccodes.codes_get(gid, "Ni"), eccodes.codes_get(gid, "Nj")
        la0 = eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")
        lo0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
        di = eccodes.codes_get(gid, "iDirectionIncrementInDegrees")
        miss = eccodes.codes_get(gid, "missingValue")
        w = eccodes.codes_get_values(gid).reshape(nj, ni).astype(np.float32)
    finally:
        eccodes.codes_release(gid)
    if ni != 1440 or nj != 721 or abs(di - 0.25) > 1e-6:
        raise ValueError(f"Unerwartetes Raster: Ni={ni} Nj={nj} di={di}")
    w = np.where(w == miss, np.nan, w)
    if la0 < 0:
        w = w[::-1]                                          # jetzt Nord → Süd (90 … -90)
    w = np.roll(w, int(round(((lo0 + 180) % 360) / 0.25)), axis=1)   # Spalte 0 = -180°
    return w[::2, ::2] * KN


def kodieren(kn):
    q = np.clip(np.rint(kn / FAKTOR), -127, 127)
    return np.where(np.isnan(q), FEHLT, q).astype(np.int8)


def zeit_holen(t):
    url = lauf_url(t)
    idx = hole(url + ".index")
    if not idx:
        return t, None, "Index fehlt"
    ber = {}
    for z in idx.decode().strip().split("\n"):
        e = json.loads(z)
        if e.get("levtype") == "pl" and str(e.get("levelist")) == "250" and e.get("param") in ("u", "v"):
            ber.setdefault(e["param"], (e["_offset"], e["_offset"] + e["_length"] - 1))
    if set(ber) != {"u", "v"}:
        return t, None, "u/v 250 hPa nicht im Index"
    erg = {}
    for p, (a, b) in ber.items():
        d = hole(url + ".grib2", a, b)
        if not d or len(d) != b - a + 1:
            return t, None, f"{p}: Download unvollständig"
        try:
            erg[p] = kodieren(feld(d))
        except Exception as e:
            return t, None, f"{p}: {e}"
    return t, erg, None


def main():
    args, opt, rest = [], {}, sys.argv[1:]
    while rest:
        a = rest.pop(0)
        if a.startswith("--"):
            opt[a] = rest.pop(0) if rest else ""
        else:
            args.append(a)
    if len(args) != 2:
        sys.exit(__doc__)
    jahr, mon = map(int, args[0].split("-"))
    anfang = datetime.datetime(jahr, mon, 1, tzinfo=datetime.timezone.utc)
    ende = (anfang + datetime.timedelta(days=32)).replace(day=1)
    # Neueste Zeit: Läufe erscheinen auf AWS mit ca. 6–8 h Verzug
    grenze = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=7)
    zeiten = []
    t = max(anfang, BEGINN)
    while t < ende and t <= grenze:
        zeiten.append(t)
        t += datetime.timedelta(hours=6)
    if not zeiten:
        print("Keine Zeiten in diesem Monat."); return 3
    n = len(zeiten)
    U = np.full((n, 361, 720), FEHLT, np.int8)
    V = np.full((n, 361, 720), FEHLT, np.int8)
    da = np.zeros(n, bool)
    sek = np.array([int(z.timestamp()) for z in zeiten], np.int64)

    alt = opt.get("--alt")
    if alt and os.path.exists(alt):
        A = np.load(alt)
        pos = {int(s): i for i, s in enumerate(A["zeiten"])}
        for i, s in enumerate(sek):
            j = pos.get(int(s))
            if j is not None and A["vorhanden"][j]:
                U[i], V[i], da[i] = A["u"][j], A["v"][j], True
        print(f"Aus altem Archiv übernommen: {int(da.sum())} Zeiten")

    fehlend = [z for i, z in enumerate(zeiten) if not da[i]]
    print(f"{args[0]}: {n} Zeiten, davon {len(fehlend)} zu holen", flush=True)
    neu = 0
    index = {z: i for i, z in enumerate(zeiten)}
    probleme = []
    with concurrent.futures.ThreadPoolExecutor(2) as ex:
        nochmal = []
        for t, erg, fehler in ex.map(zeit_holen, fehlend):
            if erg:
                i = index[t]
                U[i], V[i], da[i] = erg["u"], erg["v"], True
                neu += 1
            else:
                nochmal.append(t)
    if nochmal:   # zweiter Durchgang, einzeln und nach einer Pause
        print(f"{len(nochmal)} Zeiten im ersten Durchgang fehlgeschlagen, zweiter Durchgang …", flush=True)
        time.sleep(30)
        for t in nochmal:
            t, erg, fehler = zeit_holen(t)
            if erg:
                i = index[t]
                U[i], V[i], da[i] = erg["u"], erg["v"], True
                neu += 1
            else:
                probleme.append(f"{t:%Y-%m-%dT%H}Z {fehler}")
    for p in probleme[:20]:
        print("  fehlt:", p)
    if len(probleme) > 20:
        print(f"  … und {len(probleme) - 20} weitere")
    print(f"Neu geholt: {neu}, insgesamt vorhanden: {int(da.sum())} von {n}", flush=True)

    # Plausibel? Strahlstrom: irgendwo deutlich über 100 kn, nirgends Unsinn
    if da.any():
        letzte = int(np.flatnonzero(da)[-1])
        vmax = float(np.nanmax(np.hypot(U[letzte].astype(float), V[letzte].astype(float)))) * FAKTOR
        print(f"Größte Windgeschwindigkeit {zeiten[letzte]:%Y-%m-%dT%H}Z: {vmax:.0f} kn")
        if not 60 <= vmax <= 360:
            print("Unplausibel – nichts gespeichert"); return 1
    if neu == 0:
        return 3
    np.savez_compressed(
        args[1], u=U, v=V, zeiten=sek,
        zeiten_iso=np.array([f"{z:%Y-%m-%dT%H:%M}Z" for z in zeiten]), vorhanden=da,
        breiten=BREITEN, laengen=LAENGEN, faktor_kn=np.int8(FAKTOR), fehlt=np.int8(FEHLT),
        quellen=np.array(QUELLEN), stand=np.array(datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")))
    print(f"Geschrieben: {args[1]} ({os.path.getsize(args[1]) / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
