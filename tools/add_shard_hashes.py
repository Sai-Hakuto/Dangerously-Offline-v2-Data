"""Add/refresh manifest.shardSha256 for an existing economy pack (for packs built before hashing existed).
usage: py add_shard_hashes.py <pack dir>"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_economy_pack import shard_sha256
pack = sys.argv[1]; path = os.path.join(pack, 'manifest.json')
manifest = json.load(open(path, encoding='utf-8'))
manifest['shardSha256'] = shard_sha256(os.path.join(pack, 'shards'))
tmp = path + '.tmp'
with open(tmp, 'w', encoding='utf-8') as f: json.dump(manifest, f, indent=1)
os.replace(tmp, path); print(len(manifest['shardSha256']), 'shard hashes')
