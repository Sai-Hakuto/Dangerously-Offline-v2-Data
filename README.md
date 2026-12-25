# Dangerously Offline · Data

World data for a certain space game.

[Web Setup](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Client/releases/download/alpha-f8169520/EDO-Web-Setup.exe) · [Data ZIP](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/download/edo-web-06c6d6ea/EDO-Data-06c6d6ea.zip)

Run Web Setup to download everything automatically. For offline installation, download both files. Select the Data ZIP in Web Setup without extracting it.

The public install uses one Data ZIP. The launcher downloads signed changes for the exact installed version. The server reads `embedded/` and `rules/` at build time.

For the separate server-only release 40456047, put the [base resources](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/download/edo-web-40456047/edo-base-c5bbd5f410e5.zip) and the [economy and galaxy archives](https://github.com/Sai-Hakuto/Dangerously-Offline-v2-Data/releases/tag/v4.5.0.2-alpha.1) together and run the verifier.

```sh
python tools/verify.py world /path/to/archives
```

To build an economy pack from your own dumps, use Python 3.11 or later.

```sh
python tools/build_economy_pack.py --stations galaxy_stations.json.gz --populated galaxy_populated.json.gz --out economy
python tools/test_build_economy_pack.py
```

[Runtime inventory](catalog/runtime.json) · [Local input checksums](catalog/local.json) · [Sources](SOURCES.md)
