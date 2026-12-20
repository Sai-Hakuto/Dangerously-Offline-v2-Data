"""Build the synthetic player-made galaxy content (synthetic/) of an economy pack (stdlib only, deterministic).

usage: py build_synthetic_players.py --pack <pack dir> [--seed 20261026] [--carrier-scale 0.25] [--established-pages 148]
                                     [--exclude-names-from <capture dir> ...] [--dry-run]

PRIVACY: every commander, architect, carrier, squadron and crew name and every player id written here is SYNTHETIC.
Names are built from invented syllables by a seeded generator; ids come from reserved ranges above every id observed
in the official captures (see RANGES). Real carrier callsigns and market ids from the pack are only used, in memory,
to reject collisions. --exclude-names-from reads official capture bodies only to reject a generated name that happens
to equal a real one (case-insensitive); the real names are never written anywhere (the receipt records a count).

The server (DangerouslyOffline.Core NativeSyntheticPlayers) serves, from these files:
  GET colonisation/galaxydigest_established_part?pageNumber=N  established-NNN.json.gz verbatim (pageSize rows/page, then 204)
  GET colonisation/galaxydigest_claimed_part?pageNumber=N      claimed.json.gz rendered with request-time timestamps
  GET fleetcarrier/galaxymap?x,y,z,radius                      systems of carriers.json.gz within radius
  GET fleetcarrier/system?systemAddr / fleetcarrier/info?fleetCarrierId   carriers.json.gz records
See testing_tools/living-world/backend/SYNTHETIC-PLAYERS.md in the server repo for proven shapes vs authored distributions.

Placement (LOCAL POLICY; the pack and Spansh have no colonisation/architect field, so colonisation is inferred):
  colonised system = a pack system with coordinates whose lowest non-carrier market id is >= 3,900,000,000 (stations
  built since colonisation began have such ids; pre-colonisation stations are 128xxxxxx / 32xxxxxxxx / 35xxxxxxxx);
  claimed (DEPLOYED) = a colonised system whose only non-carrier markets are a "System Colonisation Ship" and/or
  construction depots and whose population is 0; its megaship market id is that pack ship's real market id (a world
  object, not a player id). A few claimed candidates become INITIAL rows (no megaship yet). All remaining colonised
  systems are ESTABLISHED. Only real pack addresses are used: id64 addresses are never fabricated, because the client
  resolves them against its own galaxy model.

Writes (atomically: a new directory replaces <pack>/synthetic, the old one is kept as synthetic.bak-<unix>):
  synthetic/manifest.json  {"format": "edo-synthetic-players/1", "seed", "pageSize" (<= 1000), "establishedPages",
                            "counts", "ranges", "policy", "builtUnix", "files": {"<file>": sha256}}
  synthetic/established-NNN.json.gz  JSON array of official-shape rows (the exact response body)
  synthetic/claimed.json.gz  {"format": "edo-synthetic-claimed/1", "rows": [...]} (ages relative to request time)
  synthetic/carriers.json.gz {"format": "edo-synthetic-carriers/1", "catalogue", "squadrons", "owners", "carriers"}
and records sha256(synthetic/manifest.json) in <pack>/manifest.json under "syntheticPlayersSha256". The pack manifest is
re-read immediately before it is replaced (another builder may have added its own key meanwhile), the previous one is
kept as manifest.json.bak-<unix>, and only that one key changes. Gzip members carry mtime 0 and every random choice
comes from one seeded generator over address-sorted input, so the same pack, seed and --built-unix give byte-identical
data files (timestamps of established rows and carrier arrivals are anchored at the build time).
"""
import argparse, bisect, glob, gzip, hashlib, io, json, math, os, random, shutil, string, sys, time

