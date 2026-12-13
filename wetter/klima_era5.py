#!/usr/bin/env python3
"""
Typisches Wetter (Klima-Bewölkung) aus ERA5 – für Flüge, für die es noch keine Vorhersage gibt.

Quelle: ERA5 (Hersbach et al. 2020, doi:10.1002/qj.3803), © ECMWF, Copernicus Climate Change Service,
abgerufen über Google Cloud (ARCO-ERA5, Bucket gcp-public-data-arco-era5, ohne Konto), CC BY 4.0,
verändert (Mittelwerte und Häufigkeiten 2016–2025).

Stichprobe: 2016–2025, jeder 3. Tag, 8 Uhrzeiten (00, 03 … 21 UTC). Raster 1° (Zellmitte auf ganzen Graden,
Wert = Mittel über die 1°-Box aus 0,25°-Punkten; Wolkenuntergrenze am Mittelpunkt).

Je Zelle × Monat (12) × Uhrzeit (8) sechs Bytes:
  0 tcc      mittlere Gesamtbewölkung in %
  1 lcc      mittlere tiefe Bewölkung in %
  2 mcc      mittlere mittelhohe Bewölkung in %
  3 klar     Anteil der Stunden mit Gesamtbewölkung < 25 % (in %)
  4 klar_tm  Anteil der Stunden mit tief+mittel < 25 % (in %); tief+mittel = 1 − (1 − lcc)(1 − mcc)
  5 cbh      Median der Wolkenuntergrenze (über Grund) in 100-m-Schritten über die Stunden mit Wolken;
             255 = in über der Hälfte der Stunden keine Wolkenuntergrenze (≈ wolkenlos)

Aufrufe:
  python3 klima_era5.py probe                 → misst Größe und Tempo an wenigen Zeitpunkten
  python3 klima_era5.py monat 7 --ziel aus     → aus/klima_07.npz  (uint8 [Feld 6][Uhrzeit 8][180][360])
  python3 klima_era5.py kacheln ORDNER --ziel aus   → 12 Monate zusammen, 288 gzip-Kacheln + Meta (JSON-Liste für KV)
  python3 klima_era5.py hochladen aus --teil 1|2     → Kacheln in Cloudflare KV (Teil 2 schreibt auch klima:meta)
"""
import argparse, base64, datetime, gzip, json, os, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np

ZARR = "gs://gcp-public-data-arco-era5/ar/full_37-1h-0p25deg-chunk-1.zarr-v3"
VARS = {"tcc": "total_cloud_cover", "lcc": "low_cloud_cover", "mcc": "medium_cloud_cover", "cbh": "cloud_base_height"}
JAHRE = (2016, 2025)
UHRZEITEN = list(range(0, 24, 3))
FELDER = ["tcc", "lcc", "mcc", "klar", "klar_tm", "cbh"]
KACHEL = 15
QUELLE = ("Typisches Wetter berechnet aus ERA5 (Hersbach et al. 2020, doi:10.1002/qj.3803), © ECMWF, Copernicus Climate "
          "Change Service, abgerufen über Google Cloud (ARCO-ERA5), CC BY 4.0, verändert (Mittelwerte und Häufigkeiten 2016–2025).")
LIZENZ = "https://creativecommons.org/licenses/by/4.0/"
# Wolkenuntergrenze: Klassen (Untergrenze in m), feiner in Bodennähe
CBH_KANTEN = np.array(list(range(0, 3000, 100)) + list(range(3000, 8000, 250)) + list(range(8000, 13001, 500)), np.float32)


def termine(monat=None):
    """Alle Stichproben-Zeitpunkte (jeder 3. Tag ab 1.1.2016, 8 Uhrzeiten)."""
    d = datetime.date(JAHRE[0], 1, 1); ende = datetime.date(JAHRE[1], 12, 31); out = []
    while d <= ende:
        if monat is None or d.month == monat:
            for h in UHRZEITEN:
                out.append((datetime.datetime(d.year, d.month, d.day, h), UHRZEITEN.index(h)))
        d += datetime.timedelta(days=3)
    return out


def oeffnen():
    import xarray as xr
    ds = xr.open_zarr(ZARR, storage_options={"token": "anon"}, chunks=None, consolidated=None)
    return ds


