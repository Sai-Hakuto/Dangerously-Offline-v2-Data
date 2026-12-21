# Dangerously Offline · Data

World data for a certain space game.

[Web Setup](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Client/releases/download/alpha-40456047/EDO-Web-Setup.exe) · [Data ZIP](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/download/edo-web-40456047/EDO-Data-40456047.zip)

Run Web Setup to download everything automatically. For offline installation, download both files. Select the Data ZIP in Web Setup without extracting it.

The new base adds coordinates for 117 surveyed systems and orbital placements for 150 stations. The server reads `embedded/` and `rules/` at build time.

For a manual server setup, put the [base resources](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/download/edo-web-40456047/edo-base-c5bbd5f410e5.zip) and the [economy and galaxy archives](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/tag/v4.5.0.2-alpha.1) together and run the verifier.

```sh
python tools/verify.py world /path/to/archives
```

To build an economy pack from your own dumps, use Python 3.11 or later.

```sh
python tools/build_economy_pack.py --stations galaxy_stations.json.gz --populated galaxy_populated.json.gz --out economy
python tools/test_build_economy_pack.py
```

[Runtime inventory](catalog/runtime.json) · [Local input checksums](catalog/local.json) · [Sources](SOURCES.md)