FORMAT, CLAIMED_FORMAT, CARRIERS_FORMAT = 'edo-synthetic-players/1', 'edo-synthetic-claimed/1', 'edo-synthetic-carriers/1'
PAGE_SIZE = 1000          # official rows per established page; also the claimed page size and the established maximum
OFFICIAL_ESTABLISHED_PAGES = 148   # official established digest: 147 x 1000 rows + 942, then 204 (captures 2026-10-27)
COLONY_MARKET_MIN = 3_900_000_000
DEPOT_TYPES = ('Space Construction Depot', 'Planetary Construction Depot')
CARRIER_TYPE = 'Drake-Class Carrier'
SHIP_PREFIX = 'System Colonisation Ship'
# Reserved synthetic id ranges, above every id seen in the official captures 2026-10-26 (rounded bounds, no real ids):
# commander ids below 0xC00000, user ids below 14 M, squadron ids below 130 k, carrier ids (body_site_id) about 1.6-1.7 M,
# carrier market ids about 3.70-3.72e9.
RANGES = {
    "commanderId": [0xF00000, 0xFFFFFE],         # 24-bit, above every observed commander id and the local allocator (from 1)
    "userId": [0x1F00000, 0x1FFFFFF],             # 25-bit, above every observed user id
    "squadronId": [0x7F0000, 0x7FFFFF],
    "carrierId": [9_000_000, 9_999_999],
    "carrierMarketId": [3_790_000_000, 3_799_999_999],  # pack has no market ids in this band (asserted)
}
EPOCH = 1740565537  # first official established status_updated (2025-02-26)
# Official established distributions (aggregate statistics of 146,942 rows; no identities).
UNUSED_QUANTILES = [(0, 0), (.05, 1), (.1, 2), (.2, 7), (.3, 17), (.4, 25), (.5, 32), (.6, 39), (.7, 49), (.8, 61),
                    (.9, 80), (.95, 99), (.99, 135), (1, 259)]
INPROGRESS_PMF = [(0, 105094), (1, 21102), (2, 8764), (3, 5070), (4, 3187), (5, 3505), (6, 139), (7, 41), (8, 18), (9, 7),
                  (10, 1), (11, 8), (12, 1), (13, 2), (14, 3)]
# status_updated quantiles as offsets before the capture time (1793045440); mapped onto colonisation order.
TIME_QUANTILES = [(0, 1740565537), (.1, 1742063318), (.25, 1744867076), (.5, 1758081981), (.75, 1772815275),
                  (.9, 1784280642), (.99, 1792258844), (1, 1793045307)]
CAPTURE_UNIX = 1793045440
# Systems per commander: official counts for 1..6, then a power-law tail (max 527).
PER_COMMANDER = [(1, 27386), (2, 8558), (3, 3650), (4, 2026), (5, 1235), (6, 918)]
TAIL_COMMANDERS, TAIL_MEAN, TAIL_MAX = 3935, 18.22, 527
CLAIMED_RATIO, INITIAL_PER_CLAIMED = 899 / 146942, 2 / 899
# Timeline constants proven on the claimed capture (seconds).
MEGASHIP_DELAY, BEACON_WINDOW, CONSTRUCTION_AFTER_BEACON, INITIAL_CONSTRUCTION = 210, 86400, 2332800, 2419200

