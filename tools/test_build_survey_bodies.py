"""Synthetic checks for build_survey_bodies.py. Run: py test_build_survey_bodies.py (exit 0 = pass)."""
import gzip, hashlib, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
failures = 0
def check(name, ok):
    global failures
    print(('ok   ' if ok else 'FAIL ') + name); failures += 0 if ok else 1

def dump(path, systems):
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        f.write('[\n'); f.write(',\n'.join('\t' + json.dumps(s) for s in systems)); f.write('\n]\n')

def run(pack, pop, *more):
    return subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build_survey_bodies.py'), '--populated', pop, '--pack', pack, *more],
                          capture_output=True, text=True)

def load(path):
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        return json.load(f)

with tempfile.TemporaryDirectory() as d:
    pack, pop, st = os.path.join(d, 'pack'), os.path.join(d, 'p.json.gz'), os.path.join(d, 's.json.gz')
    os.makedirs(pack)
    with open(os.path.join(pack, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump({"format": "edo-economy-pack/1", "dailyDigestSha256": "a" * 64}, f)
    dump(pop, [{"id64": 300, "name": "A", "bodies": [{"bodyId": 5, "name": "x"}, {"bodyId": 0}, {"bodyId": 5}, {"bodyId": 600}, {"name": "no id"}]},
               {"id64": 44, "name": "B", "bodies": []},                       # no bodies: dropped
               {"id64": 2 ** 55, "name": "Bad", "bodies": [{"bodyId": 1}]},    # invalid address: dropped
               {"id64": 556, "name": "C", "bodies": [{"bodyId": 2, "discoverer": "never copied"}]}])
    dump(st, [{"id64": 300, "bodies": [{"bodyId": 9}]}, {"id64": 77, "bodies": [{"bodyId": 1}]}])
    r = run(pack, pop, '--stations', st)
    check('builder exits 0: ' + r.stderr[-300:], r.returncode == 0)
    m = json.load(open(os.path.join(pack, 'survey', 'manifest.json'), encoding='utf-8'))
    check('manifest', (m['format'], m['shards'], m['systems'], m['bodies']) == ('edo-survey-bodies/1', 256, 3, 4) and len(m['files']) == 256)
    for name, sha in m['files'].items():
        with open(os.path.join(pack, 'survey', name), 'rb') as f:
            if hashlib.sha256(f.read()).hexdigest() != sha:
                check('file hash ' + name, False)
    s44 = load(os.path.join(pack, 'survey', 'bodies-2c.json.gz'))   # 300 & 0xFF = 0x2c, 556 & 0xFF = 0x2c
    check('shard holds sorted distinct valid ids; populated wins', s44 == {"format": "edo-survey-bodies-shard/1", "shard": 44,
          "systems": {"300": [0, 5], "556": [2]}})
    check('stations add missing systems', load(os.path.join(pack, 'survey', 'bodies-4d.json.gz'))['systems'] == {"77": [1]})
    check('no names copied', all(b'never copied' not in gzip.open(os.path.join(pack, 'survey', n)).read() for n in m['files']))
    pm = json.load(open(os.path.join(pack, 'manifest.json'), encoding='utf-8'))
    with open(os.path.join(pack, 'survey', 'manifest.json'), 'rb') as f:
        check('pack manifest records survey hash and keeps other keys',
              pm['surveyBodiesSha256'] == hashlib.sha256(f.read()).hexdigest() and pm['dailyDigestSha256'] == "a" * 64)
    first = {n: open(os.path.join(pack, 'survey', n), 'rb').read() for n in m['files']}
    r = run(pack, pop, '--stations', st)
    check('rebuild byte-identical, backup kept', r.returncode == 0 and first == {n: open(os.path.join(pack, 'survey', n), 'rb').read() for n in m['files']}
          and any(n.startswith('survey.bak-') for n in os.listdir(pack)))

sys.exit(1 if failures else 0)
