# Dangerously Offline · Data

World data for a certain space game.

The server reads `embedded/` and `rules/` at build time. The two world archives are separate release assets. Verify them before extracting to an empty directory.

```sh
python tools/verify.py world /path/to/archives
```

To build an economy pack from your own dumps, use Python 3.11 or later.

```sh
python tools/build_economy_pack.py --stations galaxy_stations.json.gz --populated galaxy_populated.json.gz --out economy
python tools/test_build_economy_pack.py
```

[Runtime inventory](catalog/runtime.json) · [Local input checksums](catalog/local.json) · [Sources](SOURCES.md)