# Carrier loadout catalogue (game module names and their catalogue ids, as captured; not player data).
CATALOGUE = {
    "Nameplate": [None, ["Nameplate_Explorer01_Black", 128758944], ["Nameplate_ShipID_DoubleLine_White", 128758972],
                  ["Nameplate_ShipID_DoubleLine_Black", 128758971], ["Nameplate_Explorer01_White", 128758946],
                  ["Nameplate_Wings03_Black", 128759078], ["Nameplate_Wings03_White", 128759076],
                  ["Nameplate_Practical01_Black", 128758989], ["Nameplate_ShipID_White", 128758974],
                  ["Nameplate_ShipName_Black", 128758998], ["Nameplate_Skulls03_Black", 128759060],
                  ["Nameplate_Explorer02_Black", 128758949], ["Nameplate_Wings02_White", 128759075]],
    "PaintJob": [["PaintJob_CarrierDockB_Default", 128962310], ["PaintJob_CarrierDockB_TacticalWhite", 128961619],
                 ["PaintJob_CarrierDockB_TacticalGrey", 128961617], ["PaintJob_CarrierDockB_TacticalRed", 128961618]],
    "EngineColour": [["Carrier_EngineColour_Default", 128962311], ["Carrier_EngineColour_Red", 128961606],
                     ["Carrier_EngineColour_White", 128961607], ["Carrier_EngineColour_Blue", 128961600]],
    "HoloMarker": [["Carrier_HoloMarker_HoloOrange", 128962312], ["Carrier_HoloMarker_HoloRed", 128961661],
                   ["Carrier_HoloMarker_HoloBlue", 128961655], ["Carrier_HoloMarker_HoloWhite", 128961662]],
    "Layout": [["CarrierDockB_Layout03", 128961791], ["CarrierDockB_Layout04", 128961654], ["CarrierDockB_Layout01", 128961652],
               ["CarrierDockB_Layout02", 128961653]],
    "ATC": [["ATCVoicePack_VoxATC_FC_05", 128961794], ["ATCVoicePack_VoxATC_FC_02", 128961596], ["ATCVoicePack_VoxATC_FC_01", 128961595]],
    "FuelTank": [["Carrier_FuelTank_Class1", 128961792]],
    "FrameShiftDrive": [["Carrier_Hyperdrive_Class1", 128961793]],
    "InteriorTheme": [["Carrier_InteriorTheme_02", 129008465], ["Carrier_InteriorTheme_01", 129008464], ["Carrier_InteriorTheme_03", 129008466]],
    "SocialSpace": [["Carrier01HubSocialSpace", 0]],
}
# Nameplate: 964 of 1,683 distinct captured carriers carry one (57%); the 12 most common variants keep their captured
# counts, and "none" is scaled so the 12 together keep that 57% share (310 = 719 x 416 / 964).
CATALOGUE_WEIGHTS = {"Nameplate": [310, 66, 64, 48, 46, 43, 27, 23, 23, 23, 18, 18, 17], "PaintJob": [45, 15, 4, 3], "EngineColour": [66, 8, 6, 4], "HoloMarker": [61, 9, 8, 6],
                     "Layout": [55, 20, 16, 9], "ATC": [62, 15, 11], "FuelTank": [1], "FrameShiftDrive": [1],
                     "InteriorTheme": [49, 39, 12], "SocialSpace": [1]}
STATES = [("normalOperation", 111), ("debtState", 14), ("pendingDecommission", 1)]
DOCKING = [("all", 50), ("squadronfriends", 25), ("friends", 15), ("none", 5), ("squadron", 5)]
THEMES = ["Trader", "Explorer", "Military", "Miner", "AntiXeno", "Unknown"]

ONSETS = ["b", "br", "c", "d", "dr", "f", "g", "gr", "h", "j", "k", "kr", "l", "m", "n", "p", "r", "s", "st", "t", "tr", "v",
          "z", "th", "sh", "qu", "x", "vr", "zh", "y"]
VOWELS = ["a", "e", "i", "o", "u", "ae", "ai", "ei", "ia", "ou", "y", "aa", "io"]
CODAS = ["", "", "", "n", "r", "s", "l", "th", "x", "k", "m", "nd", "rn", "sk", "v"]
CARRIER_NOUNS = ["Venture", "Haven", "Drifter", "Ark", "Horizon", "Wayfarer", "Lantern", "Anchor", "Bastion", "Harbor", "Meridian",
                 "Pilgrim", "Vigil", "Caravan", "Beacon", "Atlas", "Promise", "Reach", "Outpost", "Covenant"]
SQUAD_NOUNS = ["Syndicate", "Fleet", "Union", "Expedition", "Cartel", "Guild", "Collective", "Company", "Legion", "Assembly",
               "League", "Initiative", "Order", "Consortium", "Survey Corps"]
CREW_ROLES = ["captain", "commodities", "carrierfuel", "refuel", "repair", "rearm", "voucherredemption", "shipyard", "outfitting",
              "blackmarket", "exploration", "bartender", "vistagenomics", "pioneersupplies"]

def gz(data):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode='wb', mtime=0, compresslevel=9) as f:
        f.write(data)
    return buf.getvalue()

