"""Build the survey-bodies part (survey/) of an economy pack from a Spansh galaxy_populated dump (stdlib only).

usage: py build_survey_bodies.py --populated galaxy_populated.json.gz [--stations galaxy_stations.json.gz] --pack <pack dir>

The server answers GET /2.0/elite/survey/info (the system map's "known bodies" list) from these files: every listed body
is served as basic knowledge (bitmask 1) with EMPTY discoverer / mapper / visitor members. Only body ids are written here;
no names, no discoverer or mapper credit, no player data.

Writes (atomically: a new directory replaces <pack>/survey, the old one is kept as survey.bak-<unix>):
  survey/manifest.json     {"format": "edo-survey-bodies/1", "shards": 256, "shardKey": "systemAddress & 0xFF",
                            "systems", "bodies", "builtUnix", "source": {...}, "policy", "files": {"<file>": sha256}}
  survey/bodies-XX.json.gz {"format": "edo-survey-bodies-shard/1", "shard": N, "systems": {"<address>": [bodyId, ...]}}
                            bodyIds ascending, distinct, 0..511 (body address = bodyId << 55 | systemAddress)
and records sha256(survey/manifest.json) in <pack>/manifest.json under "surveyBodiesSha256" (previous manifest kept as
manifest.json.bak-<unix>; nothing else in the pack is touched). Gzip members carry mtime 0 (byte-identical rebuilds).

Selection (LOCAL POLICY): every dump system with a valid id64 and at least one body with an integer bodyId in 0..511.
The populated dump wins; the optional stations dump only adds systems the populated dump lacks.
"""
import argparse, gzip, hashlib, io, json, os, shutil, sys, time

FORMAT, SHARD_FORMAT = 'edo-survey-bodies/1', 'edo-survey-bodies-shard/1'
SHARDS = 256
MAX_BODY = 511
POLICY = ("LOCAL POLICY: systems = dump systems with at least one body id; served as basic knowledge (bitmask 1) with no "
          "discoverer, mapper or visitor credit; the commander's own multiscans are merged by the server.")

def stream(path):
    """Yield one system dict per line of a Spansh '[\\n{...},\\n...\\n]' dump (whole line parsed: bodies are needed)."""
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line in ('[', ']'):
                continue
            if line.endswith(','):
                line = line[:-1]
            yield json.loads(line)

def body_ids(system):
    """(address, sorted distinct body ids) or (None, None)."""
    addr = system.get('id64')
    if not isinstance(addr, int) or isinstance(addr, bool) or addr <= 0 or addr >= 1 << 55:
        return None, None
    ids = set()
    for body in system.get('bodies') or []:
        if not isinstance(body, dict):
            continue
        bid = body.get('bodyId')
        if isinstance(bid, int) and not isinstance(bid, bool) and 0 <= bid <= MAX_BODY:
            ids.add(bid)
    return (addr, sorted(ids)) if ids else (None, None)

def gz(document):
    raw = json.dumps(document, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    out = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=out, mtime=0, compresslevel=9) as f:
        f.write(raw)
    return out.getvalue()

def shard_name(n):
    return f'bodies-{n:02x}.json.gz'

def build(systems, source, built_unix):
    """systems: {address: [bodyId, ...]} -> ({file name: bytes}, manifest dict). Every shard file is written (possibly empty)."""
    buckets = [dict() for _ in range(SHARDS)]
    for addr in sorted(systems):
        buckets[addr & (SHARDS - 1)][str(addr)] = systems[addr]
    files = {shard_name(n): gz({"format": SHARD_FORMAT, "shard": n, "systems": buckets[n]}) for n in range(SHARDS)}
    manifest = {"format": FORMAT, "shards": SHARDS, "shardKey": "systemAddress & 0xFF", "systems": len(systems),
                "bodies": sum(len(v) for v in systems.values()), "builtUnix": built_unix, "source": source, "policy": POLICY,
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}}
    return files, manifest

def write_file(path, data):
    with open(path, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    return hashlib.sha256(data).hexdigest()

def install(pack, files, manifest, pack_manifest, stamp):
    staging = os.path.join(pack, f'survey.new-{stamp}')
    os.makedirs(staging)
    for name, data in files.items():
        write_file(os.path.join(staging, name), data)
    sha = write_file(os.path.join(staging, 'manifest.json'), json.dumps(manifest, indent=1, ensure_ascii=False).encode('utf-8'))
    target = os.path.join(pack, 'survey')
    if os.path.exists(target):
        backup, n = os.path.join(pack, f'survey.bak-{stamp}'), 1
        while os.path.exists(backup):
            backup, n = os.path.join(pack, f'survey.bak-{stamp}-{n}'), n + 1
        os.replace(target, backup)
    os.replace(staging, target)
    manifest_path = os.path.join(pack, 'manifest.json')
    shutil.copy2(manifest_path, manifest_path + f'.bak-{stamp}')
    pack_manifest['surveyBodiesSha256'] = sha
    tmp = manifest_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(pack_manifest, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, manifest_path)
    return sha

def main(args):
    pack = os.path.abspath(args.pack)
    with open(os.path.join(pack, 'manifest.json'), encoding='utf-8') as f:
        pack_manifest = json.load(f)
    if pack_manifest.get('format') != 'edo-economy-pack/1':
        sys.exit('not an economy pack: ' + pack)
    started = time.time()
    systems, source = {}, {}
    for role, path in (('populated', args.populated), ('stations', args.stations)):
        if not path:
            continue
        added = 0
        for i, system in enumerate(stream(path)):
            addr, ids = body_ids(system)
            if addr is not None and (role == 'populated' or addr not in systems):
                systems[addr] = ids; added += 1
            if args.limit_systems and i + 1 >= args.limit_systems:
                break
        st = os.stat(path)
        source[role] = {"file": os.path.basename(path), "bytes": st.st_size, "mtime": int(st.st_mtime), "rowsAdded": added}
    stamp = int(time.time())
    files, manifest = build(systems, source, stamp)
    sha = install(pack, files, manifest, pack_manifest, stamp)
    print(json.dumps({"systems": manifest["systems"], "bodies": manifest["bodies"], "bytes": sum(len(d) for d in files.values()),
                      "seconds": round(time.time() - started, 1), "surveyBodiesSha256": sha}))

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--populated', required=True)
    ap.add_argument('--stations', default='')
    ap.add_argument('--pack', required=True)
    ap.add_argument('--limit-systems', type=int, default=0)
    main(ap.parse_args())
