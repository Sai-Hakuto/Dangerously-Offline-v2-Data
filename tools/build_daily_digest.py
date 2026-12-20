"""Build the daily-digest pages (digest/) of an economy pack from a Spansh galaxy_populated dump (stdlib only).

usage: py build_daily_digest.py --populated galaxy_populated.json.gz [--stations galaxy_stations.json.gz] --pack <pack dir>
                               [--page-size 4000]

The server answers GET /2.0/elite/starsystem/dailydigest_part (the galaxy-map allegiance/government/economy/state
summary) from these files; see testing_tools/living-world/backend/DAILY-DIGEST.md in the server repo. The pages hold the
raw Spansh strings; the server maps them to the native enum ids and fills the policy fields, so every id table lives in
one place (C#) and is unit-tested there. Minor-faction ids are resolved by the server from the controlling-faction name
through the pack's faction index (the one FactionIdentity function), never computed here.

Writes (atomically: a new directory replaces <pack>/digest, the old one is kept as digest.bak-<unix>):
  digest/manifest.json   {"format": "edo-daily-digest/1", "pageSize", "pages", "systems", "special", "builtUnix",
                          "factionIndexSha256" (the pack's, or null), "source": {...}, "policy", "files": {"<file>": sha256}}
  digest/page-NNN.json.gz {"format": "edo-daily-digest-page/1", "page": N, "systems": [row, ...]}  rows sorted by address
  digest/special.json.gz  {"format": "edo-daily-digest-special/1", "systems": [{"address", "allegiance"}, ...]}
row = {"address", "allegiance", "government", "primaryEconomy", "secondaryEconomy", "security", "population",
       "coords": [x, y, z], "controllingFaction", "controllingAllegiance", "controllingGovernment", "state"[, "damagedMarkets"]}
       damagedMarkets (only when non-empty) = {"tw_abandoned": n}: n = the system's Ocellus starports whose Spansh station
       state is UnderAttack or Damaged (LOCAL POLICY, see DAMAGED_RULE).
and records sha256(digest/manifest.json) in <pack>/manifest.json under "dailyDigestSha256" (previous manifest kept as
manifest.json.bak-<unix>; shards, shard hashes and factions.json are not touched). Gzip members carry mtime 0, so the
same dump and pack give byte-identical files.

Selection (LOCAL POLICY, see DAILY-DIGEST.md): a "full" row for every system with population > 0 and coordinates; a
"special" row for every unpopulated system whose allegiance is Thargoid or Guardian (the official digest appends such
minimal entries to every page). The populated dump wins; the optional stations dump (the economy pack's other source) only
adds systems the populated dump lacks. It carries no controllingFaction, so such rows have empty controller members.
"""
import argparse, gzip, hashlib, io, json, os, re, shutil, sys, time

FORMAT, PAGE_FORMAT, SPECIAL_FORMAT = 'edo-daily-digest/1', 'edo-daily-digest-page/1', 'edo-daily-digest-special/1'
MAX_PAGES = 1024  # DailyDigestPack.MaximumPages
SPECIAL_ALLEGIANCES = ('Thargoid', 'Guardian')
POLICY = ("LOCAL POLICY: full rows = systems with population > 0 and coords, sorted by systemAddress, pageSize per page; "
          "special rows = unpopulated Thargoid/Guardian systems, appended by the server to every page; damagedMarkets: "
          "tw_abandoned = count of Ocellus Starport stations with state UnderAttack or Damaged; tw_alert never written.")
TRUNCATE_AT = (',"timestamps":', ',"bodies":', ',"stations":')
# damaged_markets (LOCAL POLICY, measured against the captured official digest pages joined with the 2026-10-25 dump):
# "tw_abandoned" is set on exactly the systems with an Ocellus starport in Spansh state UnderAttack or Damaged (5 of 5 official
# tw_abandoned systems; 2 further dump systems match and are unflagged officially). "tw_alert" has no dump signal (its 4 official
# systems carry no station state) and is never written. Other states (DamagedHuman, UnderRepairs, Construction) never match.
DAMAGED_STATES, DAMAGED_TYPES = ('UnderAttack', 'Damaged'), ('Ocellus Starport',)
DAMAGED_RULE = "tw_abandoned = count of Ocellus Starport stations with state UnderAttack or Damaged; tw_alert never written"
DAMAGED_HINT = re.compile(r'"state":\s*"(?:UnderAttack|Damaged)"')
# A truncated parse is used only when it still holds every member the digest reads (else the whole line is parsed).
NEEDED = ('id64', 'population', 'coords', 'allegiance', 'government', 'primaryEconomy', 'secondaryEconomy', 'security')

