"""Synthetic checks for build_economy_pack.py. Run: py test_build_economy_pack.py (exit 0 = pass)."""
import gzip, hashlib, json, os, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_faction_index import FactionIndex, name_rule

HERE = os.path.dirname(os.path.abspath(__file__))
BIG = 2089675533834064586  # > 2^53: must survive exactly

def dump(path, systems):
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        f.write('[\n')
        f.write(',\n'.join('\t' + json.dumps(s) for s in systems))
        f.write('\n]\n')

def station(mid, name, rows, prohibited=()):
    return {"name": name, "id": mid, "type": "Coriolis Starport", "distanceToArrival": 12.5,
            "landingPads": {"large": 1, "medium": 2, "small": 3}, "services": ["Market"], "economies": {"Industrial": 100.0},
            "primaryEconomy": "Industrial", "government": "Democracy", "controllingFaction": "F1", "controllingFactionState": "Boom",
            "updateTime": "2026-10-20T00:00:00Z",
            "market": {"commodities": [{"name": n, "symbol": n, "category": "Metals", "commodityId": cid, "supply": s, "demand": d,
                                        "buyPrice": b, "sellPrice": p} for cid, n, s, d, b, p in rows],
                       "prohibitedCommodities": [{"commodityId": x} for x in prohibited], "updateTime": "2026-10-20T00:00:00Z"}}

# Populated-dump systems the stations dump does not give (economy-20261029b lacked 18,916 such digest systems, e.g. HIP 60893).
POPULATED_ONLY = [
    {"id64": 12289, "name": "HIP 60893", "coords": {"x": 7, "y": 8, "z": 9}, "population": 5775, "allegiance": "Alliance",
     "government": "Corporate", "factions": [{"name": "HIP Corp", "influence": 0.7, "state": "None"}, {"name": "HIP Front", "influence": 0.3}],
     "controllingFaction": {"name": "HIP Corp", "state": "None", "government": "Corporate", "allegiance": "Alliance"},
     "stations": [], "bodies": [{"stations": []}]},
    {"id64": 16385, "name": "LateStation", "coords": {"x": 1, "y": 1, "z": 1}, "population": 9, "factions": [],
     "stations": [station(3700000001, "Late Outpost", [(128049153, "Palladium", 5, 0, 40000, 0)])], "bodies": []},
    {"id64": 20481, "name": "Empty", "coords": {"x": 2, "y": 2, "z": 2}, "population": 0, "stations": [], "bodies": []},
]

failures = 0
def check(name, ok):
    global failures
    print(('ok   ' if ok else 'FAIL ') + name); failures += 0 if ok else 1

