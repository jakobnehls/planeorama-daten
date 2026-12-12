#!/usr/bin/env python3
"""
Höhenkacheln (Relief und 3D-Gelände) für die PlaneOrama-Karte.

Quelle: NOAA NCEI, ETOPO 2022 Global Relief Model, 60 Bogensekunden, Ice Surface (GeoTIFF).
Lizenz: NOAA verzichtet weltweit auf alle Rechte (CC0 1.0). Frei für jede Nutzung, auch kommerziell,
ausgenommen Navigation. Zitiervorschlag: NOAA National Centers for Environmental Information. 2022:
ETOPO 2022 15 Arc-Second Global Relief Model. https://doi.org/10.25921/fd45-gt74

Ausgabe: WebP-Kacheln (verlustfrei) im „Terrarium“-Format (Höhe in Metern = R*256 + G + B/256 − 32768), 512 × 512 Pixel,
Zoomstufen 0–6 im Web-Mercator-Raster ({z}/{x}/{y}.webp). Höhen auf 10 m gerundet (viermal kleinere Dateien,
bei fast 2 km Rasterweite ohne sichtbaren Unterschied). Meer wird auf 0 m gesetzt (die Karte zeigt
kein Meeresbodenrelief). Kacheln, die nur Meer enthalten, werden weggelassen; die Seite liefert dafür
eine flache Ersatzkachel (leer.webp). So bleiben wir weit unter dem Cloudflare-Rahmen von 20.000 Dateien.

Aufruf: python3 hoehe_kacheln.py <etopo.tif> <ausgabeordner> [--maxzoom 6]
"""
import math, os, sys
import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates

GROESSE = 512


def lesen(pfad):
    import rasterio
    with rasterio.open(pfad) as q:
        a = q.read(1).astype(np.float32)
        t = q.transform  # Spalte → Länge: lon = t.c + (col + 0.5) * t.a ; Zeile → Breite: lat = t.f + (row + 0.5) * t.e
        nodata = q.nodata
    if nodata is not None:
        a[a == nodata] = 0
    return a, (t.c, t.a, t.f, t.e)


def terrarium(h):
    """Höhe (m, auf 10 m gerundet) → RGB im Terrarium-Format."""
    v = (np.rint(h / 10) * 10).astype(np.int32) + 32768
    rgb = np.zeros(h.shape + (3,), np.uint8)
    rgb[..., 0] = (v >> 8) & 255
    rgb[..., 1] = v & 255
    return rgb


def kachel(a, geo, z, x, y):
    lon0, dlon, lat0, dlat = geo
    n = 2 ** z
    px = (np.arange(GROESSE) + 0.5) / GROESSE
    # Web Mercator: Pixelmitte → Länge/Breite
    lon = (x + px) / n * 360.0 - 180.0
    my = math.pi * (1 - 2 * (y + px) / n)
    lat = np.degrees(np.arctan(np.sinh(my)))
    col = (lon - lon0) / dlon - 0.5
    row = (lat - lat0) / dlat - 0.5
    R, C = np.meshgrid(row, col, indexing="ij")
    C = np.mod(C, a.shape[1])  # über die Datumsgrenze hinweg
    h = map_coordinates(a, [R, C], order=1, mode="nearest")
    return np.maximum(h, 0)


def main():
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    maxzoom = int(sys.argv[sys.argv.index("--maxzoom") + 1]) if "--maxzoom" in sys.argv else 6
    if "--maxzoom" in sys.argv:
        args.remove(str(maxzoom))
    quelle, ziel = args
    a, geo = lesen(quelle)
    print("Raster", a.shape, "Höhe", float(a.min()), "…", float(a.max()), flush=True)
    gesamt = groesse = 0
    for z in range(maxzoom + 1):
        n = 2 ** z
        zahl = 0
        for x in range(n):
            for y in range(n):
                h = kachel(a, geo, z, x, y)
                if h.max() <= 0:
                    continue  # nur Meer
                d = os.path.join(ziel, str(z), str(x))
                os.makedirs(d, exist_ok=True)
                p = os.path.join(d, f"{y}.webp")
                Image.fromarray(terrarium(h), "RGB").save(p, "WEBP", lossless=True, method=5)
                zahl += 1
                groesse += os.path.getsize(p)
        gesamt += zahl
        print(f"  Zoom {z}: {zahl} von {n * n} Kacheln", flush=True)
    Image.fromarray(terrarium(np.zeros((GROESSE, GROESSE))), "RGB").save(os.path.join(ziel, "leer.webp"), "WEBP", lossless=True, method=5)
    print(f"{gesamt} Kacheln, zusammen {groesse / 1e6:.1f} MB", flush=True)


if __name__ == "__main__":
    main()
