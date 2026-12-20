"""Build the galaxy-wide faction index (factions.json) of an economy pack from a Spansh galaxy_populated dump (stdlib only).

usage: py build_faction_index.py --populated galaxy_populated.json.gz --pack <existing pack dir> [--official official-faction-ids.json]
       (build_economy_pack.py also calls FactionIndex while building a new pack)

Writes <pack>/factions.json atomically and records its sha256 in manifest.json under "factionIndexSha256"
(the previous manifest is kept as manifest.json.bak-<unix>; shard files and shard hashes are not touched).

factions.json:
  {"format": "edo-faction-index/1", "policy": "...", "counts": {...},
   "factions": {"<faction name>": {"home": <systemAddress>, "homeName": <system name>, "systems": <count of systems listing it>,
                                   "controlsHome": <bool>, "rule": "prefix"|"contains"|"lowest"}}}

Home system: LOCAL POLICY. Spansh has no faction home field, and the server encodes faction ids as
(ordinal << 55) | homeSystemAddress, so one home per faction gives it one id galaxy-wide. In order:
  (a) a listing system whose name is a word-bounded prefix of the faction name ("prefix"), else one whose name
      is contained word-bounded in it ("contains"); the longest such system name wins, then the lowest address;
  (b) otherwise the lowest systemAddress among the systems listing it ("lowest").
"controlsHome" = the faction is the controlling faction of its home system (it takes ordinal 0 there).

OFFICIAL OVERLAY (--official, a private "edo-official-faction-ids/1" file from harvest_official_faction_ids.py): the official
ids seen in captures. The id scheme is (slot << 55) | officialHomeAddress, but the slot is a creation order no public dump carries
(Spansh lists factions alphabetically), so it cannot be derived and is carried as data:
  "official": {"<faction name>": {"id": <official id>, "homeName": <official home system name or "">}}
  "officialReserved": [official ids seen without a name (commander reputation rows), ascending]
The per-faction entries above are left exactly as without the overlay (the server recomputes its "legacy" ids from them for the
state migration); the server uses an official id first and reserves every official slot in its home. homeName is the captured
home name, else the populated system with address id & (2^55-1), else "".
In standalone mode a pack whose digest/manifest.json is stamped with the previous factionIndexSha256 is restamped (digest pages
carry no faction ids) and the pack manifest's dailyDigestSha256 follows.
"""
import argparse, gzip, hashlib, json, os, re, shutil, sys, time

FORMAT = "edo-faction-index/1"
POLICY = ("LOCAL POLICY: home = listing system whose name is a word-bounded prefix of the faction name, else contained "
          "in it (longest system name, then lowest address); otherwise the lowest systemAddress listing the faction.")
RULES = {2: "prefix", 1: "contains", 0: "lowest"}
OFFICIAL_FORMAT = "edo-official-faction-ids/1"
MASK = (1 << 55) - 1

def load_official(path):
    """Validated official overlay: ({name: id}, {name: homeName}, [reserved ids])."""
    data = json.load(open(path, encoding='utf-8'))
    if data.get('format') != OFFICIAL_FORMAT or not isinstance(data.get('factions'), dict):
        sys.exit('not an official faction-id file: ' + path)
    ids, homes, owners = {}, {}, {}
    for name, value in data['factions'].items():
        fid = value.get('id') if isinstance(value, dict) else None
        if not name or len(name) > 256 or not isinstance(fid, int) or isinstance(fid, bool) or not 0 < fid < 1 << 63:
            sys.exit(f'invalid official faction entry: {name!r}')
        if fid in owners:
            sys.exit(f'official id {fid} names both {owners[fid]!r} and {name!r}')
        owners[fid] = name; ids[name] = fid
        home = value.get('homeName')
        homes[name] = home if isinstance(home, str) and len(home) <= 256 else ''
    reserved = data.get('reservedIds') or []
    if not isinstance(reserved, list) or not all(isinstance(i, int) and not isinstance(i, bool) and 0 < i < 1 << 63 for i in reserved):
        sys.exit('invalid official reservedIds')
    return ids, homes, sorted(set(reserved) - set(owners))

def stream(path):
    """Yield one system dict per line of a Spansh '[\\n{...},\\n...\\n]' dump."""
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line in ('[', ']'):
                continue
            if line.endswith(','):
                line = line[:-1]
            yield json.loads(line)

def name_rule(faction, system):
    """2 = system name is a word-bounded prefix of the faction name, 1 = contained word-bounded, 0 = neither (case-insensitive)."""
    f, s = faction.casefold(), system.casefold()
    if not s or len(s) > len(f):
        return 0
    if f.startswith(s) and (len(f) == len(s) or not f[len(s)].isalnum()):
        return 2
    return 1 if re.search(r'(?<![0-9a-z])' + re.escape(s) + r'(?![0-9a-z])', f) else 0