def netz_bytes():
    try:
        return sum(int(z.split()[1]) for z in open("/proc/net/dev").read().splitlines()[2:] if ":" in z and "lo:" not in z)
    except Exception:
        return 0


# Box-Mittel 0,25° → 1° (Gewichte ½,1,1,1,½ je Richtung), Zellmitten auf ganzen Graden
_W = np.array([0.5, 1, 1, 1, 0.5], np.float32)
_LAT = np.arange(-90, 90)            # 180 Zeilen Süd → Nord
_LON = np.arange(-180, 180)          # 360 Spalten West → Ost
_R = np.clip((90 - _LAT)[:, None] * 4 + np.arange(-2, 3)[None, :], 0, 720)       # ERA5-Zeilen (90 → −90)
_C = (((_LON + 360) % 360)[:, None] * 4 + np.arange(-2, 3)[None, :]) % 1440      # ERA5-Spalten (0 → 359,75)


def box(x):
    """x: [721][1440] ERA5 → [180][360] Box-Mittel (NaN werden ignoriert)."""
    ok = ~np.isnan(x); xv = np.where(ok, x, 0).astype(np.float32)
    s = (xv[_R] * _W[None, :, None]).sum(1); g = (ok[_R] * _W[None, :, None]).sum(1)
    s = (s[:, _C] * _W[None, None, :]).sum(2); g = (g[:, _C] * _W[None, None, :]).sum(2)
    with np.errstate(invalid="ignore", divide="ignore"):
        return s / g


def mitte(x):
    return x[(90 - _LAT) * 4][:, ((_LON + 360) % 360) * 4]


def lade_zeitpunkt(ds, t):
    out = {}
    for k, v in VARS.items():
        for versuch in range(5):
            try:
                out[k] = np.asarray(ds[v].sel(time=np.datetime64(t)).values, np.float32); break
            except Exception as e:
                if versuch == 4:
                    raise
                print(f"  {t} {v}: {e!r}, neuer Versuch", flush=True); time.sleep(5 * (versuch + 1))
    return out


