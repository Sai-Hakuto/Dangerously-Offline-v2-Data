# Dangerously Offline · Data

World data for a certain space game.

Web Setup downloads the [Patch 1 base resources](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/tag/edo-web-40456047) and the original [economy and galaxy archives](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/tag/v4.5.0.2-alpha.1). Keep all three ZIPs compressed for local import.

The new base adds coordinates for 117 surveyed systems and orbital placements for 150 stations. The server reads `embedded/` and `rules/` at build time.

For a manual check, put all three files in one folder and run the verifier.

```sh
python tools/verify.py world /path/to/archives
```

To build an economy pack from your own dumps, use Python 3.11 or later.

```sh
python tools/build_economy_pack.py --stations galaxy_stations.json.gz --populated galaxy_populated.json.gz --out economy
python tools/test_build_economy_pack.py
```

[Runtime inventory](catalog/runtime.json) · [Local input checksums](catalog/local.json) · [Sources](SOURCES.md)
