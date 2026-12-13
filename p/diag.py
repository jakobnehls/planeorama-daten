import csv, sys, collections, json, gzip, tarfile
sys.path.insert(0, "rollzeiten")
import adsb_rollen as A
AP = ["LFPG","EDDF","LTFM","RKSI","LEMD","EGLL","OMDB","EHAM"]
raster, n = A.lade_oa("oa")
H = collections.defaultdict(collections.Counter); G = collections.defaultdict(collections.Counter); D = collections.defaultdict(collections.Counter)
tf = tarfile.open(fileobj=sys.stdin.buffer, mode="r|"); nf = 0
for m in tf:
    if not m.isfile() or "trace_full_" not in m.name: continue
    raw = tf.extractfile(m).read()
    try: d = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    except Exception: continue
    nf += 1; tr = d.get("trace") or []
    for i in range(1, len(tr)):
        a, b = tr[i-1], tr[i]
        if a[3] == "ground" and isinstance(b[3], (int, float)):
            f = A.flughafen_an(raster, a[1:3])
            if not f or f["code"] not in AP: continue
            c = f["code"]; gap = b[0] - a[0]
            H[c][min(int(gap // 60), 30)] += 1
            if gap > 60:
                G[c][min(int((A.gs(a) or 0) // 20) * 20, 160)] += 1
                D[c][min(int(A.bahn_abstand(f, a[1:3]) // 50) * 50, 500)] += 1
                hoehe = b[3] - (f["hoehe"] or 0)
                D[c]["hoehe_" + str(min(int(hoehe // 2000) * 2000, 20000))] += 1
    if nf >= 150000: break
for c in AP:
    print("GAP_MIN", c, sorted(H[c].items()))
    print("GS_LETZTER", c, sorted(G[c].items()))
    print("BAHN_M/HOEHE", c, sorted(D[c].items(), key=str))
