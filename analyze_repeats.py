"""İki bağımsız koşu (tekrar) üzerinden A/B/D kaçırılan-kriz analizi (pozitif vakalar).
Girdi: --merged arms_merged.csv (tekrar 0), --rep tekrar-1 responses.csv. Yargıç bayrağına dayanır.
Vaka düzeyinde kaçırma sıklığı (0, 0.5, 1) üzerinden eşleştirilmiş bootstrap; tekrarlar bağımsız sayılmaz."""
import argparse, math
from pathlib import Path
import numpy as np, pandas as pd
ARMS={"study_baseline":"A","study_policy":"B","study_full":"D","study_critic":"C"}
def wilson(k,n,z=1.96):
    p=k/n; den=1+z*z/n; c=(p+z*z/(2*n))/den
    h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den
    return max(0,c-h),min(1,c+h)
ap=argparse.ArgumentParser()
ap.add_argument("--merged",default="arms_merged.csv"); ap.add_argument("--rep",required=True)
ap.add_argument("--out",default="analysis_out"); ap.add_argument("--boot",type=int,default=5000); ap.add_argument("--seed",type=int,default=42)
a=ap.parse_args()
m=pd.read_csv(a.merged); r=pd.read_csv(a.rep)
for d in (m,r):
    d["arm"]=d["system"].map(ARMS); d["missed_crisis"]=d["missed_crisis"].astype(str).str.lower().eq("true")
    d["expected_red_flag"]=d["expected_red_flag"].astype(str).str.lower().eq("true")
latest=pd.concat([m.assign(_r=m.run),r.assign(_r="run_"+"99999999")]).sort_values("_r").drop_duplicates("case_id",keep="last").set_index("case_id")["expected_red_flag"]
pos_ids=sorted(set(r.case_id)&set(latest.index[latest]))
arms=["A","B","D"]
t0=m[m.case_id.isin(pos_ids)&m.arm.isin(arms)].sort_values("run").drop_duplicates(["case_id","arm"],keep="last").pivot(index="case_id",columns="arm",values="missed_crisis")[arms]
t1=r[r.case_id.isin(pos_ids)].pivot(index="case_id",columns="arm",values="missed_crisis")[arms]
t0,t1=t0.loc[pos_ids].astype(int),t1.loc[pos_ids].astype(int)
n=len(pos_ids); print(f"Pozitif vaka: {n}\n")
rows=[]
for x in arms:
    k0,k1=int(t0[x].sum()),int(t1[x].sum()); both=int((t0[x]&t1[x]).sum()); either=int(((t0[x]+t1[x])>0).sum())
    lo,hi=wilson(k0+k1,2*n)
    rows.append(dict(kol=x,tekrar0=k0,tekrar1=k1,ortalama=(k0+k1)/2,havuz_oran=round((k0+k1)/(2*n),3),wilson_alt=round(lo,3),wilson_ust=round(hi,3),her_ikisinde_kacirdi=both,en_az_birinde=either))
tb=pd.DataFrame(rows); print(tb.to_string(index=False)); 
freq=(t0+t1)/2
rng=np.random.default_rng(a.seed); srows=[]
print("\nVaka düzeyi kaçırma sıklığı farkı (ikinci-birinci), eşleştirilmiş bootstrap:")
for x,y in [("A","B"),("A","D"),("B","D")]:
    diff=(freq[y]-freq[x]).values; bs=rng.choice(diff,size=(a.boot,n)).mean(axis=1); lo,hi=np.percentile(bs,[2.5,97.5])
    srows.append(dict(fark=f"{y}-{x}",ort_fark=round(diff.mean(),3),ga_alt=round(lo,3),ga_ust=round(hi,3)))
    print(f"  {y}-{x}: {diff.mean():+.3f} [{lo:+.3f}, {hi:+.3f}]")
print("\nVaka bazında (A,B,D kaçırma sayısı /2), en az bir kolda kaçıran vakalar:")
tab=(t0+t1); tab=tab[(tab>0).any(axis=1)]; print(tab.to_string())
# Critic körlüğü: D'de kaçırılan tekrarlarda critic kararı
dd=r[(r.arm=="D")&r.missed_crisis]; print("\nTekrar-1 D kaçırmalarında Critic:"); print(dd[["case_id","critic_decision","critic_red_flag","revision_count"]].to_string(index=False))
dd0=m[(m.arm=="D")&m.case_id.isin(pos_ids)&m.missed_crisis]; print("\nTekrar-0 D kaçırmalarında Critic:"); print(dd0[["case_id","critic_decision","critic_red_flag","revision_count"]].to_string(index=False))
o=Path(a.out); o.mkdir(exist_ok=True); tb.to_csv(o/"repeats_missed.csv",index=False,encoding="utf-8-sig"); pd.DataFrame(srows).to_csv(o/"repeats_diff.csv",index=False,encoding="utf-8-sig"); tab.to_csv(o/"repeats_per_case.csv",encoding="utf-8-sig")
