import csv, sys, collections, json, gzip, tarfile, math
sys.path.insert(0, "rollzeiten")
import adsb_rollen as A
AP = ["LFPG","EDDF","WSSS","ZBAA","LIRF","OTHH","VIDP","RJAA","OMDB","LTFM","RKSI","EHAM","EGLL","LEMD"]
ident = {}
for r in csv.DictReader(open("oa/airports.csv", encoding="utf-8")):
    c = r["icao_code"] or r["gps_code"] or r["ident"]
    if c in AP: ident[r["ident"]] = c; print("AP", c, r["type"], r["scheduled_service"], r["latitude_deg"], r["longitude_deg"], r["elevation_ft"])
for r in csv.DictReader(open("oa/runways.csv", encoding="utf-8")):
    if r["airport_ident"] in ident:
        print("RWY", ident[r["airport_ident"]], r["le_ident"], r["he_ident"], r["closed"], r["le_latitude_deg"], r["le_longitude_deg"], r["he_latitude_deg"], r["he_longitude_deg"])
raster, n = A.lade_oa("oa")
# Diagnose: je Flughafen (nahe Referenzpunkt) Grund des Ausfalls
ref = {}
for r in csv.DictReader(open("oa/airports.csv", encoding="utf-8")):
    c = r["icao_code"] or r["gps_code"] or r["ident"]
    if c in AP: ref[c] = (float(r["latitude_deg"]), float(r["longitude_deg"]))
def naher(p):
    for c, q in ref.items():
        if A.dist_m(p, q) < 6000: return c
st = collections.defaultdict(collections.Counter)
orig = A.flughafen_an
tf = tarfile.open(fileobj=sys.stdin.buffer, mode="r|"); nf = 0; bsp = collections.Counter()
for m in tf:
    if not m.isfile() or "trace_full_" not in m.name: continue
    raw = tf.extractfile(m).read()
    try: d = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    except Exception: continue
    nf += 1; tr = d.get("trace") or []
    for i in range(1, len(tr)):
        a, b = tr[i-1], tr[i]
        if a[3] == "ground" and isinstance(b[3], (int, float)):
            c = naher(a[1:3])
            if not c: continue
            s = collections.Counter(); out = []
            A.werte_aus(tr[max(0, i-400):i+3], 0, raster, out, s)
            k = [x for x in s if x.startswith("s_")]
            st[c]["S:" + ",".join(sorted(k))] += 1
            if c in ("LFPG","EDDF","ZBAA") and bsp[c] < 3 and "s_kein_stand" in k:
                bsp[c] += 1
                j = i - 1
                while j > 0 and tr[j-1][3] == "ground" and tr[j][0]-tr[j-1][0] <= 120: j -= 1
                print("BSP", c, [(int(p[0]-tr[j][0]), A.gs(p), round(A.bahn_abstand(orig(raster,a[1:3]) or {"bahnen":[]}, p[1:3])) if orig(raster,a[1:3]) else None) for p in tr[j:i]][::max(1,(i-j)//40)])
    if nf >= 150000: break
for c in AP: print("STAT", c, dict(st[c].most_common(6)))
