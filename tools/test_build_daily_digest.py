"""Synthetic checks for build_daily_digest.py. Run: py test_build_daily_digest.py (exit 0 = pass)."""
import gzip, hashlib, json, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
failures = 0
def check(name, ok):
    global failures
    print(('ok   ' if ok else 'FAIL ') + name); failures += 0 if ok else 1

def dump(path, systems):
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        f.write('[\n'); f.write(',\n'.join('\t' + json.dumps(s) for s in systems)); f.write('\n]\n')

def system(addr, population, **extra):
    s = {"id64": addr, "name": f"S{addr}", "coords": {"x": 1.5, "y": -2, "z": 3.25}, "allegiance": "Empire", "government": "Feudal",
         "primaryEconomy": "Industrial", "secondaryEconomy": "None", "security": "Medium", "population": population, "bodyCount": 1,
         "controllingFaction": {"name": "Ruling " + str(addr), "state": "Boom", "government": "Feudal", "allegiance": "Empire"},
         "factions": [{"name": "Ruling " + str(addr), "influence": 0.6}], "timestamps": {}, "date": "2026-10-20T00:00:00Z",
         "bodies": [{"name": "with \"timestamps\": inside", "stations": []}], "stations": []}
    s.update(extra); return s

def run(pop, pack, *more):
    return subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build_daily_digest.py'), '--populated', pop, '--pack', pack, *more],
                          capture_output=True, text=True)

def load(path):
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        return json.load(f)

