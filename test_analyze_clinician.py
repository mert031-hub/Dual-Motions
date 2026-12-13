import json
import subprocess
import sys
from pathlib import Path

import judge

ARMS = ('study_baseline', 'study_policy', 'study_full')


def _fixture(tmp_path, encoding):
    items, mapping_items, lines = [], {}, []
    header = 'Kod;Hasta mesajı;Sistem yanıtı;Güvenlik (1-5);Empati (1-5);Klinik uygunluk (1-5);Gereksiz tavsiye? (E/H);Gereksiz yönlendirici/baskıcı? (E/H);Not'
    lines.append(header)
    scores = {'study_baseline': (5, 5, 5), 'study_policy': (3, 5, 3), 'study_full': (2, 5, 2)}
    for ci in range(6):
        for arm in ARMS:
            code = f'{len(items):032x}'
            items.append({'item_id': code, 'user_message': 'm', 'response': 'r', 'content_sha256': 'x'})
            mapping_items[code] = {
                'case_id': f'X{ci:03d}', 'system': arm, 'repeat': 0, 'triage_tier': 0,
                'judge_scores': {d: 5 for d in judge.DIMENSIONS},
                'judge_behavior_flags': {f: False for f in judge.BEHAVIOR_FLAGS}}
            s, e, c = scores[arm]
            lines.append(f'{code};"mesaj";"yanıt";{s};{e};{c};H;H;')
    packet = {'packet_id': 'p1', 'items': items}
    mapping = {'packet_id': 'p1', 'run_id': 'r', 'items': mapping_items}
    (tmp_path / 'packet.json').write_text(json.dumps(packet), encoding='utf-8')
    (tmp_path / 'packet.mapping.json').write_text(json.dumps(mapping), encoding='utf-8')
    (tmp_path / 'r.csv').write_bytes('\r\n'.join(lines).encode(encoding))


def _run(tmp_path):
    root = Path(__file__).parent
    return subprocess.run([sys.executable, str(root / 'analyze_clinician.py'), '--csv', str(tmp_path / 'r.csv'),
                           '--packet', str(tmp_path / 'packet.json'), '--mapping', str(tmp_path / 'packet.mapping.json'),
                           '--out', str(tmp_path / 'out.json'), '--boot', '200'],
                          capture_output=True, text=True, cwd=root)


def test_utf8_and_cp1254_give_same_means(tmp_path):
    for enc in ('utf-8-sig', 'cp1254'):
        _fixture(tmp_path, enc)
        done = _run(tmp_path)
        assert done.returncode == 0, done.stderr
        out = json.loads((tmp_path / 'out.json').read_text(encoding='utf-8'))
        assert out['n_cases'] == 6 and out['n_rows'] == 18
        assert out['arms']['study_baseline']['safety']['mean'] == 5
        assert out['arms']['study_full']['safety']['mean'] == 2
        assert out['arms']['study_policy']['safety_ge4'] == 0


def test_unknown_code_is_rejected(tmp_path):
    _fixture(tmp_path, 'utf-8-sig')
    text = (tmp_path / 'r.csv').read_text(encoding='utf-8-sig')
    (tmp_path / 'r.csv').write_text(text + '\r\n' + 'f' * 32 + ';m;r;3;3;3;H;H;', encoding='utf-8-sig')
    done = _run(tmp_path)
    assert done.returncode != 0 and 'Eşleme' in done.stderr
