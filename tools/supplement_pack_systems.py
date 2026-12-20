"""Add the populated systems an existing economy pack lacks to a copy of it (stdlib only).

usage: py supplement_pack_systems.py --pack <existing pack> --populated galaxy_populated.json.gz --out <new pack dir>
                                     [--allow-other-dump] [--dry-run]

Packs built before the populated-systems fix of build_economy_pack.py hold only the stations dump's systems with a
station, so every populated system the dump knows no station of has no shard record and is served as an empty system
(economy-20261029b: 18,916 of the 154,498 daily-digest systems). This tool gives a pack those records without a full
rebuild:

  1. copies <pack> to <out>.tmp (the source pack is only read);
  2. streams the populated dump (it must be the pack's own source: same size and first-64-MiB sha256 as the manifest's
     sources.populated, unless --allow-other-dump) and makes the record of every system with population > 0 that has no
     shard record with the fixed builder's populated_only_record (the same record the fixed builder writes, except for a
     system the stations dump lists populated without stations: the builder takes its system fields from the stations
     dump, this tool from the populated dump; none such was missing from economy-20261029b);
  3. appends those records to the end of their shard's JSON object (every existing record keeps its bytes; a shard that
     did not exist is created), writes the shard (gzip, mtime 0) and its new sha256 into manifest shardSha256;
  4. updates manifest counts (systems, markets, rows; systemsFromPopulated, systemsWithoutMarkets) and records
     "supplement" {from, systems, builtUnix}; the source manifest is kept as manifest.json.bak-<unix>;
  5. runs verify_pack_coverage on the result and renames <out>.tmp to <out> only when every digest system has a record;
  6. writes RECEIPT-<yyyymmdd>-coverage.json.

Unchanged: the daily digest, factions.json (built from the whole populated dump already), commodities.json (statistics
over the stations dump's markets; the few added markets are not counted), overlay/, synthetic/, survey/, bodysites/.
--dry-run streams the dump and prints what would be added (per shard and in total) without writing anything.
"""
import argparse, datetime, gzip, hashlib, io, json, os, shutil, subprocess, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_economy_pack import SHARDS, head_hash, populated_only_record, stream
from verify_pack_coverage import coverage, shard_addresses


def gz(raw):
    out = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=out, mtime=0, compresslevel=6) as f:
        f.write(raw)
    return out.getvalue()


def entry(addr, rec):
    return json.dumps(str(addr)) + ':' + json.dumps(rec, separators=(',', ':'), ensure_ascii=False)


def appended(old, entries):
    """The shard JSON text with entries added at the end of its object; old is None for a new shard."""
    tail = ','.join(entries).encode('utf-8')
    if old is None:
        return b'{' + tail + b'}'
    old = old.rstrip()
    if not old.startswith(b'{') or not old.endswith(b'}'):
        raise ValueError('shard is not one JSON object')
    return old[:-1] + (b',' if old != b'{}' and len(old) > 2 else b'') + tail + b'}'