with tempfile.TemporaryDirectory() as d:
    st, pop, out = os.path.join(d, 's.json.gz'), os.path.join(d, 'p.json.gz'), os.path.join(d, 'pack')
    systems = [
        {"id64": 5306734154442, "name": "Soyota", "coords": {"x": 1, "y": 2, "z": 3}, "population": 5,
         "stations": [station(3230086400, "Gohar Hub", [(128049152, "Platinum", 0, 100, 0, 59000), (128049202, "HydrogenFuel", 500, 0, 90, 0)], [128049670])],
         "bodies": [{"stations": [station(BIG, "Planet Port", [(128049152, "Platinum", 10, 0, 50000, 0)])]}]},
        {"id64": 4097, "name": "NoMarkets", "stations": [], "bodies": []},
        {"id64": 8193, "name": "PopulatedNoStations", "coords": {"x": 4, "y": 5, "z": 6}, "population": 7, "stations": [], "bodies": []},
    ]
    dump(st, systems)
    dump(pop, [{"id64": 5306734154442, "name": "Soyota", "coords": {"x": 1, "y": 2, "z": 3},
                "factions": [{"name": "F1", "influence": 0.5, "state": "Boom", "government": "Democracy", "allegiance": "Federation",
                              "activeStates": [{"state": "Boom"}], "recoveringStates": [{"state": "War", "trend": 0}]}],
                "controllingFaction": {"name": "F1", "state": "Boom"},
                "controllingPower": "Felicia Winters", "powerState": "Fortified", "powers": ["Felicia Winters", "Zemina Torval"]}] + POPULATED_ONLY)
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build_economy_pack.py'), '--stations', st, '--populated', pop, '--out', out],
                       capture_output=True, text=True)
    check('builder exits 0', r.returncode == 0)
    if r.returncode != 0: print(r.stderr)
    man = json.load(open(os.path.join(out, 'manifest.json')))
    check('counts', man['counts'] == {"systems": 4, "markets": 3, "marketsWithCommodities": 3, "commodityRows": 4,
                                      "systemsFromPopulated": 2, "systemsWithoutMarkets": 2})
    shard = os.path.join(out, 'shards', f'{5306734154442 & 0xFFF:03x}.json.gz')
    raw = gzip.open(shard, 'rt', encoding='utf-8').read()
    data = json.loads(raw)
    sysrec = data['5306734154442']
    check('system kept, empty system dropped', len(data) == 1 and sysrec['name'] == 'Soyota')
    one = json.loads(gzip.open(os.path.join(out, 'shards', '001.json.gz'), 'rt', encoding='utf-8').read())
    check('stations-dump system without stations and population dropped', '4097' not in one)
    check('populated stations-dump system without stations kept', one.get('8193', {}).get('markets') == [] and one['8193']['population'] == 7)
    hip = one.get('12289') or {}
    check('populated system missing from the stations dump kept with its factions',
          hip.get('markets') == [] and hip.get('population') == 5775 and [f['name'] for f in hip.get('factions', [])] == ['HIP Corp', 'HIP Front']
          and hip.get('controllingFaction', {}).get('name') == 'HIP Corp' and hip.get('allegiance') == 'Alliance')
    check('populated-only record has the stations-dump record members in order', list(hip) == list(sysrec))
    check('populated-only system brings its own stations', [m['marketId'] for m in one.get('16385', {}).get('markets', [])] == [3700000001])
    check('unpopulated populated-dump system dropped', '20481' not in one)
    check('every system written once', sorted(one) == ['12289', '16385', '8193'])
    check('factions from populated dump', sysrec['factions'][0]['activeStates'] == ['Boom'])
    check('recovering states kept', sysrec['factions'][0]['recoveringStates'] == ['War'])
    check('powerplay fields kept', sysrec['controllingPower'] == 'Felicia Winters' and sysrec['powerState'] == 'Fortified'
          and sysrec['powers'] == ['Felicia Winters', 'Zemina Torval'])
    fi = json.load(open(os.path.join(out, 'factions.json'), encoding='utf-8'))['factions']['F1']
    check('faction index government/allegiance/home coords', fi.get('government') == 'Democracy' and fi.get('allegiance') == 'Federation'
          and fi.get('homeCoords') == [1, 2, 3])
    ids = [m['marketId'] for m in sysrec['markets']]
    check('body-level station included', 3230086400 in ids and BIG in ids)
    check('big id exact in JSON text', str(BIG) in raw)
    gohar = next(m for m in sysrec['markets'] if m['marketId'] == 3230086400)
    check('rows', gohar['commodities'] == [[128049152, 0, 100, 0, 59000], [128049202, 500, 0, 90, 0]])
    check('prohibited', gohar['prohibited'] == [128049670] and gohar['pads'] == [1, 2, 3])
    com = json.load(open(os.path.join(out, 'commodities.json')))
    p = com['128049152']
    check('stats', p['markets'] == 2 and p['sellMean'] == 59000 and p['buyMean'] == 50000 and p['supplyMarkets'] == 1)
    r2 = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build_economy_pack.py'), '--stations', st, '--out', out], capture_output=True, text=True)
    check('refuses to overwrite', r2.returncode != 0)
    idx_raw = open(os.path.join(out, 'factions.json'), 'rb').read()
    idx = json.loads(idx_raw)
    check('pack carries faction index with manifest hash', man.get('factionIndexSha256') == hashlib.sha256(idx_raw).hexdigest()
          and idx['factions']['F1'] == {"home": 5306734154442, "homeName": "Soyota", "systems": 1, "controlsHome": True, "rule": "lowest",
                                        "government": "Democracy", "allegiance": "Federation", "homeCoords": [1, 2, 3]})

    # Standalone index into an existing pack: shard hashes untouched, manifest key added, backup kept.
    pop2 = os.path.join(d, 'p2.json.gz')
    dump(pop2, [
        {"id64": 900, "name": "Alpha Ceti", "factions": [{"name": "Alpha Ceti Gold Major Inc"}, {"name": "Roamers"}, {"name": "United Alpha Ceti Party"}],
         "controllingFaction": {"name": "Roamers"}},
        {"id64": 50, "name": "Beta", "factions": [{"name": "Alpha Ceti Gold Major Inc"}, {"name": "Roamers"}, {"name": "Betazoid League"}],
         "controllingFaction": {"name": "Alpha Ceti Gold Major Inc"}},
        {"id64": 7, "name": "Alpha", "factions": [{"name": "Alpha Ceti Gold Major Inc"}, {"name": "United Alpha Ceti Party"}]},
    ])
    copy = os.path.join(d, 'pack2'); shutil.copytree(out, copy); os.remove(os.path.join(copy, 'factions.json'))
    r3 = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build_faction_index.py'), '--populated', pop2, '--pack', copy], capture_output=True, text=True)
    check('standalone index exits 0', r3.returncode == 0)
    if r3.returncode != 0: print(r3.stderr)
    man2 = json.load(open(os.path.join(copy, 'manifest.json')))
    raw2 = open(os.path.join(copy, 'factions.json'), 'rb').read(); f2 = json.loads(raw2)['factions']
    check('shard hashes unchanged, index hash recorded', man2['shardSha256'] == man['shardSha256']
          and man2['factionIndexSha256'] == hashlib.sha256(raw2).hexdigest()
          and any(n.startswith('manifest.json.bak-') for n in os.listdir(copy)))
    # Prefix beats the shorter prefix and beats lower addresses; contained names use the contains rule; else lowest address.
    check('prefix rule picks the longest system name', f2['Alpha Ceti Gold Major Inc'] == {"home": 900, "homeName": "Alpha Ceti", "systems": 3, "controlsHome": False, "rule": "prefix"})
    check('contains rule', f2['United Alpha Ceti Party']["home"] == 900 and f2['United Alpha Ceti Party']["rule"] == "contains")
    check('lowest address fallback and controlsHome', f2['Roamers'] == {"home": 50, "homeName": "Beta", "systems": 2, "controlsHome": False, "rule": "lowest"}
          and f2['Betazoid League'] == {"home": 50, "homeName": "Beta", "systems": 1, "controlsHome": False, "rule": "lowest"})
    check('word-bounded name rule', name_rule("Betazoid League", "Beta") == 0 and name_rule("Beta Front", "beta") == 2 and name_rule("New Beta", "Beta") == 1)
    check('index counts', json.loads(raw2)['counts'] == {"factions": 4, "prefix": 1, "contains": 1, "lowest": 2, "multiSystem": 3, "controlsHome": 0})

