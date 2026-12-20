"""Ship an economy pack as a delta against a pack the host already has (stdlib only).

usage: py pack_delta.py make  --old <pack the host has> --new <new pack> --out delta.tar.gz
       py pack_delta.py apply --base <host pack> --delta delta.tar.gz --out <new host pack dir>

make:  the files of <new> that <old> lacks or holds with other bytes: changed and new shards (by the manifests' shardSha256),
       every other file compared by sha256 (manifest.json, its backups, receipts, ...). Files only <old> has are listed in
       the delta's DELTA.json as "removed" (never deleted by apply). A shard both manifests list with the same hash is
       taken as identical, so <old> must be <new>'s source: refused when <new>'s manifest names another one (supplement.from).
apply: copies <base> to <out>.tmp, extracts the delta over it, checks every file of DELTA.json against its sha256 and the
       resulting manifest against DELTA.json "manifestSha256", then renames to <out>. <base> is only read. Files <base> has
       beyond <old> (later additions on the host, e.g. space-sites.json) are kept.
"""
import argparse, hashlib, io, json, os, shutil, sys, tarfile

DELTA = 'DELTA.json'


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def files(root):
    out = []
    for directory, _, names in os.walk(root):
        for name in names:
            out.append(os.path.relpath(os.path.join(directory, name), root).replace(os.sep, '/'))
    return sorted(out)


def manifest(root):
    with open(os.path.join(root, 'manifest.json'), encoding='utf-8') as f:
        return json.load(f)


def make(args):
    old, new = os.path.abspath(args.old), os.path.abspath(args.new)
    m_old, m_new = manifest(old), manifest(new)
    if m_new.get('supplement', {}).get('from') not in (None, os.path.basename(old)):
        sys.exit(f"{new} was made from {m_new['supplement']['from']}, not {os.path.basename(old)}")
    old_shards, new_shards = m_old.get('shardSha256') or {}, m_new.get('shardSha256') or {}
    old_files = set(files(old))
    changed = []
    for rel in files(new):
        if rel.startswith('shards/') and rel[7:] in new_shards and old_shards.get(rel[7:]) == new_shards[rel[7:]] and rel in old_files:
            continue  # same hash in both manifests: the shard is the same file
        if rel in old_files and sha(os.path.join(old, rel)) == sha(os.path.join(new, rel)):
            continue
        changed.append(rel)
    removed = sorted(old_files - set(files(new)))
    record = {"format": "edo-pack-delta/1", "old": os.path.basename(old), "new": os.path.basename(new),
              "manifestSha256": sha(os.path.join(new, 'manifest.json')),
              "files": {rel: sha(os.path.join(new, rel)) for rel in changed}, "removed": removed}
    with tarfile.open(args.out, 'w:gz') as tar:
        for rel in changed:
            tar.add(os.path.join(new, rel), arcname=rel)
        raw = json.dumps(record, indent=1).encode('utf-8')
        info = tarfile.TarInfo(DELTA); info.size = len(raw)
        tar.addfile(info, io.BytesIO(raw))
    print(json.dumps({"files": len(changed), "removedNotApplied": len(removed), "bytes": os.path.getsize(args.out),
                      "manifestSha256": record["manifestSha256"]}))
    return 0


def apply(args):
    base, out = os.path.abspath(args.base), os.path.abspath(args.out)
    tmp = out + '.tmp'
    if os.path.exists(out):
        sys.exit(f'refusing to overwrite existing pack {out}')
    with tarfile.open(args.delta, 'r:gz') as tar:
        members=tar.getmembers()
        for entry in members:
            if (not entry.isfile() or '\\' in entry.name or ':' in entry.name or
                    any(part in ('', '.', '..') or part.endswith(('.', ' ')) or
                        getattr(os.path, 'isreserved', lambda _: False)(part)
                        for part in entry.name.split('/'))):
                sys.exit('Archive contains a non-portable name or a link')
        if len({m.name.casefold() for m in members}) != len(members):
            sys.exit('Archive contains duplicate filenames')
        member = tar.getmember(DELTA)
        handle = tar.extractfile(member)
        if handle is None:
            sys.exit('DELTA.json is not a file')
        record = json.load(handle)
        if record.get('format') != 'edo-pack-delta/1':
            sys.exit('not an edo-pack-delta/1 archive')
        names = [m.name for m in tar.getmembers() if m.name != DELTA]
        bad = [m.name for m in tar.getmembers() if not (m.isfile() and m.name in record['files'] or m.name == DELTA)
               or m.name.startswith(('/', '\\')) or '..' in m.name.split('/')]
        if bad or sorted(names) != sorted(record['files']):
            sys.exit(f'delta members do not match DELTA.json: {bad[:5]}')
        if os.path.exists(tmp):
            sys.exit('The staging directory already exists. Choose a new output path.')
        shutil.copytree(base, tmp)
        for name in names:
            target = os.path.join(tmp, *name.split('/'))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            src = tar.extractfile(name)
            if src is None:
                sys.exit(f'{name} is not a file')
            with src, open(target + '.part', 'wb') as dst:
                shutil.copyfileobj(src, dst)
            os.replace(target + '.part', target)
    wrong = [rel for rel, digest in record['files'].items() if sha(os.path.join(tmp, *rel.split('/'))) != digest]
    if wrong or sha(os.path.join(tmp, 'manifest.json')) != record['manifestSha256']:
        sys.exit(f'{tmp}: files do not match the delta ({wrong[:5]}); kept for inspection')
    os.rename(tmp, out)
    print(json.dumps({"applied": len(names), "out": out, "manifestSha256": record['manifestSha256']}))
    return 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    mk = sub.add_parser('make'); mk.add_argument('--old', required=True); mk.add_argument('--new', required=True); mk.add_argument('--out', required=True)
    ap_ = sub.add_parser('apply'); ap_.add_argument('--base', required=True); ap_.add_argument('--delta', required=True); ap_.add_argument('--out', required=True)
    a = ap.parse_args()
    sys.exit(make(a) if a.cmd == 'make' else apply(a))