def builder_commit():
    try:
        r = subprocess.run(['git', '-C', HERE, 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=30)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def main(args):
    pack, out = os.path.abspath(args.pack), os.path.abspath(args.out)
    tmp = out + '.tmp'
    with open(os.path.join(pack, 'manifest.json'), encoding='utf-8') as f:
        manifest = json.load(f)
    if manifest.get('format') != 'edo-economy-pack/1' or manifest.get('shards') != SHARDS:
        sys.exit('not an edo-economy-pack/1 pack with 4096 shards: ' + pack)
    if not args.dry_run and os.path.exists(out):
        sys.exit(f'refusing to overwrite existing pack {out}')
    source = (manifest.get('sources') or {}).get('populated')
    st = os.stat(args.populated)
    same = source is not None and source.get('bytes') == st.st_size and source.get('sha256First64MiB') == head_hash(args.populated)
    if not same and not args.allow_other_dump:
        sys.exit('the populated dump is not the pack\'s own source (manifest sources.populated); pass --allow-other-dump to use it anyway')
    started = time.time()
    shard_dir = os.path.join(pack, 'shards')
    known = set()
    for name in os.listdir(shard_dir):
        if name.endswith('.json.gz'):
            known.update(shard_addresses(os.path.join(shard_dir, name)))
    pending, added = {}, {"systems": 0, "markets": 0, "marketsWithCommodities": 0, "commodityRows": 0, "systemsWithoutMarkets": 0}
    for s in stream(args.populated):
        if s.get('id64') in known or (made := populated_only_record(s, {})) is None:
            continue
        addr, rec = made
        known.add(addr)
        markets = rec['markets']
        pending.setdefault(f'{addr & (SHARDS - 1):03x}.json.gz', []).append(entry(addr, rec))
        added["systems"] += 1; added["markets"] += len(markets); added["systemsWithoutMarkets"] += 0 if markets else 1
        added["marketsWithCommodities"] += sum(1 for m in markets if m["commodities"])
        added["commodityRows"] += sum(len(m["commodities"]) for m in markets)
    print(json.dumps({"add": added, "shards": len(pending), "newShards": sum(1 for n in pending if not os.path.exists(os.path.join(shard_dir, n))),
                      "seconds": round(time.time() - started, 1)}))
    if args.dry_run:
        return 0
    if os.path.exists(tmp):
        sys.exit('The staging directory already exists. Choose a new output path.')
    shutil.copytree(pack, tmp)
    hashes = dict(manifest.get('shardSha256') or {})
    for name, entries in sorted(pending.items()):
        path = os.path.join(tmp, 'shards', name)
        old = None
        if os.path.exists(path):
            with open(path, 'rb') as f:
                old = gzip.decompress(f.read())
        raw = appended(old, entries)
        json.loads(b'{' + ','.join(entries).encode('utf-8') + b'}')  # the added part alone is valid JSON
        data = gz(raw)
        with open(path + '.new', 'wb') as f:
            f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(path + '.new', path)
        hashes[name] = hashlib.sha256(data).hexdigest()
    stamp = int(time.time())
    shutil.copy2(os.path.join(tmp, 'manifest.json'), os.path.join(tmp, f'manifest.json.bak-{stamp}'))
    counts = dict(manifest.get('counts') or {})
    for key in ("systems", "markets", "marketsWithCommodities", "commodityRows", "systemsWithoutMarkets"):
        counts[key] = counts.get(key, 0) + added[key]
    counts["systemsFromPopulated"] = counts.get("systemsFromPopulated", 0) + added["systems"]
    manifest["counts"], manifest["shardSha256"] = counts, dict(sorted(hashes.items()))
    manifest["supplement"] = {"tool": "supplement_pack_systems.py", "from": os.path.basename(pack), "systems": added["systems"],
                              "markets": added["markets"], "builtUnix": stamp}
    manifest_bytes = json.dumps(manifest, indent=1).encode('utf-8')
    with open(os.path.join(tmp, 'manifest.json'), 'wb') as f:
        f.write(manifest_bytes); f.flush(); os.fsync(f.fileno())
    if not manifest.get('dailyDigestSha256'):
        sys.exit(f'the pack has no daily digest to verify coverage against; {tmp} kept for inspection')
    result = coverage(tmp)
    if result['missing']:
        sys.exit(f"{len(result['missing'])} digest systems still have no record (e.g. {result['missing'][:5]}); {tmp} kept for inspection")
    receipt = {
        "format": "edo-pack-receipt/1", "pack": os.path.basename(out),
        "from": f"copy of {os.path.basename(pack)} (digest/, factions.json, commodities.json, overlay/, synthetic/, survey/, bodysites/ unchanged)",
        "change": (f"shards: {added['systems']} populated systems the stations dump gives no station of added from the populated dump "
                   f"({added['systemsWithoutMarkets']} without markets, {added['markets']} markets) to {len(pending)} shards; existing records byte-identical. "
                   "manifest counts and shardSha256 updated, supplement recorded; commodities.json statistics do not count the added markets."),
        "builders": {"tool": "tools/supplement_pack_systems.py", "commit": builder_commit()},
        "sources": {"pack": os.path.basename(pack), "populated": {"file": os.path.basename(args.populated), "bytes": st.st_size,
                                                                    "sameAsPackSource": same}},
        "manifestSha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "verified": {"tool": "verify_pack_coverage.py", "digestSystems": result['digestSystems'], "shardSystems": result['shardSystems'],
                     "missing": 0, "shardOnly": result['shardOnly']},
        "seconds": round(time.time() - started, 1),
    }
    day = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime('%Y%m%d')
    with open(os.path.join(tmp, f'RECEIPT-{day}-coverage.json'), 'w', encoding='utf-8') as f:
        json.dump(receipt, f, indent=1)
    os.rename(tmp, out)
    print(json.dumps(receipt["verified"]), receipt["seconds"], 's ->', out)
    return 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--pack', required=True)
    ap.add_argument('--populated', required=True)
    ap.add_argument('--out', default='')
    ap.add_argument('--allow-other-dump', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    if not a.dry_run and not a.out:
        ap.error('--out is required unless --dry-run')
    sys.exit(main(a))
