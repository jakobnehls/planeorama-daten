import gzip, json, sys, tarfile, statistics as st, collections
tf = tarfile.open(fileobj=sys.stdin.buffer, mode="r|")
gaps=[]; dep=collections.Counter(); arr=collections.Counter(); taxi_d=[]; taxi_a=[]; beisp=0; nflz=0
def gs(p): return p[4] if len(p)>4 and isinstance(p[4],(int,float)) else None
for m in tf:
    if not m.isfile() or "trace_full_" not in m.name: continue
    nflz+=1
    raw=tf.extractfile(m).read()
    try: d=json.loads(gzip.decompress(raw))
    except Exception:
        try: d=json.loads(raw)
        except Exception: continue
    tr=d.get("trace") or []
    for i in range(1,len(tr)):
        if tr[i][3]=="ground" and tr[i-1][3]=="ground": gaps.append(tr[i][0]-tr[i-1][0])
    for i in range(1,len(tr)):
        a,b=tr[i-1],tr[i]
        if a[3]=="ground" and isinstance(b[3],(int,float)):   # Abheben
            dep["abheben"]+=1
            j=i-1; kette=[a]
            while j>0 and tr[j-1][3]=="ground" and tr[j][0]-tr[j-1][0]<=120: j-=1; kette.insert(0,tr[j])
            if len(kette)>=2: dep["mit_boden"]+=1
            # stehende Phase >= 120 s am Anfang?
            st_end=None; k=0
            while k<len(kette) and (gs(kette[k]) or 0)<=1: k+=1
            if k>=1 and kette[k-1][0]-kette[0][0]>=120:
                dep["stand_gefunden"]+=1; taxi_d.append((b[0]-kette[k-1][0])/60)
                if beisp<4 and len(kette)<80:
                    beisp+=1; print("BEISPIEL Start", d.get("icao"), [(int(p[0]-kette[0][0]), gs(p)) for p in kette][:60], "-> Luft nach", int(b[0]-kette[0][0]),"s", flush=True)
        if isinstance(a[3],(int,float)) and b[3]=="ground":   # Aufsetzen
            arr["aufsetzen"]+=1
            j=i; kette=[b]
            while j+1<len(tr) and tr[j+1][3]=="ground" and tr[j+1][0]-tr[j][0]<=120: j+=1; kette.append(tr[j])
            if len(kette)>=2: arr["mit_boden"]+=1
            k=len(kette)-1
            while k>=0 and (gs(kette[k]) or 0)<=1: k-=1
            if k<len(kette)-1 and kette[-1][0]-kette[k+1][0]>=120:
                arr["stand_gefunden"]+=1; taxi_a.append((kette[k+1][0]-b[0])/60)
    if nflz>=60000: break
print("Flugzeuge", nflz)
q=lambda x:[round(st.quantiles(x,n=20)[i],1) for i in (0,4,9,14,18)] if len(x)>20 else x
print("Abstand Bodenpunkte s (5/25/50/75/95%):", q(gaps), "Anzahl", len(gaps))
print("Starts:", dict(dep)); print("Landungen:", dict(arr))
print("Rollzeit Start min (5/25/50/75/95%):", q(taxi_d)); print("Rollzeit Landung min:", q(taxi_a))
