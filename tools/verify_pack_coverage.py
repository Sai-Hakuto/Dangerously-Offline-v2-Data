"""Check that every daily-digest system of an economy pack has a shard record (stdlib only, read-only).

usage: py verify_pack_coverage.py --pack <pack dir> [--examples 10] [--json]

The server answers GET /starsystem for a system from its shard record; a digest system without one is served as an
empty, unpopulated system (population 0, no factions) although the galaxy map shows it populated. Packs built before the
populated-systems fix (build_economy_pack.py) lack every populated system that the stations dump knows no station of:
economy-20261029b misses 18,916 of its 154,498 digest systems.

Reads digest/manifest.json and its pages (each verified against the manifest's sha256), then the top-level keys of every
shard file (a scan of the JSON text; a whole large shard is never parsed). The key count must equal the pack manifest's
counts.systems, so a format change that breaks the scan fails loudly instead of reporting false absences.
Exit 0: every digest system has a record. Exit 1: some do not (counts and examples printed). Exit 2: the pack is unusable.
Shard records that are not in the digest (population 0: carriers in empty systems, abandoned stations) are legitimate and
only counted.
"""
import argparse, gzip, hashlib, json, os, re, sys

# A top-level key: the first one follows the opening brace, every later one the closing brace of the previous record.
# Inside a record no numeric key follows "}," (markets and factions are list elements, other members are named).
TOP_KEY = re.compile(rb'(?:^\{|\},)"(\d{1,20})":\{')


def shard_addresses(path):
    with open(path, 'rb') as f:
        data = gzip.decompress(f.read())
    return [int(x) for x in TOP_KEY.findall(data)]


def digest_addresses(pack):
    directory = os.path.join(pack, 'digest')
    with open(os.path.join(directory, 'manifest.json'), 'rb') as f:
        manifest = json.loads(f.read())
    if manifest.get('format') != 'edo-daily-digest/1':
        raise ValueError('digest/manifest.json is not edo-daily-digest/1')
    addresses = []
    for n in range(manifest['pages']):
        name = f'page-{n:03d}.json.gz'
        with open(os.path.join(directory, name), 'rb') as f:
            raw = f.read()
        if hashlib.sha256(raw).hexdigest() != manifest['files'].get(name):
            raise ValueError(f'digest {name} does not match its manifest sha256')
        addresses.extend(row['address'] for row in json.loads(gzip.decompress(raw))['systems'])
    if len(addresses) != manifest['systems']:
        raise ValueError(f"digest pages hold {len(addresses)} systems, the manifest says {manifest['systems']}")
    return addresses


def coverage(pack):
    """{"digestSystems", "shardSystems", "missing": [address, ...], "shardOnly", "missingByShard": {"xxx": n}}."""
    with open(os.path.join(pack, 'manifest.json'), encoding='utf-8') as f:
        manifest = json.load(f)
    if manifest.get('format') != 'edo-economy-pack/1':
        raise ValueError('not an economy pack: ' + pack)
    if not manifest.get('dailyDigestSha256'):
        raise ValueError('the pack has no daily digest (manifest dailyDigestSha256)')
    with open(os.path.join(pack, 'digest', 'manifest.json'), 'rb') as f:
        if hashlib.sha256(f.read()).hexdigest() != manifest['dailyDigestSha256']:
            raise ValueError('digest/manifest.json does not match the pack manifest dailyDigestSha256')
    digest = digest_addresses(pack)
    shards, total = set(), 0
    directory = os.path.join(pack, 'shards')
    for name in sorted(os.listdir(directory)):
        if not name.endswith('.json.gz'):
            continue
        found = shard_addresses(os.path.join(directory, name))
        if any(f'{a & 0xFFF:03x}.json.gz' != name for a in found):
            raise ValueError(f'shard {name} holds a key of another shard: the key scan is not reading top-level keys')
        total += len(found)
        shards.update(found)
    expected = (manifest.get('counts') or {}).get('systems')
    if expected is not None and total != expected:
        raise ValueError(f'the key scan found {total} shard records, the manifest counts.systems is {expected}')
    missing = sorted(a for a in set(digest) if a not in shards)
    by_shard = {}
    for a in missing:
        by_shard[f'{a & 0xFFF:03x}'] = by_shard.get(f'{a & 0xFFF:03x}', 0) + 1
    return {"digestSystems": len(digest), "shardSystems": len(shards), "missing": missing,
            "shardOnly": len(shards - set(digest)), "missingByShard": by_shard}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pack', required=True)
    ap.add_argument('--examples', type=int, default=10)
    ap.add_argument('--json', action='store_true', help='print the whole result (all missing addresses) as JSON')
    args = ap.parse_args()
    try:
        result = coverage(os.path.abspath(args.pack))
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print('unusable pack:', error, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result))
    else:
        missing = result['missing']
        top = sorted(result['missingByShard'].items(), key=lambda kv: -kv[1])[:5]
        print(f"digest {result['digestSystems']}, shard records {result['shardSystems']}, digest systems without a record "
              f"{len(missing)} ({100.0 * len(missing) / max(1, result['digestSystems']):.1f} %), shard-only {result['shardOnly']}")
        if missing:
            print('missing by shard (top 5):', ', '.join(f'{k} {n}' for k, n in top))
            print('examples:', ', '.join(str(a) for a in missing[:args.examples]))
    return 1 if result['missing'] else 0


if __name__ == '__main__':
    sys.exit(main())