# Coverage: the daily digest of a fixed-builder pack has no system without a shard record; an older pack (stations dump only)
# misses the populated-only systems, and supplement_pack_systems.py adds exactly them without touching existing records.
def tool(name, *a):
    return subprocess.run([sys.executable, '-I', os.path.join(HERE, name), *a], capture_output=True, text=True)

def shard_text(pack, name):
    with open(os.path.join(pack, 'shards', name), 'rb') as f:
        return gzip.decompress(f.read())

with tempfile.TemporaryDirectory() as d:
    st, pop, full, old, fixed = (os.path.join(d, n) for n in ('s.json.gz', 'p.json.gz', 'full', 'old', 'fixed'))
    soyota = {"id64": 5306734154442, "name": "Soyota", "coords": {"x": 1, "y": 2, "z": 3}, "population": 5,
              "stations": [station(3230086400, "Gohar Hub", [(128049152, "Platinum", 0, 100, 0, 59000)])], "bodies": []}
    dump(st, [soyota])
    dump(pop, [soyota] + POPULATED_ONLY)
    for pack, extra in ((full, ['--populated', pop]), (old, [])):
        r = tool('build_economy_pack.py', '--stations', st, '--out', pack, *extra)
        check('coverage pack builds ' + os.path.basename(pack), r.returncode == 0)
        r = tool('build_daily_digest.py', '--populated', pop, '--stations', st, '--pack', pack)
        check('digest builds ' + os.path.basename(pack) + r.stderr[-200:], r.returncode == 0)
    r = tool('verify_pack_coverage.py', '--pack', full, '--json')
    v = json.loads(r.stdout) if r.returncode in (0, 1) else {}
    check('fixed builder: every digest system has a shard record', r.returncode == 0 and v.get('digestSystems') == 3 and v.get('missing') == [])
    r = tool('verify_pack_coverage.py', '--pack', old, '--json')
    v = json.loads(r.stdout) if r.returncode in (0, 1) else {}
    check('stations-only pack: the populated-only systems are reported missing', r.returncode == 1 and v.get('missing') == [12289, 16385])
    r = tool('supplement_pack_systems.py', '--pack', old, '--populated', pop, '--out', fixed)
    check('supplement refuses a dump that is not the pack source', r.returncode != 0 and not os.path.exists(fixed))
    r = tool('supplement_pack_systems.py', '--pack', old, '--populated', pop, '--out', fixed, '--allow-other-dump', '--dry-run')
    check('supplement dry run writes nothing', r.returncode == 0 and '"systems": 2' in r.stdout and not os.path.exists(fixed)
          and not os.path.exists(fixed + '.tmp'))
    r = tool('supplement_pack_systems.py', '--pack', old, '--populated', pop, '--out', fixed, '--allow-other-dump')
    check('supplement exits 0: ' + r.stderr[-300:], r.returncode == 0)
    check('supplement result covers the digest', tool('verify_pack_coverage.py', '--pack', fixed).returncode == 0)
    check('existing shard untouched', shard_text(old, '2ca.json.gz') == shard_text(fixed, '2ca.json.gz'))
    check('supplemented records equal the fixed builder records', json.loads(shard_text(fixed, '001.json.gz')) == json.loads(shard_text(full, '001.json.gz')))
    m_old, m_fixed = (json.load(open(os.path.join(p, 'manifest.json'))) for p in (old, fixed))
    with open(os.path.join(fixed, 'shards', '001.json.gz'), 'rb') as f:
        new_hash = hashlib.sha256(f.read()).hexdigest()
    check('manifest shard hashes', m_fixed['shardSha256']['001.json.gz'] == new_hash
          and m_fixed['shardSha256']['2ca.json.gz'] == m_old['shardSha256']['2ca.json.gz'])
    check('manifest counts and supplement', m_fixed['counts']['systems'] == m_old['counts']['systems'] + 2
          and m_fixed['counts']['systemsFromPopulated'] == 2 and m_fixed['supplement']['systems'] == 2
          and m_fixed['dailyDigestSha256'] == m_old['dailyDigestSha256'])
    check('receipt and manifest backup written', any(n.startswith('RECEIPT-') for n in os.listdir(fixed))
          and any(n.startswith('manifest.json.bak-') for n in os.listdir(fixed)))
    check('source pack unchanged', json.load(open(os.path.join(old, 'manifest.json'))) == m_old
          and not os.path.exists(os.path.join(old, 'shards', '001.json.gz')))
    r = tool('supplement_pack_systems.py', '--pack', old, '--populated', pop, '--out', fixed, '--allow-other-dump')
    check('supplement refuses to overwrite', r.returncode != 0)
    # Shipping: a delta against the pack the host has, applied over the host's copy (which holds later additions of its own).
    host, shipped, delta = os.path.join(d, 'host-old'), os.path.join(d, 'host-new'), os.path.join(d, 'delta.tar.gz')
    shutil.copytree(old, host)
    with open(os.path.join(host, 'space-sites.json'), 'w') as f:
        f.write('{"host":"only"}')
    r = tool('pack_delta.py', 'make', '--old', old, '--new', fixed, '--out', delta)
    made = json.loads(r.stdout) if r.returncode == 0 else {}
    check('delta holds the new shard, manifest, its backup and the receipt only', made.get('files') == 4)
    r = tool('pack_delta.py', 'apply', '--base', host, '--delta', delta, '--out', shipped)
    check('delta applies: ' + r.stderr[-200:], r.returncode == 0)
    check('applied pack equals the supplemented pack plus host files',
          shard_text(shipped, '001.json.gz') == shard_text(fixed, '001.json.gz')
          and open(os.path.join(shipped, 'manifest.json'), 'rb').read() == open(os.path.join(fixed, 'manifest.json'), 'rb').read()
          and os.path.exists(os.path.join(shipped, 'space-sites.json')))
    check('applied pack covers the digest', tool('verify_pack_coverage.py', '--pack', shipped).returncode == 0)
    check('apply refuses to overwrite', tool('pack_delta.py', 'apply', '--base', host, '--delta', delta, '--out', shipped).returncode != 0)
print(f'{failures} failures'); sys.exit(1 if failures else 0)