def probe(a):
    t0 = time.time(); ds = oeffnen()
    print(f"Datensatz geöffnet in {time.time() - t0:.1f} s; Zeit {str(ds.time.values[0])[:13]} … {str(ds.time.values[-1])[:13]}")
    for k, v in VARS.items():
        x = ds[v]
        print(f"  {k}: {v} {x.dims} {x.shape} {x.dtype} Chunks {x.encoding.get('chunks') or x.encoding.get('preferred_chunks')} "
              f"Einheit {x.attrs.get('units')} Kompr. {x.encoding.get('compressors') or x.encoding.get('compressor')}")
    alle = termine(); print(f"Stichprobe gesamt: {len(alle)} Zeitpunkte × {len(VARS)} Variablen = {len(alle) * len(VARS)} Abrufe")
    proben = alle[::len(alle) // 24][:24]
    for threads in (1, 8, 16):
        n0, t1 = netz_bytes(), time.time()
        with ThreadPoolExecutor(threads) as ex:
            erg = list(ex.map(lambda tt: lade_zeitpunkt(ds, tt[0]), proben[:max(4, threads)]))
        dt = time.time() - t1; mb = (netz_bytes() - n0) / 1e6; n = len(erg)
        print(f"Threads {threads:2d}: {n} Zeitpunkte in {dt:.1f} s, {mb:.0f} MB → {mb / n:.1f} MB/Zeitpunkt, "
              f"{dt / n:.2f} s/Zeitpunkt, {mb / dt:.0f} MB/s")
        letzte = (mb / n, dt / n, threads)
    x = erg[0]
    print("Beispielwerte (Mittel über Erde): " + ", ".join(f"{k} {np.nanmean(v):.3f} max {np.nanmax(v):.0f}" for k, v in x.items()))
    print("NaN-Anteil cbh: %.2f" % np.isnan(x["cbh"]).mean())
    t1 = time.time(); [box(x["tcc"]) for _ in range(5)]; print(f"Box-Mittel: {(time.time() - t1) / 5 * 1000:.0f} ms je Feld")
    mbz, sz, th = letzte; ges = len(alle)
    print(f"HOCHRECHNUNG: {ges * mbz / 1e3:.0f} GB gesamt; bei 12 parallelen Läufen (je Monat, {th} Threads) ca. "
          f"{ges / 12 * sz / 60:.0f} Min. je Lauf")


def monat(a):
    m = a.monat; ds = oeffnen(); tt = termine(m)
    print(f"Monat {m}: {len(tt)} Zeitpunkte", flush=True)
    H, Y, X = 8, 180, 360; nb = len(CBH_KANTEN)
    S = {k: np.zeros((H, Y, X), np.float64) for k in ("tcc", "lcc", "mcc", "klar", "klar_tm")}
    N = np.zeros(H, np.int32)
    hist = np.zeros((H, Y, X, nb), np.uint16); ohne = np.zeros((H, Y, X), np.uint16)
    t0 = time.time(); n0 = netz_bytes(); fertig = 0
    def arbeit(t):
        return t[1], lade_zeitpunkt(ds, t[0])
    def gestaffelt(ex):
        # in Paketen abrufen, damit nie mehr als 2 × threads Zeitpunkte (je ~21 MB) im Speicher liegen
        for i in range(0, len(tt), a.threads * 2):
            yield from ex.map(arbeit, tt[i:i + a.threads * 2])
    with ThreadPoolExecutor(a.threads) as ex:
        for slot, x in gestaffelt(ex):
            if np.isnan(x["tcc"]).mean() > 0.5:
                print("  Zeitpunkt ohne Daten übersprungen", flush=True); continue
            tm = 1 - (1 - x["lcc"]) * (1 - x["mcc"])
            tcc_b, lcc_b, mcc_b, tm_b = box(x["tcc"]), box(x["lcc"]), box(x["mcc"]), box(tm)
            S["tcc"][slot] += tcc_b; S["lcc"][slot] += lcc_b; S["mcc"][slot] += mcc_b
            S["klar"][slot] += tcc_b < 0.25; S["klar_tm"][slot] += tm_b < 0.25
            c = mitte(x["cbh"]); keine = np.isnan(c)
            ohne[slot] += keine
            k = np.clip(np.searchsorted(CBH_KANTEN, np.where(keine, 0, c), side="right") - 1, 0, nb - 1)
            yy, xx = np.nonzero(~keine)
            np.add.at(hist[slot], (yy, xx, k[yy, xx]), 1)
            N[slot] += 1; fertig += 1
            if fertig % 50 == 0:
                dt = time.time() - t0
                print(f"  {fertig}/{len(tt)} in {dt:.0f} s, {(netz_bytes() - n0) / 1e9:.1f} GB, "
                      f"Rest ca. {dt / fertig * (len(tt) - fertig) / 60:.0f} Min.", flush=True)
    B = np.zeros((6, H, Y, X), np.uint8)
    for i, k in enumerate(("tcc", "lcc", "mcc", "klar", "klar_tm")):
        B[i] = np.clip(np.rint(S[k] / N[:, None, None] * 100), 0, 100)
    # Median Wolkenuntergrenze über Stunden mit Wolken; 255 wenn über die Hälfte ohne Untergrenze
    mitte_kl = np.append((CBH_KANTEN[:-1] + CBH_KANTEN[1:]) / 2, CBH_KANTEN[-1] + 250)
    kum = np.cumsum(hist, axis=3); mit = kum[..., -1]
    idx = np.argmax(kum >= ((mit + 1) // 2)[..., None], axis=3)
    med = np.clip(np.rint(mitte_kl[idx] / 100), 0, 250)
    B[5] = np.where((ohne > N[:, None, None] / 2) | (mit == 0), 255, med).astype(np.uint8)
    os.makedirs(a.ziel, exist_ok=True)
    np.savez_compressed(os.path.join(a.ziel, f"klima_{m:02d}.npz"), daten=B, n=N, felder=np.array(FELDER))
    print(f"FERTIG Monat {m}: {fertig} Zeitpunkte, {(netz_bytes() - n0) / 1e9:.1f} GB, {(time.time() - t0) / 60:.1f} Min.; "
          f"Mittel tcc {B[0].mean():.0f} %, klar {B[3].mean():.0f} %, klar_tm {B[4].mean():.0f} %, cbh=255 {np.mean(B[5] == 255) * 100:.0f} %")


def kacheln(a):
    teile = [np.load(os.path.join(a.ordner, f"klima_{m:02d}.npz"))["daten"] for m in range(1, 13)]
    A = np.concatenate(teile, axis=1)  # [Feld 6][Monat*8+Uhrzeit 96][180][360]
    os.makedirs(a.ziel, exist_ok=True)
    np.savez_compressed(os.path.join(a.ziel, "klima_era5_1grad.npz"), daten=A, felder=np.array(FELDER),
                        quelle=np.array(QUELLE), lizenz=np.array(LIZENZ))
    eintraege = []; ges = 0
    for la in range(-90, 90, KACHEL):
        for lo in range(-180, 180, KACHEL):
            j0, i0 = la + 90, lo + 180
            T = np.ascontiguousarray(A[:, :, j0:j0 + KACHEL, i0:i0 + KACHEL])
            z = gzip.compress(T.tobytes(), 9); ges += len(z)
            eintraege.append({"key": f"klima:{la}:{lo}", "value": base64.b64encode(z).decode(), "base64": True})
    meta = {"res": 1, "kachel": KACHEL, "nx": KACHEL, "ny": KACHEL, "felder": FELDER,
            "zeiten": "Index = (Monat − 1) × 8 + Uhrzeit/3; Uhrzeit in UTC 0, 3 … 21",
            "monate": 12, "uhrzeiten_utc": UHRZEITEN, "zellmitte": "ganze Grade; Kachel klima:{la0}:{lo0} enthält Breiten la0 … la0+14, Längen lo0 … lo0+14",
            "layout": "gzip(Bytes [Feld][Zeit][Zeile Süd→Nord][Spalte West→Ost])", "zeitraum": f"{JAHRE[0]}–{JAHRE[1]}",
            "stichprobe": "jeder 3. Tag, 8 Uhrzeiten", "quelle": QUELLE, "lizenz": LIZENZ,
            "erstellt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")}
    json.dump({"eintraege": eintraege, "meta": meta}, open(os.path.join(a.ziel, "klima_kv.json"), "w"))
    print(f"{len(eintraege)} Kacheln, zusammen {ges / 1e6:.1f} MB gzip (größte {max(len(e['value']) for e in eintraege) * 3 / 4 / 1e3:.0f} KB)")


def hochladen(a):
    sys.path.insert(0, os.path.dirname(__file__))
    from vorrat_ecmwf import token_holen
    d = json.load(open(os.path.join(a.ordner, "klima_kv.json")))
    e = d["eintraege"]; haelfte = len(e) // 2
    teil = e[:haelfte] if a.teil == 1 else e[haelfte:]
    konto, ns = os.environ["CF_ACCOUNT_ID"].strip(), os.environ["KV_NAMESPACE"].strip(); token = token_holen()
    url = f"https://api.cloudflare.com/client/v4/accounts/{konto}/storage/kv/namespaces/{ns}/bulk"
    def senden(p):
        req = urllib.request.Request(url, data=json.dumps(p).encode(), method="PUT",
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        for v in range(4):
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    if json.loads(r.read()).get("success"):
                        return
            except urllib.error.HTTPError as ex:
                print(f"Fehler {ex.code}: {ex.read()[:300]!r}", flush=True)
            time.sleep(5 * (v + 1))
        raise SystemExit("Hochladen fehlgeschlagen")
    for i in range(0, len(teil), 40):
        senden(teil[i:i + 40])
    print(f"Teil {a.teil}: {len(teil)} Kacheln hochgeladen", flush=True)
    if a.teil == 2:
        senden([{"key": "klima:meta", "value": json.dumps(d["meta"], ensure_ascii=False)}])
        print("klima:meta geschrieben", flush=True)


def main():
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe")
    p = sub.add_parser("monat"); p.add_argument("monat", type=int); p.add_argument("--ziel", default="aus"); p.add_argument("--threads", type=int, default=16)
    p = sub.add_parser("kacheln"); p.add_argument("ordner"); p.add_argument("--ziel", default="aus")
    p = sub.add_parser("hochladen"); p.add_argument("ordner"); p.add_argument("--teil", type=int, choices=(1, 2), required=True)
    a = ap.parse_args()
    {"probe": probe, "monat": monat, "kacheln": kacheln, "hochladen": hochladen}[a.cmd](a)


if __name__ == "__main__":
    main()
