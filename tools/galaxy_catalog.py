"""Prepare the offline map from the economy pack. Only addresses and queue labels enter from the research CSV."""
import argparse
import csv
import gzip
import hashlib
import json
import math
import multiprocessing
from collections import Counter
from pathlib import Path

QUEUES = ['other', 'named', 'catalogue', 'precolonial', 'postcolonial']


def parse_shard(path):
    with gzip.open(path, 'rb') as stream:
        systems = json.load(stream)
    for key, s in systems.items():
        controller = s.get('controllingFaction') or {}
        facilities = Counter()
        for m in s.get('markets', []):
            if m.get('type') in ('Fleet Carrier', 'FleetCarrier'):
                continue
            actor = m.get('controllingFaction') or ''
            if isinstance(actor, dict):
                actor = actor.get('name')
            if actor:
                facilities[actor] += 1
        actors = [[f['name'], f.get('allegiance') or '', f.get('government') or '', facilities[f['name']]]
                  for f in s.get('factions') or [] if f.get('name')]
        yield [key, s['name'], s.get('coords'), s.get('population') or 0, s.get('primaryEconomy') or '',
               s.get('security') or '', s.get('controllingPower') or '', s.get('powerState') or '',
               s.get('powers') or [], actors, sum(facilities.values()), controller.get('allegiance') or s.get('allegiance') or '']


def load(path):
    return list(parse_shard(path))


def save(path, data):
    raw = json.dumps(data, separators=(',', ':'), allow_nan=False, ensure_ascii=False).encode()
    path.write_bytes(gzip.compress(raw, compresslevel=5, mtime=0))
    print(path.name, len(raw), path.stat().st_size, flush=True)


def build(args):
    economy = args.economy
    power = args.power
    groups = {}
    if args.queues:
        with args.queues.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                address = str(int(row['address']))
                if address in groups:
                    raise ValueError('Repeated system address')
                groups[address] = QUEUES.index(row['list'])
    powers = {p['id']:p['name'] for p in json.loads((power/'powers.json').read_bytes())['powers']}
    leaders = list(powers.values())
    control = {str(r['starsystem_address']):(powers.get(r['power_id'], ''), r['power_state'].removeprefix('POWERPLAY_STATE_').title())
               for path in sorted((power/'systemdata').glob('page*.json')) for r in json.loads(path.read_bytes())['systems']}
    rows, simulation = [], []
    selected = set()
    missing = 0
    occupied = Counter()
    paths = sorted((economy/'shards').glob('*.json.gz'))
    with multiprocessing.Pool(args.workers) as workers:
        for i, shard in enumerate(workers.imap(load, paths)):
            for row in shard:
                address, name, xyz, pop, industry, security, owner, status, presence, actors, count, bloc = row
                if address in selected:
                    raise ValueError('Duplicate in economy pack')
                selected.add(address)
                if not xyz or len(xyz)!=3 or not all(math.isfinite(c) for c in xyz):
                    missing += 1
                    continue
                if address in control:
                    owner, status = control[address]
                if owner not in leaders:
                    owner = ''
                group = groups.get(address, 0)
                if pop > 0:
                    occupied[group] += 1
                rows.append([address,name,*xyz,leaders.index(owner) if owner else -1,pop,group,bloc,security])
                if group and args.sim:
                    simulation.append([address,name,*xyz,pop,industry,security,owner,status,[p for p in presence if p in leaders],actors,count])
            if i%300==0:
                print('Shards', i+1, '/', len(paths), 'systems',len(selected), flush=True)
    raw = (economy/'manifest.json').read_bytes()
    if len(selected)!=json.loads(raw)['counts']['systems']:
        raise ValueError('Incomplete pack')
    args.out.mkdir(parents=True, exist_ok=True)
    rows.sort(key=lambda x:int(x[0]))
    result = {'format':1,'manifest':hashlib.sha256(raw).hexdigest(),'leaders':leaders,'groups':QUEUES,
              'absent':len(set(groups)-selected),'unlocated':missing,'rows':rows}
    print('coverage',dict(Counter(row[7] for row in rows)),'populated',dict(occupied),'absent',result['absent'],'unlocated',missing)
    save(args.out/'director-galaxy.json.gz',result)
    if args.sim:
        save(args.out/'theatre.json.gz',simulation)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('economy',type=Path)
    parser.add_argument('power',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--queues',type=Path)
    parser.add_argument('--workers',type=int,default=3)
    parser.add_argument('--sim',action='store_true')
    build(parser.parse_args())