class FactionIndex:
    def __init__(self):
        self.entries = {}  # name -> [systems, (lowestAddr, name), best (-rule, -len, addr, name) or None, controlled set, government, allegiance]
        self.coords = {}  # listing system address -> [x, y, z] (home coordinates for the result)
        self.names = {}  # system address -> name (official home names)
        self.official = None  # (ids, homeNames, reserved) from load_official, or None

    def add(self, system):
        addr, sysname = system.get('id64'), system.get('name') or ''
        if not isinstance(addr, int) or addr <= 0:
            return
        controller = (system.get('controllingFaction') or {}).get('name')
        if sysname:
            self.names[addr] = sysname
        c = system.get('coords')
        if isinstance(c, dict) and all(isinstance(c.get(k), (int, float)) for k in 'xyz'):
            self.coords[addr] = [c['x'], c['y'], c['z']]
        seen = set()
        for f in system.get('factions') or []:
            name = f.get('name') if isinstance(f, dict) else None
            if not isinstance(name, str) or not name or name in seen:
                continue
            seen.add(name)
            e = self.entries.get(name)
            if e is None:
                e = self.entries[name] = [0, (addr, sysname), None, set(), None, None]
            if e[4] is None and isinstance(f.get('government'), str) and f['government']:
                e[4] = f['government']
            if e[5] is None and isinstance(f.get('allegiance'), str) and f['allegiance']:
                e[5] = f['allegiance']
            e[0] += 1
            if addr < e[1][0]:
                e[1] = (addr, sysname)
            rule = name_rule(name, sysname)
            if rule:
                key = (-rule, -len(sysname), addr, sysname)
                if e[2] is None or key < e[2]:
                    e[2] = key
            if name == controller:
                e[3].add(addr)

    def result(self):
        factions, counts = {}, {"factions": 0, "prefix": 0, "contains": 0, "lowest": 0, "multiSystem": 0, "controlsHome": 0}
        for name in sorted(self.entries):
            systems, lowest, best, controlled, government, allegiance = self.entries[name]
            (home, home_name), rule = ((best[2], best[3]), -best[0]) if best else (lowest, 0)
            controls = home in controlled
            factions[name] = {"home": home, "homeName": home_name, "systems": systems, "controlsHome": controls, "rule": RULES[rule]}
            if government:
                factions[name]["government"] = government
            if allegiance:
                factions[name]["allegiance"] = allegiance
            if home in self.coords:
                factions[name]["homeCoords"] = self.coords[home]
            counts["factions"] += 1; counts[RULES[rule]] += 1
            counts["multiSystem"] += systems > 1; counts["controlsHome"] += controls
        result = {"format": FORMAT, "policy": POLICY, "counts": counts, "factions": factions}
        if self.official is not None:
            ids, homes, reserved = self.official
            official = {}
            for name in sorted(ids):
                fid = ids[name]
                home = homes.get(name) or self.names.get(fid & MASK, '')
                official[name] = {"id": fid, "homeName": home}
            result["official"], result["officialReserved"] = official, reserved
            counts["official"] = len(official)
            counts["officialIndexed"] = sum(name in factions for name in official)
            counts["officialHomeDiffers"] = sum(name in factions and factions[name]["home"] != ids[name] & MASK
                                                for name in official)
            counts["officialReserved"] = len(reserved)
        return result

def write_index(directory, index):
    """Writes factions.json atomically and returns its sha256."""
    path = os.path.join(directory, 'factions.json')
    data = json.dumps(index, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()

def restamp_digest(pack, manifest, previous, digest):
    """digest/manifest.json is stamped with the faction index sha; its pages carry no faction ids, so only the stamp changes."""
    path = os.path.join(pack, 'digest', 'manifest.json')
    if not manifest.get('dailyDigestSha256') or not os.path.isfile(path):
        return
    raw = open(path, 'rb').read()
    if hashlib.sha256(raw).hexdigest() != manifest['dailyDigestSha256']:
        sys.exit('digest/manifest.json does not match manifest dailyDigestSha256')
    data = json.loads(raw)
    if data.get('factionIndexSha256') != previous:
        sys.exit('digest/manifest.json is stamped with a different faction index')
    data['factionIndexSha256'] = digest
    shutil.copy2(path, path + f'.bak-{int(time.time())}')
    encoded = json.dumps(data, indent=1).encode('utf-8')
    with open(path + '.tmp', 'wb') as f:
        f.write(encoded)
    os.replace(path + '.tmp', path)
    manifest['dailyDigestSha256'] = hashlib.sha256(encoded).hexdigest()

def main(args):
    pack = os.path.abspath(args.pack)
    manifest_path = os.path.join(pack, 'manifest.json')
    manifest = json.load(open(manifest_path, encoding='utf-8'))
    if manifest.get('format') != 'edo-economy-pack/1':
        sys.exit('not an economy pack: ' + pack)
    started = time.time()
    index = FactionIndex()
    if args.official:
        index.official = load_official(args.official)
    for i, s in enumerate(stream(args.populated)):
        index.add(s)
        if args.limit_systems and i + 1 >= args.limit_systems:
            break
    result = index.result()
    digest = write_index(pack, result)
    shutil.copy2(manifest_path, manifest_path + f'.bak-{int(time.time())}')
    previous = manifest.get('factionIndexSha256')
    manifest['factionIndexSha256'] = digest
    restamp_digest(pack, manifest, previous, digest)
    tmp = manifest_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=1)
    os.replace(tmp, manifest_path)
    print(json.dumps(result['counts']), f'{round(time.time() - started, 1)} s', digest)

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--populated', required=True)
    ap.add_argument('--pack', required=True)
    ap.add_argument('--limit-systems', type=int, default=0)
    ap.add_argument('--official', help='private edo-official-faction-ids/1 file (harvest_official_faction_ids.py)')
    main(ap.parse_args())