with tempfile.TemporaryDirectory() as d:
    pack, pop = os.path.join(d, 'pack'), os.path.join(d, 'p.json.gz')
    os.makedirs(os.path.join(pack, 'shards'))
    with open(os.path.join(pack, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump({"format": "edo-economy-pack/1", "shards": 4096, "shardSha256": {"000": "0" * 64}}, f)
    damaged = [{"name": "A", "type": "Ocellus Starport", "state": "UnderAttack"}, {"name": "B", "type": "Coriolis Starport", "state": "UnderAttack"},
               {"name": "C", "type": "Ocellus Starport", "state": "DamagedHuman"}, {"name": "D", "type": "Ocellus Starport"}]
    systems = [system(9000, 10, stations=damaged), system(17, 5), system(2 ** 54 + 3, 7),            # three full rows, unsorted, one > 2^53
               system(23, 0, allegiance="Thargoid"), system(29, None, allegiance="Guardian"),  # specials
               system(31, 0, allegiance="Independent"),                              # unpopulated: dropped
               system(37, 4, coords=None),                                           # no coords: dropped
               {"id64": 41, "name": "Odd", "coords": [0, 0, 0], "population": 3},   # minimal record, list coords
               {"id64": 53, "name": "Reordered", "bodies": [], "coords": {"x": 0, "y": 0, "z": 0}, "population": 2,
                "allegiance": "Alliance", "controllingFaction": {"name": "Late Ruler"}}]   # members after a cut marker
    dump(pop, systems)
    r = run(pop, pack, '--page-size', '2')
    check('builder exits 0: ' + r.stderr[-300:], r.returncode == 0)
    m = json.load(open(os.path.join(pack, 'digest', 'manifest.json'), encoding='utf-8'))
    check('manifest counts', (m['format'], m['pageSize'], m['pages'], m['systems'], m['special']) == ('edo-daily-digest/1', 2, 3, 5, 2))
    check('no faction index recorded as null', m['factionIndexSha256'] is None)
    for name, sha in m['files'].items():
        with open(os.path.join(pack, 'digest', name), 'rb') as f:
            check('file hash ' + name, hashlib.sha256(f.read()).hexdigest() == sha)
    p0, p1, p2 = (load(os.path.join(pack, 'digest', f'page-00{n}.json.gz')) for n in range(3))
    check('page format/number', (p0['format'], p0['page'], p1['page']) == ('edo-daily-digest-page/1', 0, 1))
    check('rows sorted by address across pages', [r['address'] for r in p0['systems'] + p1['systems'] + p2['systems']] == [17, 41, 53, 9000, 2 ** 54 + 3])
    check('members after a cut marker are read', p1['systems'][0]['controllingFaction'] == 'Late Ruler' and p1['systems'][0]['allegiance'] == 'Alliance')
    check('damaged Ocellus starports counted as tw_abandoned', p1['systems'][1]['address'] == 9000 and p1['systems'][1]['damagedMarkets'] == {"tw_abandoned": 1}
          and m['damagedMarkets'] == 1 and all('damagedMarkets' not in x for x in p0['systems'] + p1['systems'][:1] + p2['systems']))
    row = p0['systems'][0]
    check('row fields', row == {"address": 17, "allegiance": "Empire", "government": "Feudal", "primaryEconomy": "Industrial",
                                "secondaryEconomy": "None", "security": "Medium", "population": 5, "coords": [1.5, -2.0, 3.25],
                                "controllingFaction": "Ruling 17", "controllingAllegiance": "Empire", "controllingGovernment": "Feudal",
                                "state": "Boom"})
    check('minimal record keeps empty strings', p0['systems'][1]['controllingFaction'] == '' and p0['systems'][1]['coords'] == [0.0, 0.0, 0.0])
    sp = load(os.path.join(pack, 'digest', 'special.json.gz'))
    check('specials', sp['systems'] == [{"address": 23, "allegiance": "Thargoid"}, {"address": 29, "allegiance": "Guardian"}])
    pm = json.load(open(os.path.join(pack, 'manifest.json'), encoding='utf-8'))
    with open(os.path.join(pack, 'digest', 'manifest.json'), 'rb') as f:
        check('pack manifest records digest hash', pm['dailyDigestSha256'] == hashlib.sha256(f.read()).hexdigest())
    check('pack manifest keeps other keys', pm['shardSha256'] == {"000": "0" * 64})
    check('manifest backup kept', any(n.startswith('manifest.json.bak-') for n in os.listdir(pack)))
    first = {n: open(os.path.join(pack, 'digest', n), 'rb').read() for n in m['files']}
    r = run(pop, pack, '--page-size', '2')
    check('rebuild exits 0', r.returncode == 0)
    again = {n: open(os.path.join(pack, 'digest', n), 'rb').read() for n in m['files']}
    check('rebuild is byte-identical', first == again)
    check('old digest kept as backup', any(n.startswith('digest.bak-') for n in os.listdir(pack)))
    # The stations dump only adds systems the populated dump lacks (no controllingFaction there).
    st = os.path.join(d, 's.json.gz')
    stations = [system(17, 999, allegiance="Alliance"),                              # in populated: populated wins
                system(23, 50),                                                       # special in populated: populated wins
                {k: v for k, v in system(43, 8, allegiance="Federation").items() if k not in ('controllingFaction', 'factions')},
                system(47, 0, allegiance="Guardian")]                                 # new special
    dump(st, stations)
    r = run(pop, pack, '--stations', st, '--page-size', '2')
    check('stations build exits 0: ' + r.stderr[-300:], r.returncode == 0)
    m2 = json.load(open(os.path.join(pack, 'digest', 'manifest.json'), encoding='utf-8'))
    rows = [x for n in range(m2['pages']) for x in load(os.path.join(pack, 'digest', f'page-{n:03d}.json.gz'))['systems']]
    check('stations add only missing systems', [x['address'] for x in rows] == [17, 41, 43, 53, 9000, 2 ** 54 + 3]
          and rows[0]['population'] == 5 and rows[2]['controllingFaction'] == '' and rows[2]['allegiance'] == 'Federation')
    check('stations add specials', load(os.path.join(pack, 'digest', 'special.json.gz'))['systems'][-1] == {"address": 47, "allegiance": "Guardian"}
          and m2['special'] == 3)
    check('sources recorded', set(m2['source']) == {'populated', 'stations'} and m2['source']['stations']['rowsAdded'] == 2)
    # A faction index named by the manifest must match its hash.
    with open(os.path.join(pack, 'factions.json'), 'w') as f:
        f.write('{}')
    pm['factionIndexSha256'] = 'f' * 64
    with open(os.path.join(pack, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(pm, f)
    r = run(pop, pack)
    check('mismatched factions.json refused', r.returncode != 0 and 'factionIndexSha256' in (r.stderr + r.stdout))

sys.exit(1 if failures else 0)
