#!/usr/bin/env python3
"""
Einmaliger Test für den Routen-Chat (28.12.2026): alte ECMWF-Vorhersagen des Höhenwinds 250 hPa (u/v).
Gültig 21.12.2026 00 UTC … 24.12.2026 12 UTC alle 6 h (15 Zeiten), je Vorlauf 24/72/120/168 h eine Datei.
Lauf = Gültigkeit − Vorlauf; nur Läufe 00/12 UTC. Fällt das auf 06/18 UTC, nehmen wir den nächstälteren 00/12-UTC-Lauf
(Vorlauf dann 6 h länger). Format wie hoehenwind_archiv.py, dazu: vorlauf_h (gewünscht), schritte_h (tatsächlich je Zeit),
laeufe (Laufzeit je Zeit, Unix-Sekunden UTC). Quelle: ECMWF IFS Open Data über Google Cloud (ecmwf-open-data), CC BY 4.0.
"""
import datetime, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(__file__))
import hoehenwind_archiv as H  # noqa: E402

UTC = datetime.timezone.utc
ZEITEN = [datetime.datetime(2026, 12, 21, tzinfo=UTC) + datetime.timedelta(hours=6 * k) for k in range(15)]
GCS = "https://storage.googleapis.com/ecmwf-open-data"  # offizielle ECMWF-Kopie bei Google Cloud (AWS drosselte am 28.12. mit 503 SlowDown)
QUELLEN = (H.QUELLEN.replace("Schritt 0 der Läufe 00/06/12/18 UTC", "Vorhersagen der Läufe 00/12 UTC")
           .replace("Amazon Web Services (s3://ecmwf-forecasts)", "Google Cloud (ecmwf-open-data)"))


def holen(lauf, schritt):
    url = f"{GCS}/{lauf:%Y%m%d}/{lauf:%H}z/ifs/0p25/oper/{lauf:%Y%m%d%H}0000-{schritt}h-oper-fc"
    idx = H.hole(url + ".index")
    if not idx:
        return None, "Index fehlt"
    import json
    ber = {}
    for z in idx.decode().strip().split("\n"):
        e = json.loads(z)
        if e.get("levtype") == "pl" and str(e.get("levelist")) == "250" and e.get("param") in ("u", "v"):
            ber.setdefault(e["param"], (e["_offset"], e["_offset"] + e["_length"] - 1))
    if set(ber) != {"u", "v"}:
        return None, "u/v 250 hPa nicht im Index"
    erg = {}
    for p, (a, b) in ber.items():
        d = H.hole(url + ".grib2", a, b)
        if not d or len(d) != b - a + 1:
            return None, f"{p} unvollständig"
        erg[p] = H.kodieren(H.feld(d))
    return erg, None


fehler = 0
os.makedirs("ausgabe", exist_ok=True)
for vorlauf in (24, 72, 120, 168):
    n = len(ZEITEN)
    U = np.full((n, 361, 720), H.FEHLT, np.int8); V = U.copy(); da = np.zeros(n, bool)
    laeufe, schritte = [], []
    for i, t in enumerate(ZEITEN):
        lauf = t - datetime.timedelta(hours=vorlauf)
        if lauf.hour not in (0, 12):
            lauf -= datetime.timedelta(hours=6)
        schritt = int((t - lauf).total_seconds() // 3600)
        laeufe.append(int(lauf.timestamp())); schritte.append(schritt)
        erg, f = holen(lauf, schritt)
        if erg:
            U[i], V[i], da[i] = erg["u"], erg["v"], True
        else:
            fehler += 1
        print(f"Vorlauf {vorlauf:3d}: gültig {t:%d.%m. %H} UTC ← Lauf {lauf:%d.%m. %H} UTC +{schritt} h: {f or 'ok'}", flush=True)
    vmax = float(np.max(np.hypot(U.astype(float), V.astype(float))[da])) * H.FAKTOR if da.any() else 0
    print(f"Vorlauf {vorlauf}: {int(da.sum())}/{n} Zeiten, größter Wind {vmax:.0f} kn", flush=True)
    np.savez_compressed(
        f"ausgabe/hoehenwind250_vorlauf{vorlauf:03d}.npz", u=U, v=V,
        zeiten=np.array([int(t.timestamp()) for t in ZEITEN], np.int64),
        zeiten_iso=np.array([f"{t:%Y-%m-%dT%H:%M}Z" for t in ZEITEN]), vorhanden=da,
        breiten=H.BREITEN, laengen=H.LAENGEN, faktor_kn=np.int8(H.FAKTOR), fehlt=np.int8(H.FEHLT),
        vorlauf_h=np.int16(vorlauf), schritte_h=np.array(schritte, np.int16), laeufe=np.array(laeufe, np.int64),
        quellen=np.array(QUELLEN), stand=np.array(datetime.datetime.now(UTC).strftime("%Y-%m-%dT%H:%MZ")))
sys.exit(1 if fehler else 0)
