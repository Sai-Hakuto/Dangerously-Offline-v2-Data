"""Build an offline economy pack from Spansh community dumps (stdlib only).

usage: py build_economy_pack.py --stations galaxy_stations.json.gz [--populated galaxy_populated.json.gz]
                                --out <new pack dir> [--limit-systems N]

Output (written to <out>.tmp, renamed atomically when complete):
  manifest.json            sources (name, size, sha256 of the first 64 MiB, mtime), counts, build time,
                           shardSha256 {"XXX.json.gz": sha256}
  commodities.json         {commodityId: {symbol, name, category, markets, supplyMarkets, demandMarkets,
                            buyMin, buyMax, buyMean, sellMin, sellMax, sellMean}}
  factions.json            galaxy-wide faction index {name: {home, systems, controlsHome, rule}} (build_faction_index.py;
                           home system = LOCAL POLICY), its sha256 in manifest "factionIndexSha256"
  shards/XXX.json.gz       4096 shards keyed by systemAddress & 0xFFF:
                           {"<systemAddress>": {system fields, "factions": [...], "markets": [...]}}
Systems: every system of the stations dump with at least one station or population > 0, then every system of the
populated dump with population > 0 that the stations dump did not give (its own stations as markets, possibly none: "markets": []).
The daily digest (build_daily_digest.py) lists exactly those populated systems, so every digest system has a shard record
(verify_pack_coverage.py checks a built pack). Without them the server served a populated system the dump knows no
station of as an empty, unpopulated system (economy-20261029b: 18,916 of 154,498 digest systems).
Market record: {"marketId", "name", "type", "distance", "pads": [l,m,s], "services", "economies",
  "primaryEconomy", "government", "controllingFaction", "controllingFactionState", "updateTime",
  "marketUpdateTime", "commodities": [[commodityId, supply, demand, buyPrice, sellPrice], ...],
  "prohibited": [commodityId, ...], "shipyard": [shipId, ...], "outfitting": [moduleId, ...]}
All ids are kept as integers parsed exactly by Python (no float rounding) and written as JSON integers;
consumers must read them as UInt64.
"""
import argparse, gzip, hashlib, json, os, shutil, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_faction_index import FactionIndex, write_index

SHARDS = 4096

def stream(path):
    """Yield one system dict per line of a Spansh '[\n{...},\n...\n]' dump."""
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line in ('[', ']'):
                continue
            if line.endswith(','):
                line = line[:-1]
            yield json.loads(line)