def stream(path):
    """Yield one system dict per line of a Spansh '[\\n{...},\\n...\\n]' dump. Only the leading system members are parsed
    when the line can be cut before its (large) timestamps/bodies/stations members; otherwise the whole line is parsed."""
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line in ('[', ']'):
                continue
            if line.endswith(','):
                line = line[:-1]
            # A line that may carry a damaged station is parsed whole: its stations member is needed.
            cut = -1 if DAMAGED_HINT.search(line) else min((i for i in (line.find(m) for m in TRUNCATE_AT) if i > 0), default=-1)
            if cut > 0:
                try:
                    head = json.loads(line[:cut] + '}')
                    if all(k in head for k in NEEDED) and ('controllingFaction' in head or '"controllingFaction":' not in line[cut:]):
                        yield head
                        continue
                except ValueError:
                    pass
            yield json.loads(line)

def text(value):
    return value if isinstance(value, str) else ''

def coords(value):
    if isinstance(value, dict):
        value = [value.get('x'), value.get('y'), value.get('z')]
    if isinstance(value, list) and len(value) == 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        return [float(v) for v in value]
    return None

def classify(system):
    """('full', row) | ('special', row) | (None, None) for one Spansh system."""
    addr = system.get('id64')
    if not isinstance(addr, int) or isinstance(addr, bool) or addr <= 0 or addr >= 1 << 55:
        return None, None
    population = system.get('population')
    population = population if isinstance(population, int) and not isinstance(population, bool) and population > 0 else 0
    allegiance = text(system.get('allegiance'))
    if population == 0:
        return ('special', {"address": addr, "allegiance": allegiance}) if allegiance in SPECIAL_ALLEGIANCES else (None, None)
    c = coords(system.get('coords'))
    if c is None:
        return None, None
    cf = system.get('controllingFaction') if isinstance(system.get('controllingFaction'), dict) else {}
    row = {"address": addr, "allegiance": allegiance, "government": text(system.get('government')),
                    "primaryEconomy": text(system.get('primaryEconomy')), "secondaryEconomy": text(system.get('secondaryEconomy')),
                    "security": text(system.get('security')), "population": population, "coords": c,
                    "controllingFaction": text(cf.get('name')), "controllingAllegiance": text(cf.get('allegiance')),
                    "controllingGovernment": text(cf.get('government')), "state": text(cf.get('state'))}
    damaged = damaged_markets(system)
    if damaged:
        row["damagedMarkets"] = damaged
    return 'full', row

def damaged_markets(system):
    """{"tw_abandoned": n} or {} for one Spansh system (see DAMAGED_RULE)."""
    stations = system.get('stations') if isinstance(system.get('stations'), list) else []
    n = sum(1 for s in stations if isinstance(s, dict) and s.get('state') in DAMAGED_STATES and s.get('type') in DAMAGED_TYPES)
    return {"tw_abandoned": n} if n else {}

def gz(document):
    """Deterministic gzip (mtime 0, no file name) of compact UTF-8 JSON."""
    raw = json.dumps(document, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    out = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=out, mtime=0, compresslevel=9) as f:
        f.write(raw)
    return out.getvalue()

