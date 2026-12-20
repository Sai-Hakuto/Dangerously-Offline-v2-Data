"""Synthetic checks for build_synthetic_players.py. Run: py test_build_synthetic_players.py (exit 0 = pass)."""
import collections, gzip, hashlib, json, os, random, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_synthetic_players as b

failures = 0
def check(name, ok):
    global failures
    print(('ok   ' if ok else 'FAIL ') + name); failures += 0 if ok else 1

def market(mid, mtype='Outpost', name='Some Port'):
    return {"marketId": mid, "name": name, "type": mtype}

def write_pack(root):
    """1203 colonised systems, 5 old systems, 3 claim candidates (ship only, pop 0), carriers in two hubs. All invented."""
    os.makedirs(os.path.join(root, 'shards'))
    shards = collections.defaultdict(dict)
    def add(addr, coords, population, markets):
        shards[addr & 0xFFF][str(addr)] = {"name": f"S{addr}", "coords": coords, "population": population, "markets": markets}
    for i in range(1203):
        add(10_000 + i, [i % 40, (i // 40) % 30, i // 1200], 100, [market(3_950_000_000 + i)])
    for i in range(5):
        add(50_000 + i, [100 + i, 0, 0], 10 ** 9, [market(128_000_000 + i, 'Coriolis Starport'),
                                                   *[market(3_700_000_000 + i * 50 + k, b.CARRIER_TYPE, f'R{i}{k}-AAA') for k in range(30)]])
    for i in range(3):
        add(60_000 + i, [0, 0, 50 + i], 0, [market(3_960_000_000 + i, 'Planetary Outpost', 'System Colonisation Ship ' + str(i)),
                                            market(3_961_000_000 + i, 'Space Construction Depot', 'Orbital Construction Site: X')])
    add(70_000, None, 100, [market(3_970_000_000)])  # no coordinates: never used
    hashes = {}
    for key, systems in shards.items():
        data = gzip.compress(json.dumps(systems).encode('utf-8'), mtime=0)
        name = f'{key:03x}.json.gz'
        with open(os.path.join(root, 'shards', name), 'wb') as f:
            f.write(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    with open(os.path.join(root, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump({"format": "edo-economy-pack/1", "shards": 4096, "shardSha256": hashes, "dailyDigestSha256": "d" * 64}, f)

def run(pack, *more):
    return subprocess.run([sys.executable, '-I', os.path.join(HERE, 'build_synthetic_players.py'), '--pack', pack,
                           '--built-unix', '1793000000', *more], capture_output=True, text=True)

def load(path):
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        return json.load(f)

with tempfile.TemporaryDirectory() as d:
    pack = os.path.join(d, 'pack'); write_pack(pack)
    first = run(pack)
    check('builder exits 0: ' + first.stderr[-300:], first.returncode == 0)
    syn = os.path.join(pack, 'synthetic')
    with open(os.path.join(syn, 'manifest.json'), 'rb') as f:
        manifest_bytes = f.read()
    manifest = json.loads(manifest_bytes)
    with open(os.path.join(pack, 'manifest.json'), encoding='utf-8') as f:
        pack_manifest = json.load(f)
    check('pack manifest names synthetic/manifest.json',
          pack_manifest.get('syntheticPlayersSha256') == hashlib.sha256(manifest_bytes).hexdigest())
    check('other pack manifest keys are preserved', pack_manifest.get('dailyDigestSha256') == 'd' * 64 and 'shardSha256' in pack_manifest)
    check('previous pack manifest kept as a backup', any(n.startswith('manifest.json.bak-') for n in os.listdir(pack)))
    for name, sha in manifest['files'].items():
        with open(os.path.join(syn, name), 'rb') as f:
            check('file hash ' + name, hashlib.sha256(f.read()).hexdigest() == sha)
    counts = manifest['counts']
    check('claimed = the ship-only, unpopulated candidates', counts['claimed'] == 3 and counts['claimedCandidates'] == 3 and counts['initial'] == 1)
    pages = [load(os.path.join(syn, f'established-{i:03d}.json.gz')) for i in range(manifest['establishedPages'])]
    rows = [r for p in pages for r in p]
    check('paging contract: 1000 rows then the remainder', [len(p) for p in pages] == [1000, 203] and manifest['pageSize'] == 1000)
    check('established = colonised minus claimed (old systems, no-coords systems excluded)', len(rows) == 1203)
    addresses = [r['starsystem_address'] for r in rows]
    check('established addresses unique and only colony-era systems', len(set(addresses)) == len(addresses)
          and all(10_000 <= a < 11_203 for a in addresses))
    claimed = load(os.path.join(syn, 'claimed.json.gz'))['rows']
    check('claimed rows do not overlap established', not ({r['starsystem_address'] for r in claimed} & set(addresses)))
    check('established row shape matches the capture', list(rows[0]) == ["commander_id", "architect_name", "starsystem_address", "status",
          "status_updated", "beacon_body_site_ua", "initial_station_body_address", "initial_station_construction_timeout", "beacon_drop_timeout",
          "colonisation_megaship_market_id", "colonisation_megaship_arrival", "has_unused_construction_slots", "has_inprogress_construction_slots"])
    check('established nullable fields null, body 0', all(r['beacon_body_site_ua'] is None and r['initial_station_body_address'] == 0
          and r['status'] == 'STATUS_ESTABLISHED' for r in rows))
    lo, hi = b.RANGES['commanderId']
    check('commander ids in the reserved synthetic range', all(lo <= r['commander_id'] <= hi for r in rows + claimed))
    check('architect names 1..50 chars', all(1 <= len(r['architect_name']) <= 50 for r in rows + claimed))
    check('status_updated within [epoch, build time]', all(b.EPOCH <= r['status_updated'] <= 1793000000 for r in rows))
    per = collections.Counter(collections.Counter(r['commander_id'] for r in rows).values())
    check('systems per commander is heavy-tailed (1 most common)', per.most_common(1)[0][0] == 1)
    check('claimed timeline offsets fit the capture windows', all(c['age'] >= 0 and c['beaconDelay'] <= 86400
          and c['initial_station_body_address'] & 0x7FFFFFFFFFFFFF == c['starsystem_address'] for c in claimed))
    check('deployed megaship = the pack ship market id; initial has none', all(
          (3_960_000_000 <= c['colonisation_megaship_market_id'] < 3_960_000_003) if c['status'] == 'STATUS_DEPLOYED'
          else c['colonisation_megaship_market_id'] is None for c in claimed))
    check('deployed construction deadline still ahead at build time', all(c['age'] < c['beaconDelay'] + b.CONSTRUCTION_AFTER_BEACON
          for c in claimed if c['status'] == 'STATUS_DEPLOYED'))
    carriers = load(os.path.join(syn, 'carriers.json.gz'))
    cs = carriers['carriers']
    check('carriers placed only in real carrier hubs', cs and all(50_000 <= x['system'] < 50_005 for x in cs))
    check('carrier ids and market ids in reserved ranges', all(b.RANGES['carrierId'][0] <= x['id'] <= b.RANGES['carrierId'][1]
          and b.RANGES['carrierMarketId'][0] <= x['marketId'] <= b.RANGES['carrierMarketId'][1] for x in cs))
    check('no real callsign reused', not any(x['callsign'].startswith('R') and x['callsign'].endswith('-AAA') for x in cs))
    check('owners and squadrons in reserved ranges', all(b.RANGES['userId'][0] <= o['userId'] <= b.RANGES['userId'][1]
          and lo <= o['cmdrId'] <= hi for o in carriers['owners'])
          and all(b.RANGES['squadronId'][0] <= s['id'] <= b.RANGES['squadronId'][1] for s in carriers['squadrons']))
    check('carrier vanity names fit 24 chars', all(len(x['vanityName']) <= 24 for x in cs))
    check('every real carrier hub keeps at least one synthetic carrier', {x['system'] for x in cs} == set(range(50_000, 50_005)))
    check('nameplate options index the catalogue', all(0 <= x['loadout']['Nameplate'] < len(b.CATALOGUE['Nameplate']) for x in cs))

    data_hashes = dict(manifest['files'])
    second = run(pack)
    with open(os.path.join(syn, 'manifest.json'), encoding='utf-8') as f:
        check('rebuild with the same seed and build time is byte-identical', second.returncode == 0 and json.load(f)['files'] == data_hashes)
    check('previous synthetic/ kept as a backup', any(n.startswith('synthetic.bak-') for n in os.listdir(pack)))
    third = run(pack, '--seed', '7', '--dry-run')
    check('dry run writes nothing', third.returncode == 0 and json.loads(third.stdout)['counts']['established'] == 1203)
    with open(os.path.join(syn, 'manifest.json'), encoding='utf-8') as f:
        check('dry run left the installed seed', json.load(f)['seed'] == 20261026)
    fourth = run(pack, '--established-pages', '3')
    with open(os.path.join(syn, 'manifest.json'), encoding='utf-8') as f:
        paged = json.load(f)
    sizes = [len(load(os.path.join(syn, f'established-{i:03d}.json.gz'))) for i in range(paged['establishedPages'])]
    check('--established-pages splits into that many pages', fourth.returncode == 0 and paged['pageSize'] == 401
          and sizes == [401, 401, 401] and paged['establishedPages'] == 3)
    check('established page size never exceeds 1000', b.established_page_size(5000, 2) == 1000
          and b.established_page_size(117668, 148) == 796 and -(-117668 // 796) == 148)

# Real-name rejection: a name the generator would produce is refused when it is in the exclusion set.
probe = b.Names(random.Random(5), set()).commander()
names = b.Names(random.Random(5), {probe.casefold()})
check('excluded names are never emitted', names.commander().casefold() != probe.casefold() and names.rejected == 1)
check('tail exponent reproduces the official tail mean', abs(sum(k * k ** -b.tail_exponent() for k in range(7, 528))
      / sum(k ** -b.tail_exponent() for k in range(7, 528)) - b.TAIL_MEAN) < 0.01)

print('FAILED' if failures else 'PASSED', failures)
sys.exit(1 if failures else 0)