def head_hash(path, limit=64 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        h.update(f.read(limit))
    return h.hexdigest()

def source_info(path):
    st = os.stat(path)
    return {"file": os.path.basename(path), "bytes": st.st_size, "mtime": int(st.st_mtime), "sha256First64MiB": head_hash(path)}

def shard_sha256(directory):
    out = {}
    for name in sorted(os.listdir(directory)):
        h = hashlib.sha256()
        with open(os.path.join(directory, name), 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                h.update(chunk)
        out[name] = h.hexdigest()
    return out

def system_fields(s):
    c = s.get('coords') or {}
    return {"name": s.get('name'), "coords": [c.get('x'), c.get('y'), c.get('z')],
            "allegiance": s.get('allegiance'), "government": s.get('government'),
            "primaryEconomy": s.get('primaryEconomy'), "secondaryEconomy": s.get('secondaryEconomy'),
            "security": s.get('security'), "population": s.get('population'), "date": s.get('date'), **power_fields(s)}

def power_fields(s):
    """Powerplay members of a Spansh system (galaxy_populated carries them; absent members stay null/empty)."""
    return {"controllingPower": s.get('controllingPower'), "powerState": s.get('powerState'),
            "powers": [p for p in s.get('powers') or [] if isinstance(p, str)]}

def faction_fields(s):
    out = []
    for f in s.get('factions') or []:
        out.append({"name": f.get('name'), "allegiance": f.get('allegiance'), "government": f.get('government'),
                    "influence": f.get('influence'), "state": f.get('state'),
                    "activeStates": [x.get('state') for x in f.get('activeStates') or [] if isinstance(x, dict)],
                    "pendingStates": [x.get('state') for x in f.get('pendingStates') or [] if isinstance(x, dict)],
                    "recoveringStates": [x.get('state') for x in f.get('recoveringStates') or [] if isinstance(x, dict)]})
    cf = s.get('controllingFaction') or {}
    return out, ({"name": cf.get('name'), "state": cf.get('state'), "government": cf.get('government'),
                  "allegiance": cf.get('allegiance')} if cf else None)

def all_stations(s):
    for st in s.get('stations') or []:
        yield st
    for b in s.get('bodies') or []:
        for st in b.get('stations') or []:
            yield st

def market_record(st, stats):
    pads = st.get('landingPads') or {}
    m = st.get('market') or {}
    rows = []
    for c in m.get('commodities') or []:
        cid = c.get('commodityId')
        if not isinstance(cid, int):
            continue
        supply, demand = int(c.get('supply') or 0), int(c.get('demand') or 0)
        buy, sell = int(c.get('buyPrice') or 0), int(c.get('sellPrice') or 0)
        rows.append([cid, supply, demand, buy, sell])
        a = stats.setdefault(cid, {"symbol": c.get('symbol'), "name": c.get('name'), "category": c.get('category'),
                                   "markets": 0, "supplyMarkets": 0, "demandMarkets": 0,
                                   "buyMin": None, "buyMax": None, "buySum": 0, "sellMin": None, "sellMax": None, "sellSum": 0})
        a["markets"] += 1
        if buy > 0 and supply > 0:
            a["supplyMarkets"] += 1; a["buySum"] += buy
            a["buyMin"] = buy if a["buyMin"] is None else min(a["buyMin"], buy)
            a["buyMax"] = buy if a["buyMax"] is None else max(a["buyMax"], buy)
        if sell > 0 and demand > 0:
            a["demandMarkets"] += 1; a["sellSum"] += sell
            a["sellMin"] = sell if a["sellMin"] is None else min(a["sellMin"], sell)
            a["sellMax"] = sell if a["sellMax"] is None else max(a["sellMax"], sell)
    prohibited = []
    for p in m.get('prohibitedCommodities') or []:
        if isinstance(p, dict) and isinstance(p.get('commodityId'), int):
            prohibited.append(p['commodityId'])
        elif isinstance(p, str):
            prohibited.append(p)
    return {"marketId": st.get('id'), "name": st.get('name'), "type": st.get('type'),
            "distance": st.get('distanceToArrival'),
            "pads": [pads.get('large', 0), pads.get('medium', 0), pads.get('small', 0)],
            "services": st.get('services') or [], "economies": st.get('economies') or {},
            "primaryEconomy": st.get('primaryEconomy'), "government": st.get('government'),
            "controllingFaction": st.get('controllingFaction'), "controllingFactionState": st.get('controllingFactionState'),
            "updateTime": st.get('updateTime'), "marketUpdateTime": m.get('updateTime'),
            "commodities": rows, "prohibited": prohibited,
            "shipyard": [x.get('shipId') for x in (st.get('shipyard') or {}).get('ships') or [] if isinstance(x, dict) and isinstance(x.get('shipId'), int)],
            "outfitting": [x.get('moduleId') for x in (st.get('outfitting') or {}).get('modules') or [] if isinstance(x, dict) and isinstance(x.get('moduleId'), int)]}

def populated(s):
    """Population > 0 (the daily digest's full-row rule, build_daily_digest.classify)."""
    population = s.get('population')
    return isinstance(population, int) and not isinstance(population, bool) and population > 0

def populated_only_record(s, stats):
    """(address, shard record) of a populated-dump system that the stations dump lacks: population > 0, its own stations
    as markets (possibly none), its own factions and Powerplay members. None without a valid address or a population.
    The record has the same members, in the same order, as a stations-dump record."""
    addr = s.get('id64')
    if not isinstance(addr, int) or isinstance(addr, bool) or addr <= 0 or not populated(s):
        return None
    markets = [market_record(st, stats) for st in all_stations(s) if isinstance(st.get('id'), int)]
    rec = system_fields(s)
    rec["factions"], rec["controllingFaction"] = faction_fields(s)
    rec["markets"] = markets
    return addr, rec

def build(args):
    out, tmp = os.path.abspath(args.out), os.path.abspath(args.out) + '.tmp'
    if os.path.exists(out):
        sys.exit(f"refusing to overwrite existing pack {out}")
    if os.path.exists(tmp):
        sys.exit('The staging directory already exists. Choose a new output path.')
    os.makedirs(os.path.join(tmp, 'parts'))
    started = time.time()
    factions, index = {}, FactionIndex()
    if args.populated:
        for i, s in enumerate(stream(args.populated)):
            f, cf = faction_fields(s)
            factions[s['id64']] = (f, cf, power_fields(s))
            index.add(s)
            if args.limit_systems and i + 1 >= args.limit_systems:
                break
    parts, written = {}, set()
    stats = {}
    counts = {"systems": 0, "markets": 0, "marketsWithCommodities": 0, "commodityRows": 0,
              "systemsFromPopulated": 0, "systemsWithoutMarkets": 0}

    def emit(addr, rec):
        markets = rec["markets"]
        written.add(addr)
        counts["systems"] += 1; counts["markets"] += len(markets)
        counts["systemsWithoutMarkets"] += 0 if markets else 1
        counts["marketsWithCommodities"] += sum(1 for m in markets if m["commodities"])
        counts["commodityRows"] += sum(len(m["commodities"]) for m in markets)
        shard = addr & (SHARDS - 1)
        fh = parts.get(shard)
        if fh is None:
            fh = parts[shard] = open(os.path.join(tmp, 'parts', f'{shard:03x}.jsonl'), 'a', encoding='utf-8')
        fh.write(json.dumps([addr, rec], separators=(',', ':'), ensure_ascii=False) + '\n')
        if len(parts) > 512:  # bound open handles
            for h in parts.values(): h.close()
            parts.clear()

    try:
        for i, s in enumerate(stream(args.stations)):
            addr = s.get('id64')
            if not isinstance(addr, int):
                continue
            markets = [market_record(st, stats) for st in all_stations(s) if isinstance(st.get('id'), int)]
            if not markets and not populated(s):  # a populated system without stations is kept (the digest lists it)
                continue
            rec = system_fields(s)
            f, cf, power = factions.get(addr) or (*faction_fields(s), power_fields(s))
            if not args.populated:
                index.add(s)
            rec.update(power)
            rec["factions"], rec["controllingFaction"], rec["markets"] = f, cf, markets
            emit(addr, rec)
            if args.limit_systems and i + 1 >= args.limit_systems:
                break
        # Populated systems the stations dump does not give (no station known to it): the daily digest lists them, so the
        # pack must too, or the server serves them as empty systems. Their markets come from their own record (usually none).
        if args.populated:
            for i, s in enumerate(stream(args.populated)):
                if s.get('id64') not in written and (made := populated_only_record(s, stats)) is not None:
                    emit(*made)
                    counts["systemsFromPopulated"] += 1
                if args.limit_systems and i + 1 >= args.limit_systems:
                    break
    finally:
        for h in parts.values(): h.close()
    os.makedirs(os.path.join(tmp, 'shards'))
    for name in sorted(os.listdir(os.path.join(tmp, 'parts'))):
        shard = {}
        with open(os.path.join(tmp, 'parts', name), encoding='utf-8') as f:
            for line in f:
                addr, rec = json.loads(line)
                shard[str(addr)] = rec
        with gzip.open(os.path.join(tmp, 'shards', name.replace('.jsonl', '.json.gz')), 'wt', encoding='utf-8', compresslevel=6) as g:
            json.dump(shard, g, separators=(',', ':'), ensure_ascii=False)
    shutil.rmtree(os.path.join(tmp, 'parts'))
    shard_hashes = shard_sha256(os.path.join(tmp, 'shards'))
    commodities = {}
    for cid, a in stats.items():
        commodities[str(cid)] = {"symbol": a["symbol"], "name": a["name"], "category": a["category"],
                                 "markets": a["markets"], "supplyMarkets": a["supplyMarkets"], "demandMarkets": a["demandMarkets"],
                                 "buyMin": a["buyMin"], "buyMax": a["buyMax"],
                                 "buyMean": round(a["buySum"] / a["supplyMarkets"]) if a["supplyMarkets"] else None,
                                 "sellMin": a["sellMin"], "sellMax": a["sellMax"],
                                 "sellMean": round(a["sellSum"] / a["demandMarkets"]) if a["demandMarkets"] else None}
    with open(os.path.join(tmp, 'commodities.json'), 'w', encoding='utf-8') as f:
        json.dump(commodities, f, separators=(',', ':'), ensure_ascii=False, sort_keys=True)
    faction_index = index.result()
    faction_sha = write_index(tmp, faction_index)
    manifest = {"format": "edo-economy-pack/1", "shards": SHARDS, "shardKey": "systemAddress & 0xFFF",
                "builtUnix": int(time.time()), "buildSeconds": round(time.time() - started, 1),
                "sources": {"stations": source_info(args.stations), **({"populated": source_info(args.populated)} if args.populated else {})},
                "limitSystems": args.limit_systems or None, "counts": counts, "commodityCount": len(commodities),
                "shardSha256": shard_hashes, "factionIndexSha256": faction_sha, "factionIndexCounts": faction_index["counts"]}
    with open(os.path.join(tmp, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=1)
    os.rename(tmp, out)
    print(json.dumps(manifest["counts"]), manifest["commodityCount"], "commodities,", manifest["buildSeconds"], "s")

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--stations', required=True)
    ap.add_argument('--populated')
    ap.add_argument('--out', required=True)
    ap.add_argument('--limit-systems', type=int, default=0)
    build(ap.parse_args())