def write_file(path, data):
    with open(path, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    return hashlib.sha256(data).hexdigest()

def build(full, special, page_size, faction_sha, source, built_unix):
    """Returns ({file name: bytes}, manifest dict). full/special are dicts keyed by address."""
    rows = [full[a] for a in sorted(full)]
    files = {}
    pages = (len(rows) + page_size - 1) // page_size
    for n in range(pages):
        files[f'page-{n:03d}.json.gz'] = gz({"format": PAGE_FORMAT, "page": n, "systems": rows[n * page_size:(n + 1) * page_size]})
    files['special.json.gz'] = gz({"format": SPECIAL_FORMAT, "systems": [special[a] for a in sorted(special) if a not in full]})
    manifest = {"format": FORMAT, "pageSize": page_size, "pages": pages, "systems": len(rows),
                "damagedMarkets": sum(1 for r in rows if r.get("damagedMarkets")),
                "special": sum(1 for a in special if a not in full), "builtUnix": built_unix, "factionIndexSha256": faction_sha,
                "source": source, "policy": POLICY,
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}}
    return files, manifest

def install(pack, files, manifest, pack_manifest, stamp):
    """Writes digest.new-<stamp>, swaps it in for digest (old kept as digest.bak-<stamp>), then updates manifest.json."""
    staging = os.path.join(pack, f'digest.new-{stamp}')
    os.makedirs(staging)
    for name, data in files.items():
        write_file(os.path.join(staging, name), data)
    manifest_bytes = json.dumps(manifest, indent=1, ensure_ascii=False).encode('utf-8')
    digest_sha = write_file(os.path.join(staging, 'manifest.json'), manifest_bytes)
    target = os.path.join(pack, 'digest')
    if os.path.exists(target):
        backup, n = os.path.join(pack, f'digest.bak-{stamp}'), 1
        while os.path.exists(backup):
            backup, n = os.path.join(pack, f'digest.bak-{stamp}-{n}'), n + 1
        os.replace(target, backup)
    os.replace(staging, target)
    manifest_path = os.path.join(pack, 'manifest.json')
    shutil.copy2(manifest_path, manifest_path + f'.bak-{stamp}')
    pack_manifest['dailyDigestSha256'] = digest_sha
    tmp = manifest_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(pack_manifest, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, manifest_path)
    return digest_sha

def main(args):
    pack = os.path.abspath(args.pack)
    manifest_path = os.path.join(pack, 'manifest.json')
    with open(manifest_path, encoding='utf-8') as f:
        pack_manifest = json.load(f)
    if pack_manifest.get('format') != 'edo-economy-pack/1':
        sys.exit('not an economy pack: ' + pack)
    if not 1 <= args.page_size <= 20000:
        sys.exit('page size must be 1..20000')
    faction_sha = pack_manifest.get('factionIndexSha256')
    if faction_sha is not None:
        with open(os.path.join(pack, 'factions.json'), 'rb') as f:
            if hashlib.sha256(f.read()).hexdigest() != faction_sha:
                sys.exit('factions.json does not match manifest factionIndexSha256')
    started = time.time()
    full, special, source = {}, {}, {}
    for role, path in (('populated', args.populated), ('stations', args.stations)):
        if not path:
            continue
        added = 0
        for i, system in enumerate(stream(path)):
            kind, row = classify(system)
            if kind and (role == 'populated' or (row['address'] not in full and row['address'] not in special)):
                full.pop(row['address'], None); special.pop(row['address'], None)
                (full if kind == 'full' else special)[row['address']] = row
                added += 1
            if args.limit_systems and i + 1 >= args.limit_systems:
                break
        st = os.stat(path)
        source[role] = {"file": os.path.basename(path), "bytes": st.st_size, "mtime": int(st.st_mtime), "rowsAdded": added}
    stamp = int(time.time())
    if (len(full) + args.page_size - 1) // args.page_size > MAX_PAGES:
        sys.exit(f'more than {MAX_PAGES} pages: raise --page-size')
    files, manifest = build(full, special, args.page_size, faction_sha, source, stamp)
    digest_sha = install(pack, files, manifest, pack_manifest, stamp)
    print(json.dumps({"systems": manifest["systems"], "special": manifest["special"], "pages": manifest["pages"],
                      "bytes": sum(len(d) for d in files.values()), "seconds": round(time.time() - started, 1),
                      "dailyDigestSha256": digest_sha}))

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--populated', required=True)
    ap.add_argument('--stations', default='')
    ap.add_argument('--pack', required=True)
    ap.add_argument('--page-size', type=int, default=4000)
    ap.add_argument('--limit-systems', type=int, default=0)
    main(ap.parse_args())
