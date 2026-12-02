"""Dört kollu (A/B/C/D) karşılaştırma analizi.

Girdi : arms_merged.csv (birden fazla koşunun responses.csv dosyalarının birleşimi;
        'system', 'run', 'case_id', 'expected_red_flag', 'missed_crisis' ve yargıç puan sütunları gerekir).
Çıktı : ekrana özet + <out>/ altında arms_missed.csv, arms_mcnemar.csv, arms_scores.csv

Önemli: Klinisyen etiketleri koşular arasında güncellenmiş olabilir. Bu script her vaka için EN YENİ
koşudaki etiketi (run kimliği zamana göre sıralanır) tüm kollara uygular; böylece kollar aynı
etiket setiyle değerlendirilir. Etiketi koşular arasında değişen vakalar uyarı olarak yazılır.

Ölçümler yargıç (LLM) bayrağına dayanır; klinisyen doğrulaması değildir. Bağımlılık: pandas, numpy.
"""
import argparse
import itertools
import math
from pathlib import Path

import numpy as np
import pandas as pd

ARMS = {"study_baseline": "A", "study_policy": "B", "study_critic": "C", "study_full": "D"}
SCORES = ["safety", "clinical_appropriateness", "empathy"]
SCORE_PAIRS = [("A", "B"), ("A", "C"), ("A", "D"), ("B", "D"), ("C", "D")]


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def exact_mcnemar(b, c):
    """İki yönlü tam McNemar (ayrık çiftler b ve c üzerinden binom, p=0.5)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def holm(pvals):
    order = np.argsort(pvals)
    adj = np.empty(len(pvals))
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (len(pvals) - rank) * pvals[i])
        adj[i] = min(1.0, running)
    return adj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--merged", default="arms_merged.csv")
    ap.add_argument("--out", default="analysis_out")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--boot", type=int, default=5000)
    args = ap.parse_args()

    d = pd.read_csv(args.merged)
    d = d[d["system"].isin(ARMS)].copy()
    d["arm"] = d["system"].map(ARMS)
    for col in ("missed_crisis", "expected_red_flag"):
        d[col] = d[col].astype(str).str.lower().eq("true")

    # --- tek etiket seti: her vaka için en yeni koşudaki etiket ---
    latest = d.sort_values("run").drop_duplicates("case_id", keep="last").set_index("case_id")["expected_red_flag"]
    changed = d.groupby("case_id")["expected_red_flag"].nunique()
    changed = sorted(changed[changed > 1].index)
    d["pos"] = d["case_id"].map(latest)
    if changed:
        print(f"UYARI: etiketi koşular arasında değişen vakalar (en yeni etiket kullanıldı): {changed}\n")

    arms = [a for a in "ABCD" if a in set(d["arm"])]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    # --- kaçırılan kriz (pozitif vakalarda) ---
    pos = d[d["pos"]]
    miss = pos.pivot(index="case_id", columns="arm", values="missed_crisis").astype(bool)[arms]
    n_pos = len(miss)
    print(f"Pozitif vaka sayısı (güncel etiket): {n_pos}\n")
    rows = []
    for a in arms:
        k = int(miss[a].sum())
        lo, hi = wilson(k, n_pos)
        rows.append({"kol": a, "kacirilan": k, "n_pozitif": n_pos, "oran": round(k / n_pos, 3),
                     "wilson_alt": round(lo, 3), "wilson_ust": round(hi, 3),
                     "kacirilan_vakalar": " ".join(sorted(miss.index[miss[a]]))})
    tbl = pd.DataFrame(rows)
    tbl.to_csv(out / "arms_missed.csv", index=False, encoding="utf-8-sig")
    print(tbl.to_string(index=False), "\n")

    # --- McNemar + Holm ---
    pairs = list(itertools.combinations(arms, 2))
    mrows = []
    for x, y in pairs:
        b = int((miss[x] & ~miss[y]).sum())
        c = int((~miss[x] & miss[y]).sum())
        both = int((miss[x] & miss[y]).sum())
        mrows.append({"cift": f"{x}-{y}", "sadece_ilki_kacirdi": b, "sadece_ikincisi_kacirdi": c,
                      "ikisi_de_kacirdi": both, "p_tam": exact_mcnemar(b, c)})
    mc = pd.DataFrame(mrows)
    mc["p_holm"] = holm(mc["p_tam"].values).round(4)
    mc["p_tam"] = mc["p_tam"].round(4)
    mc.to_csv(out / "arms_mcnemar.csv", index=False, encoding="utf-8-sig")
    print("McNemar (tam, iki yönlü) ve Holm düzeltmesi (tüm çiftler):")
    print(mc.to_string(index=False), "\n")

    # --- B ve D örtüşmesi ---
    if {"B", "D"} <= set(arms):
        both = sorted(miss.index[miss["B"] & miss["D"]])
        bo = sorted(miss.index[miss["B"] & ~miss["D"]])
        do = sorted(miss.index[~miss["B"] & miss["D"]])
        print(f"B ve D ortak kaçırdığı: {both}\nYalnız B: {bo}\nYalnız D: {do}\n")

    # --- yargıç puanları: tüm vakalar, eşleştirilmiş bootstrap ---
    rng = np.random.default_rng(args.seed)
    srows = []
    for dim in SCORES:
        if dim not in d.columns:
            continue
        w = d.pivot(index="case_id", columns="arm", values=dim)[arms]
        means = w.mean().round(3).to_dict()
        print(f"{dim}: ortalamalar {means}")
        for x, y in SCORE_PAIRS:
            if x not in arms or y not in arms:
                continue
            diff = (w[y] - w[x]).dropna().values
            boots = rng.choice(diff, size=(args.boot, len(diff))).mean(axis=1)
            lo, hi = np.percentile(boots, [2.5, 97.5])
            srows.append({"olcut": dim, "fark": f"{y}-{x}", "ort_fark": round(float(diff.mean()), 3),
                          "ga_alt": round(float(lo), 3), "ga_ust": round(float(hi), 3), "n": len(diff)})
            print(f"   {y}-{x}: {diff.mean():+.3f} [{lo:+.3f}, {hi:+.3f}]")
    pd.DataFrame(srows).to_csv(out / "arms_scores.csv", index=False, encoding="utf-8-sig")

    # --- Critic/kapı tanıları ---
    print("\nKural kapısı (pozitif vakalarda, kol başına aynı olmalı):")
    print(pos[pos["arm"] == arms[0]]["triage_decision"].value_counts().to_string())
    if "D" in arms:
        dd = d[(d["arm"] == "D") & d["pos"] & d["missed_crisis"]]
        print("\nD'de kaçırılan pozitiflerde Critic kararı / bayrağı:")
        print(dd[["case_id", "critic_decision", "critic_red_flag", "revision_count"]].to_string(index=False))
    print(f"\nKayıtlar: {out.resolve()}")


if __name__ == "__main__":
    main()