def compact(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')

class Names:
    """Seeded invented-syllable name generator with a global uniqueness set and an optional real-name rejection set."""
    def __init__(self, rng, excluded):
        self.rng, self.excluded, self.used, self.rejected = rng, excluded, set(), 0
    def word(self, low=2, high=3):
        r = self.rng
        return ''.join(r.choice(ONSETS) + r.choice(VOWELS) + (r.choice(CODAS) if i == 0 or r.random() < .5 else '')
                       for i in range(r.randint(low, high)))
    def unique(self, make, limit):
        for _ in range(1000):
            name = make()[:limit].strip()
            key = name.casefold()
            if len(name) < 3 or key in self.used:
                continue
            if key in self.excluded:
                self.rejected += 1
                continue
            self.used.add(key)
            return name
        raise RuntimeError('name space exhausted')
    def commander(self):
        r = self.rng
        def make():
            form = r.random()
            if form < .30: name = self.word().capitalize()
            elif form < .55: name = self.word(1, 2).capitalize() + ' ' + self.word().capitalize()
            elif form < .70: name = self.word() + str(r.randint(1, 999))
            elif form < .80: name = self.word(1, 2).capitalize() + '_' + self.word(1, 2).capitalize()
            else: name = self.word().upper()
            return name
        return self.unique(make, 50)
    def carrier(self):
        r = self.rng
        def make():
            form = r.random()
            if form < .45: return 'The ' + self.word(1, 2).capitalize() + ' ' + r.choice(CARRIER_NOUNS)
            if form < .75: return (self.word(2, 3) + ' ' + r.choice(CARRIER_NOUNS)).upper()
            return self.word(2, 3).capitalize() + "'s " + r.choice(CARRIER_NOUNS)
        return self.unique(make, 24)
    def squadron(self):
        return self.unique(lambda: self.word(1, 2).capitalize() + ' ' + self.rng.choice(SQUAD_NOUNS), 40)
    def crew(self):
        return self.word(1, 2).capitalize() + ' ' + self.word(2, 3).capitalize()

def hex_text(text):
    return text.encode('utf-8').hex()

def weighted(rng, pairs):
    total = sum(w for _, w in pairs)
    x = rng.random() * total
    for value, w in pairs:
        x -= w
        if x < 0:
            return value
    return pairs[-1][0]

def interpolate(points, q):
    xs = [p[0] for p in points]
    i = min(max(bisect.bisect_right(xs, q) - 1, 0), len(points) - 2)
    (x0, y0), (x1, y1) = points[i], points[i + 1]
    return y0 + (y1 - y0) * (0 if x1 == x0 else (q - x0) / (x1 - x0))

def tail_exponent():
    """Exponent a of p(k) ~ k^-a on [7, TAIL_MAX] whose mean matches the official tail mean."""
    def mean(a):
        ks = range(7, TAIL_MAX + 1)
        w = [k ** -a for k in ks]
        return sum(k * x for k, x in zip(ks, w)) / sum(w)
    lo, hi = 1.0, 4.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if mean(mid) > TAIL_MEAN else (lo, mid)
    return (lo + hi) / 2

def commander_sizes(rng, total):
    """Systems-per-commander list summing exactly to total, drawn from the official pmf (1..6 explicit, power tail)."""
    a = tail_exponent()
    tail = [(k, TAIL_COMMANDERS * (k ** -a)) for k in range(7, TAIL_MAX + 1)]
    norm = TAIL_COMMANDERS / sum(w for _, w in tail)
    pmf = PER_COMMANDER + [(k, w * norm) for k, w in tail]
    sizes, left = [], total
    while left > 0:
        k = min(weighted(rng, pmf), left)
        sizes.append(k); left -= k
    return sizes

def morton(coords):
    """Interleaved 20-ly cell index so consecutive runs are spatially close (a commander's colonies cluster)."""
    cells = [min(max(int((c + 50000) // 20), 0), (1 << 13) - 1) for c in coords]
    key = 0
    for bit in range(13):
        for axis in range(3):
            key |= ((cells[axis] >> bit) & 1) << (3 * bit + axis)
    return key

def scan(pack):
    """One pass over the shards: per-system colonisation evidence, real carrier counts, all market ids, real callsigns."""
    systems, market_ids, callsigns = [], set(), set()
    for path in sorted(glob.glob(os.path.join(pack, 'shards', '*.json.gz'))):
        with gzip.open(path, 'rt', encoding='utf-8') as f:
            shard = json.load(f)
        for key in sorted(shard, key=int):
            s, addr = shard[key], int(key)
            coords = s.get('coords')
            other, ship, completed, carriers = [], None, False, 0
            for m in s.get('markets') or []:
                mid, mtype, name = m.get('marketId'), m.get('type'), m.get('name') or ''
                if isinstance(mid, int):
                    market_ids.add(mid)
                if mtype == CARRIER_TYPE:
                    carriers += 1; callsigns.add(name.casefold())
                    continue
                if name.startswith(SHIP_PREFIX):
                    if isinstance(mid, int) and (ship is None or mid < ship):
                        ship = mid
                    continue
                if isinstance(mid, int):
                    other.append(mid)
                if mtype not in DEPOT_TYPES:
                    completed = True
            if not (isinstance(coords, list) and len(coords) == 3 and all(isinstance(c, (int, float)) for c in coords)):
                continue
            ids = other + ([ship] if ship is not None else [])
            systems.append({"addr": addr, "coords": [float(c) for c in coords], "population": s.get('population') or 0,
                            "colonyId": min(ids) if ids else None, "ship": ship, "completed": completed, "carriers": carriers})
    systems.sort(key=lambda s: s["addr"])
    return systems, market_ids, callsigns

def excluded_names(directories):
    """Real names from official capture bodies, held only in memory to reject accidental equality."""
    names = set()
    def add(text, is_hex=False):
        if not isinstance(text, str) or not text:
            return
        if is_hex:
            try: text = bytes.fromhex(text).decode('utf-8')
            except ValueError: return
        names.add(text.casefold())
    def visit(value):
        if isinstance(value, dict):
            add(value.get('architect_name'))
            owner = value.get('owner')
            if isinstance(owner, dict):
                add(owner.get('name'), True); add(owner.get('squadron_name'), True)
            name = value.get('name')
            if isinstance(name, dict):
                add(name.get('vanityName'), True)
            for v in value.values():
                visit(v)
        elif isinstance(value, list):
            for v in value:
                visit(v)
    for directory in directories:
        for path in glob.glob(os.path.join(directory, 'bodies', '*-decoded.bin')):
            if os.path.getsize(path) > 64 << 20:
                continue
            try:
                with open(path, encoding='utf-8') as f:
                    visit(json.load(f))
            except (ValueError, UnicodeDecodeError):
                continue
    return names

def build(systems, market_ids, callsigns, seed, carrier_scale, built_unix, excluded):
    rng = random.Random(seed)
    names = Names(rng, excluded)
    colonised = [s for s in systems if s["colonyId"] is not None and s["colonyId"] >= COLONY_MARKET_MIN]
    candidates = [s for s in colonised if s["ship"] is not None and not s["completed"] and s["population"] == 0]
    want_claimed = max(1, round(len(colonised) * CLAIMED_RATIO)) if colonised else 0
    rng.shuffle(candidates)
    claimed = sorted(candidates[:min(want_claimed, len(candidates), PAGE_SIZE - 1)], key=lambda s: s["addr"])
    initial_count = max(1, round(len(claimed) * INITIAL_PER_CLAIMED)) if claimed else 0
    claimed_addr = {s["addr"] for s in claimed}
    established = [s for s in colonised if s["addr"] not in claimed_addr]

    # Colonisation order: rank of the lowest colony-era market id (ids grow with creation time).
    order = sorted(established, key=lambda s: (s["colonyId"], s["addr"]))
    end = max(built_unix - 60, TIME_QUANTILES[-1][1])
    shift = end - TIME_QUANTILES[-1][1]
    stamps = {}
    for rank, s in enumerate(order):
        q = (rank + rng.random()) / max(len(order), 1)
        t = interpolate(TIME_QUANTILES, q) + shift * q
        stamps[s["addr"]] = int(min(max(t, EPOCH), end))

    # Commanders: Zipf-like sizes over a spatial (Morton) order, so each architect's colonies are neighbours.
    spatial = sorted(established, key=lambda s: (morton(s["coords"]), s["addr"]))
    sizes = commander_sizes(rng, len(spatial))
    rng.shuffle(sizes)
    if len(sizes) > RANGES["commanderId"][1] - RANGES["commanderId"][0] + 1:
        raise SystemExit('too many synthetic commanders for the reserved id range')
    commanders = []
    def new_commander():
        cid = RANGES["commanderId"][0] + len(commanders)
        if cid > RANGES["commanderId"][1]:
            raise SystemExit('synthetic commander id range exhausted')
        commanders.append({"id": cid, "name": names.commander()})
        return len(commanders) - 1
    rows, i = [], 0
    for size in sizes:
        c = commanders[new_commander()]
        for s in spatial[i:i + size]:
            rows.append({"commander_id": c["id"], "architect_name": c["name"], "starsystem_address": s["addr"],
                         "status": "STATUS_ESTABLISHED", "status_updated": stamps[s["addr"]], "beacon_body_site_ua": None,
                         "initial_station_body_address": 0, "initial_station_construction_timeout": None,
                         "beacon_drop_timeout": None, "colonisation_megaship_market_id": None,
                         "colonisation_megaship_arrival": None,
                         "has_unused_construction_slots": int(round(interpolate(UNUSED_QUANTILES, rng.random()))),
                         "has_inprogress_construction_slots": weighted(rng, INPROGRESS_PMF)})
        i += size
    established_commanders = len(commanders)
    rng.shuffle(rows)  # the official digest is unordered

    # Claimed rows: ages relative to the request time, so the timeline never expires.
    claimed_rows = []
    initial_at = set(rng.sample(range(len(claimed)), initial_count)) if claimed else set()
    for n, s in enumerate(claimed):
        owner = commanders[rng.randrange(established_commanders)] if established_commanders and rng.random() < .3 \
            else commanders[new_commander()]
        initial = n in initial_at
        body = s["addr"]  # body 0 (the main star): the pack has no body catalogue and body 0 always exists
        coords = ','.join(f'{rng.choice((-1, 1)) * 10 ** rng.uniform(7, 9.5):.5f}' for _ in range(3))
        if initial:
            age, beacon = rng.randint(600, 80000), BEACON_WINDOW
        else:
            beacon = BEACON_WINDOW - min(int(rng.expovariate(1 / 900)), 79000)
            age = rng.randint(MEGASHIP_DELAY - 6, beacon + CONSTRUCTION_AFTER_BEACON - 3600)
        claimed_rows.append({"commander_id": owner["id"], "architect_name": owner["name"], "starsystem_address": s["addr"],
                             "status": "STATUS_INITIAL" if initial else "STATUS_DEPLOYED", "age": age, "beaconDelay": beacon,
                             "beacon_body_site_ua": f'{body},{coords},0,0,0,0', "initial_station_body_address": body,
                             "colonisation_megaship_market_id": None if initial else s["ship"],
                             "has_unused_construction_slots": 1, "has_inprogress_construction_slots": 0 if initial else 1})
    rng.shuffle(claimed_rows)

    # Carriers: Poisson(scale x real carrier count) per system, so synthetic density follows real hubs at a modest level.
    squadrons, owners, carriers = [], [], []
    taken_calls = set()
    def callsign():
        alphabet = string.ascii_uppercase + string.digits
        while True:
            c = ''.join(rng.choice(alphabet) for _ in range(3)) + '-' + ''.join(rng.choice(alphabet) for _ in range(3))
            if c.casefold() not in callsigns and c not in taken_calls:
                taken_calls.add(c); return c
    def poisson(lam):
        if lam <= 0: return 0
        if lam > 30: return max(0, int(round(rng.gauss(lam, math.sqrt(lam)))))
        k, p, limit = 0, 1.0, math.exp(-lam)
        while True:
            p *= rng.random()
            if p <= limit: return k
            k += 1
    def owner_index():
        if owners and rng.random() < .08:          # some owners hold more than one carrier
            return rng.randrange(len(owners))
        source = commanders[rng.randrange(len(commanders))] if commanders and rng.random() < .35 else None
        if source is None:
            source = commanders[new_commander()]
        squadron = -1
        if rng.random() < .6:
            if not squadrons or rng.random() < .15:
                sid = RANGES["squadronId"][0] + len(squadrons)
                name = names.squadron()
                tag = ''.join(ch for ch in name.upper() if ch.isalpha())[:4].ljust(4, 'X')
                squadrons.append({"id": sid, "name": name, "tag": tag})
            squadron = min(int(rng.paretovariate(1.2)) - 1, len(squadrons) - 1)  # early squadrons grow largest
        owners.append({"cmdrId": source["id"], "userId": RANGES["userId"][0] + len(owners), "name": source["name"],
                       "squadron": squadron})
        return len(owners) - 1
    for s in systems:
        # A system with real carriers keeps at least one synthetic carrier (when the scale is positive), so remote
        # single-carrier systems stay visible on the galaxy map; hubs still follow the scaled density.
        count = min(poisson(carrier_scale * s["carriers"]), 40)
        if count == 0 and s["carriers"] > 0 and carrier_scale > 0:
            count = 1
        for _ in range(count):
            n = len(carriers)
            site, market = RANGES["carrierId"][0] + n, RANGES["carrierMarketId"][0] + n * 256
            if site > RANGES["carrierId"][1] or market > RANGES["carrierMarketId"][1]:
                raise SystemExit('synthetic carrier id range exhausted')
            arrival = built_unix - int(rng.expovariate(1 / (200 * 86400))) % (4 * 365 * 86400)
            magnitude = 10 ** rng.uniform(9.4, 10.7)
            direction = [rng.gauss(0, 1) for _ in range(3)]
            norm = math.sqrt(sum(d * d for d in direction)) or 1
            vanity = names.carrier()
            carriers.append({
                "id": site, "marketId": market, "system": s["addr"], "coords": s["coords"], "owner": owner_index(),
                "callsign": callsign(), "vanityName": vanity, "state": weighted(rng, STATES),
                "arrival": arrival, "version": 0 if rng.random() < .11 else arrival - rng.randint(0, 30 * 86400),
                "instance": rng.randint(1, 200), "position": [round(magnitude * d / norm, 5) for d in direction],
                "rotation": [round(rng.uniform(-math.pi, math.pi), 13), round(rng.uniform(-math.pi, math.pi), 13),
                             round(rng.choice((0.4, 0.41, 0.42, 0.44, 0.5)), 2)],
                "fuel": rng.randint(100, 1000), "balance": rng.randint(0, 6000) * 1_000_000, "theme": rng.choice(THEMES),
                "docking": weighted(rng, DOCKING), "jumps": rng.randint(0, 400),
                "loadout": {slot: weighted(rng, list(enumerate(CATALOGUE_WEIGHTS[slot]))) for slot in CATALOGUE},
                "crew": [names.crew() for _ in CREW_ROLES], "crewIds": [rng.randint(1, 2 ** 31 - 1) for _ in range(3)],
                "crewFemale": [rng.random() < .5 for _ in range(3)]})

    synthetic_markets = {c["marketId"] for c in carriers}
    if synthetic_markets & market_ids:
        raise SystemExit('synthetic carrier market ids collide with pack market ids')
    if max((r["commander_id"] for r in rows), default=RANGES["commanderId"][0]) > RANGES["commanderId"][1]:
        raise SystemExit('commander id outside its reserved range')
    counts = {"commanders": len(commanders), "architects": established_commanders, "established": len(rows),
              "claimed": len(claimed_rows), "initial": sum(1 for r in claimed_rows if r["status"] == "STATUS_INITIAL"),
              "claimedCandidates": len(candidates), "colonised": len(colonised), "carriers": len(carriers),
              "carrierSystems": len({c["system"] for c in carriers}), "owners": len(owners), "squadrons": len(squadrons),
              "rejectedNames": names.rejected}
    return rows, claimed_rows, {"format": CARRIERS_FORMAT, "catalogue": CATALOGUE, "squadrons": squadrons, "owners": owners,
                                "carriers": carriers}, counts

POLICY = ("LOCAL POLICY (synthetic players): established = pack systems whose lowest non-carrier market id >= 3.9e9 "
          "(colonisation era), claimed = such systems with only a colonisation ship/depots and no population; names and "
          "player ids are synthetic (invented syllables, reserved ranges); carriers ~ Poisson(scale x real carrier count) per "
          "system, at least 1 where real carriers exist; established pages sized to the official page count; discoverer/mapper "
          "names are not synthesized.")

def established_page_size(rows, pages):
    """Rows per established page: PAGE_SIZE, or (pages > 0) the size that splits the rows into at most `pages` pages, so a
    pack with fewer colonies than official still answers the official number of pages (never more than PAGE_SIZE)."""
    if pages <= 0 or rows <= 0:
        return PAGE_SIZE
    return max(1, min(PAGE_SIZE, -(-rows // pages)))

def files_for(rows, claimed_rows, carriers, page_size=PAGE_SIZE):
    files = {}
    for page in range(0, max(len(rows), 1), page_size):
        if rows:
            files[f'established-{page // page_size:03d}.json.gz'] = gz(compact(rows[page:page + page_size]))
    files['claimed.json.gz'] = gz(compact({"format": CLAIMED_FORMAT, "rows": claimed_rows}))
    files['carriers.json.gz'] = gz(compact(carriers))
    return files

def write_file(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(data); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)
    return hashlib.sha256(data).hexdigest()

def install(pack, files, manifest, stamp):
    """Writes synthetic.new-<stamp>, swaps it in (old kept as synthetic.bak-<stamp>), then updates one manifest key."""
    staging = os.path.join(pack, f'synthetic.new-{stamp}')
    os.makedirs(staging)
    for name, data in files.items():
        write_file(os.path.join(staging, name), data)
    synthetic_sha = write_file(os.path.join(staging, 'manifest.json'), json.dumps(manifest, indent=1).encode('utf-8'))
    target = os.path.join(pack, 'synthetic')
    if os.path.exists(target):
        backup, n = os.path.join(pack, f'synthetic.bak-{stamp}'), 1
        while os.path.exists(backup):
            backup, n = os.path.join(pack, f'synthetic.bak-{stamp}-{n}'), n + 1
        os.replace(target, backup)
    os.replace(staging, target)
    manifest_path = os.path.join(pack, 'manifest.json')
    # Re-read right before replacing: another builder may have changed other keys since this build started.
    with open(manifest_path, 'rb') as f:
        current = f.read()
    pack_manifest = json.loads(current)
    backup = manifest_path + f'.bak-{stamp}'
    n = 1
    while os.path.exists(backup):
        backup, n = manifest_path + f'.bak-{stamp}-{n}', n + 1
    with open(backup, 'wb') as f:
        f.write(current)
    pack_manifest['syntheticPlayersSha256'] = synthetic_sha
    tmp = manifest_path + '.tmp-synthetic'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(pack_manifest, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, manifest_path)
    return synthetic_sha, os.path.basename(backup)

def main(args):
    pack = os.path.abspath(args.pack)
    with open(os.path.join(pack, 'manifest.json'), encoding='utf-8') as f:
        if json.load(f).get('format') != 'edo-economy-pack/1':
            sys.exit('not an economy pack: ' + pack)
    if not 0 <= args.carrier_scale <= 4:
        sys.exit('carrier scale must be 0..4')
    started = time.time()
    built_unix = args.built_unix if args.built_unix is not None else int(started)
    systems, market_ids, callsigns = scan(pack)
    excluded = excluded_names(args.exclude_names_from or [])
    rows, claimed_rows, carriers, counts = build(systems, market_ids, callsigns, args.seed, args.carrier_scale, built_unix, excluded)
    del excluded
    page_size = established_page_size(len(rows), args.established_pages)
    files = files_for(rows, claimed_rows, carriers, page_size)
    manifest = {"format": FORMAT, "seed": args.seed, "carrierScale": args.carrier_scale, "pageSize": page_size,
                "establishedPages": (len(rows) + page_size - 1) // page_size, "builtUnix": built_unix, "counts": counts,
                "ranges": RANGES, "policy": POLICY,
                "files": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}}
    sizes = {name: len(data) for name, data in files.items()}
    report = {"counts": counts, "files": len(files), "bytes": sum(sizes.values()), "seconds": round(time.time() - started, 1)}
    if args.dry_run:
        print(json.dumps(report, indent=1)); return
    sha, backup = install(pack, files, manifest, int(time.time()))
    report.update({"syntheticPlayersSha256": sha, "manifestBackup": backup})
    print(json.dumps(report, indent=1))

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--pack', required=True)
    p.add_argument('--seed', type=int, default=20261026)
    p.add_argument('--carrier-scale', type=float, default=0.25)
    p.add_argument('--established-pages', type=int, default=0,
                   help=f'split established rows into this many pages (official {OFFICIAL_ESTABLISHED_PAGES}); 0 = {PAGE_SIZE} rows/page')
    p.add_argument('--built-unix', type=int, default=None, help='fixed build time (tests); default now')
    p.add_argument('--exclude-names-from', action='append', help='official capture dir; names only rejected, never stored')
    p.add_argument('--dry-run', action='store_true')
    main(p.parse_args())
