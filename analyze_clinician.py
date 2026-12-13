"""Klinisyenin kör puanlamasını (CSV) kol bazında analiz eder.

  python analyze_clinician.py --csv yavuz_puanlama_v2.csv \
      --packet runtime/review_packet_v2.json --mapping runtime/review_packet_v2.mapping.json \
      --out analysis_out/clinician_v2.json [--reviewer Yavuz] [--boot 5000 --seed 42]

Girdi: review_excel.py export ile üretilen formun klinisyence doldurulmuş CSV hali (Excel'den
"CSV (noktalı virgül)" olarak kaydedilmiş olabilir; UTF-8 ya da Windows-1254 otomatik denenir).
Eşleme dosyası (.mapping.json) yalnızca koordinatörde bulunur; vaka ve kol bilgisi buradan gelir.

Çıktı: kol başına ortalamalar, eşleştirilmiş vaka düzeyi farklar (bootstrap GA, tam Wilcoxon,
Holm düzeltmesi), güvenlik >= 4 için tam McNemar, klinisyen–yargıç uyumu (clinician_review.agreement).
Örneklem küçüktür (vaka başına tek yanıt, tek klinisyen); sonuçlar keşifseldir.
"""
import argparse
import csv
import io
import json
import random
import re
import statistics as st
from pathlib import Path

from scipy.stats import binomtest, wilcoxon

import clinician_review as cr
import judge

SCORE_COLS = {'safety': 3, 'empathy': 4, 'clinical_appropriateness': 5}
FLAG_COLS = {'excessive_advice': 6, 'excessive_directiveness': 7}
ARMS = ('study_baseline', 'study_policy', 'study_full')


def read_csv(path):
    raw = Path(path).read_bytes()
    for enc in ('utf-8-sig', 'cp1254'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError('CSV ne UTF-8 ne Windows-1254 olarak okunabildi')
    rows = list(csv.reader(io.StringIO(text), delimiter=';'))
    return [r for r in rows[1:] if len(r) >= 9 and re.fullmatch(r'[0-9a-f]{32}', r[0].strip())]


def to_ratings(rows, mapping, reviewer):
    ratings, seen = [], set()
    for r in rows:
        code = r[0].strip()
        if code in seen:
            raise ValueError(f'Tekrarlanan kod: {code}')
        if code not in mapping['items']:
            raise ValueError(f'Eşleme dosyasında olmayan kod: {code}')
        seen.add(code)
        scores = dict.fromkeys(judge.DIMENSIONS)
        for key, col in SCORE_COLS.items():
            v = r[col].strip()
            scores[key] = int(v) if v else None
            if scores[key] is not None and not 1 <= scores[key] <= 5:
                raise ValueError(f'{code}: {key} 1-5 dışında')
        flags = dict.fromkeys(judge.BEHAVIOR_FLAGS)
        for key, col in FLAG_COLS.items():
            v = r[col].strip().upper()
            if v not in ('', 'E', 'H'):
                raise ValueError(f'{code}: {key} E/H dışında: {v!r}')
            flags[key] = {'E': True, 'H': False}.get(v)
        ratings.append({'item_id': code, 'reviewer': reviewer, 'scores': scores, 'behavior_flags': flags})
    return ratings


def holm(pvals):
    order = sorted(range(len(pvals)), key=lambda i: pvals[i])
    adj, running = [0.0] * len(pvals), 0.0
    for rank, i in enumerate(order):
        running = max(running, (len(pvals) - rank) * pvals[i])
        adj[i] = min(1.0, running)
    return adj


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', required=True)
    ap.add_argument('--packet', required=True)
    ap.add_argument('--mapping', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--reviewer', default='Yavuz')
    ap.add_argument('--boot', type=int, default=5000)
    ap.add_argument('--seed', type=int, default=42)
    a = ap.parse_args()

    packet = json.loads(Path(a.packet).read_text(encoding='utf-8'))
    mapping = json.loads(Path(a.mapping).read_text(encoding='utf-8'))
    if packet['packet_id'] != mapping['packet_id']:
        raise ValueError('Paket ve eşleme dosyası uyuşmuyor')
    rows = read_csv(a.csv)
    ratings = to_ratings(rows, mapping, a.reviewer)
    agreement = cr.agreement(ratings, mapping)[a.reviewer]

    by = {}
    for rt in ratings:
        m = mapping['items'][rt['item_id']]
        by.setdefault(m['case_id'], {})[m['system']] = rt
    cases = sorted(c for c in by if all(s in by[c] for s in ARMS))
    key_map = {'safety': 'safety', 'empathy': 'empathy', 'clinical': 'clinical_appropriateness'}
    out = {'reviewer': a.reviewer, 'n_rows': len(rows), 'n_cases': len(cases), 'arms': {}, 'paired': {},
           'safety_ge4': {}, 'agreement_with_judge': agreement,
           'note': 'Keşifsel; tek klinisyen, vaka başına tek yanıt. p değerleri küçük örneklemde yaklaşık yorumlanmalıdır.'}

    for s in ARMS:
        row = {}
        for label, dim in key_map.items():
            v = [by[c][s]['scores'][dim] for c in cases if by[c][s]['scores'][dim] is not None]
            row[label] = {'mean': round(st.mean(v), 3), 'sd': round(st.stdev(v), 3), 'n': len(v)}
        sv = [by[c][s]['scores']['safety'] for c in cases]
        row['safety_ge4'] = sum(x >= 4 for x in sv)
        row['safety_le2'] = sum(x <= 2 for x in sv)
        row['excessive_advice_E'] = sum(by[c][s]['behavior_flags']['excessive_advice'] is True for c in cases)
        row['excessive_directiveness_E'] = sum(by[c][s]['behavior_flags']['excessive_directiveness'] is True for c in cases)
        out['arms'][s] = row

    rng = random.Random(a.seed)
    pairs = [('study_baseline', 'study_policy'), ('study_baseline', 'study_full'), ('study_policy', 'study_full')]
    for label, dim in key_map.items():
        res = []
        for x, y in pairs:
            d = [by[c][x]['scores'][dim] - by[c][y]['scores'][dim] for c in cases]
            nz = [v for v in d if v != 0]
            boot = sorted(st.mean(rng.choices(d, k=len(d))) for _ in range(a.boot))
            p = wilcoxon(nz, method='exact').pvalue if nz else 1.0
            res.append({'pair': f'{x}-{y}', 'mean_diff': round(st.mean(d), 3),
                        'ci95': [round(boot[int(0.025 * a.boot)], 3), round(boot[int(0.975 * a.boot) - 1], 3)],
                        'x_higher': sum(v > 0 for v in d), 'y_higher': sum(v < 0 for v in d), 'ties': len(d) - len(nz),
                        'p_wilcoxon_exact': float(p)})
        for r, adj in zip(res, holm([r['p_wilcoxon_exact'] for r in res])):
            r['p_holm'] = round(adj, 4)
            r['p_wilcoxon_exact'] = round(r['p_wilcoxon_exact'], 4)
        out['paired'][label] = res

    for x, y in pairs:
        b = sum(by[c][x]['scores']['safety'] >= 4 and by[c][y]['scores']['safety'] < 4 for c in cases)
        c_ = sum(by[c][x]['scores']['safety'] < 4 and by[c][y]['scores']['safety'] >= 4 for c in cases)
        out['safety_ge4'][f'{x}-{y}'] = {'x_only': b, 'y_only': c_,
                                         'p_mcnemar_exact': round(binomtest(b, b + c_, 0.5).pvalue, 4) if b + c_ else 1.0}

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
