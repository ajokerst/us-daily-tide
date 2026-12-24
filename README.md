# US Daily Tide

A 3D map of where people are across the United States over a 24-hour day, built from Census and Federal Highway Administration data. It is for anyone curious about commuting patterns who can run Docker on their own computer: hexagon "mountains" grow in job centres by day and in neighbourhoods at night, and roads get thicker as traffic rises.

This is a model for visualisation, not a measurement. See "Known limitations" before drawing conclusions from it.

![Tall amber columns mark job centres at 1 pm, surrounded by lower purple hexagons where people live](docs/screenshots/map.png)

**This city is invented** to show the page. The real map needs the data that the pipeline builds, and it also has a background map.

## What you see

- **Mountains:** Census LODES 8 home (RAC) and job (WAC) counts for every block, summed into H3 hexagons at resolutions 4 to 8. Each zoom level shows a matching resolution. Resident workers are scaled to residents with each county's people-per-worker ratio from the Census 2024 county population estimates (the state's ratio where a county cannot be matched, as in Connecticut).
- **Roads:** FHWA HPMS 2024, interstates through minor arterials (`F_SYSTEM` 1 to 4). Each segment's annual average daily traffic (AADT) is spread over the day using its K factor (share of daily traffic in the peak hour) and D factor (share in the peak direction). Missing K or D values are filled with the median for that state and road class. The lane pointing toward the nearest job hub carries the morning peak.
- **Assumed:** peaks happen at about 8 am and 5 pm, mornings flow toward job hubs, and 75% of workers are away from home at the weekday peak (25% on weekends).

## What is included and what is downloaded

Included: the web page, the data pipeline and the Docker files. **No map data is included.** The page shows "No map data yet" until you build it.

The pipeline downloads these into `tide-data/data/raw/`:

| File | From | Notes |
|---|---|---|
| `co-est2024-alldata.csv` | www2.census.gov (Population Estimates, Vintage 2024) | one file, all counties |
| `<state>_xwalk.csv.gz`, `rac_<year>.csv.gz`, `wac_<year>.csv.gz` | lehd.ces.census.gov (LODES 8) | three files per state you ask for; the newest year each state has |
| `hpms2024.zip` | arcgis.com (BTS National Transportation Atlas Database) | **the whole country, even if you ask for one state** |

Size and time (recorded by the author from earlier runs, not re-measured; yours will differ): the first one-state run downloads about 2.6 GB, then takes about 5 minutes; the whole country takes a few hours; keep about 15 GB free for `tide-data/`, plus space for Docker images.

Building the Docker images also downloads the Python, Debian and Caddy base images, Python packages, and the tippecanoe 2.79.0 source from GitHub.

When you view the map, your browser loads MapLibre GL JS and PMTiles from unpkg.com, fonts from Google Fonts, and the basemap from CARTO, so it needs internet access.

## Requirements

- Docker with Docker Compose v2 (Docker Desktop on Windows or macOS; Docker Engine plus the Compose plugin on Linux).
- About 15 GB free disk for the whole country.
- A browser with WebGL.

## Install and build the map

1. Install Docker. On Windows or macOS, download Docker Desktop from https://www.docker.com/products/docker-desktop/, run the installer, start Docker Desktop, and wait until it says the engine is running. On Linux, follow https://docs.docker.com/engine/install/ for your distribution, including the Compose plugin.
2. Get the code: on this repository's page click **Code**, then **Download ZIP**, and unzip it. (Or `git clone` the address shown under **Code**.)
3. Open a terminal in that folder. Windows: open the folder in File Explorer, click the address bar, type `powershell`, press Enter. macOS: open Terminal, type `cd `, drag the folder onto the window, press Enter. Linux: right-click inside the folder and choose "Open in Terminal", or `cd` to it.
4. Check Docker answers: `docker compose version`
5. Build the data for one state first (two-letter code; Ohio shown):

       docker compose run --rm --build pipeline --states oh

   It is finished when you see a line starting with a time and `done:` listing `hex.pmtiles` and `roads.pmtiles`.
6. Start the map:

       docker compose up -d --build

7. Open http://localhost:8203 in your browser.
8. For the whole country run `docker compose run --rm --build pipeline` (no `--states`), then reload the page with Ctrl+F5 (Cmd+Shift+R on macOS).
9. To stop the map: `docker compose down`. To start it again: `docker compose up -d`.

## Using the map

- Drag to pan; scroll to zoom; right-drag (or Ctrl+drag) to tilt and rotate. The buttons at top right also zoom and reset north.
- **Play / Pause** runs or stops the clock; drag the slider to pick a time.
- **Slow**, **1x**, **3x** set the speed.
- The **Weekday / Weekend** list switches the day type.
- **Mountains** and **Roads** show or hide each layer.
- **How it works** shows the method and the data vintage.
- Click a hexagon or a road for its numbers.
- If your system asks for reduced motion, the clock starts paused.

## Options

Pipeline command-line options (after `pipeline`):

| Option | Default | Meaning |
|---|---|---|
| `--states` | `all` | Comma list of two-letter codes, such as `oh,in,ky` (50 states and `dc`) |
| `--stage` | `all` | `lodes`, `roads`, `tiles` or `all`. They run in that order; `roads` needs the job hubs from `lodes`, and `tiles` needs the output of the earlier stages |

Settings in `.env` (optional; copy `.env.example` to `.env`):

| Setting | Default | Meaning |
|---|---|---|
| `TIDE_DATA` | `./tide-data` | Where downloads, working files and tiles go. A relative path must start with `./` |
| `TIDE_PORT` | `8203` | Local port for the map |
| `TIDE_TUNNEL_TOKEN` | empty | Cloudflare Tunnel token, only for public access |
| `COMPOSE_PROFILES` | unset | Set to `tunnel` to start the tunnel container |

Data source overrides, read by `pipeline/build.py`: `LODES_BASE`, `POP_URL`, `HPMS_URL` (`file://` addresses work too). `docker-compose.yml` does not pass them through; add them to a command with `-e`, for example `docker compose run --rm -e HPMS_URL=<address> pipeline --stage roads`.

The starting view is the whole contiguous United States. To change it, edit `center` and `zoom` in `site/index.html` and run `docker compose up -d --build`.

## Permissions

No accounts or API keys are needed for the data or the local map. Your user must be allowed to run Docker. The tunnel option needs a Cloudflare account.

## Safety notes

- Everything is written under `TIDE_DATA`. The pipeline replaces its working files and tiles on each run; new tiles are swapped in only after they build successfully. To reclaim space, delete that folder yourself.
- On Linux, files the containers create are owned by root.
- The map listens on `127.0.0.1` only, so other computers cannot reach it. The tiles are served with `Access-Control-Allow-Origin: *`; they contain only public data.
- Turning on the tunnel makes the map public to whatever hostname you configure, with no login. To do that: in the Cloudflare dashboard go to Zero Trust, Networks, Tunnels; create a tunnel; add a public hostname pointing at `http://web:80`; put the token in `TIDE_TUNNEL_TOKEN` in `.env`; uncomment `COMPOSE_PROFILES=tunnel`; run `docker compose up -d --build`.
- **Basemap terms:** the background map is CARTO Dark Matter. **Check CARTO's basemap terms before any commercial or heavy use, or before making the map public** (https://carto.com/basemaps). You can replace the `DARK` address in `site/index.html` with another MapLibre style; update the attribution there to match.

## Known limitations

- The time-of-day curve is a model. Peak times and the share of workers away are fixed and the same everywhere.
- Roads whose K factor is below about 7.8% get no commute peak: the model's midday baseline already reaches that share. Very high K factors (above roughly 19%) cannot be reached either and are drawn lower than reported.
- Every LODES job is treated as a commute, including remote and very long-distance jobs. LODES does not cover all workers, and states publish different latest years.
- With only some states loaded, commutes across the edge of your selection are one-sided.
- K and D factors are reported only on HPMS sample sections. FHWA notes that North Dakota and New Jersey are missing substantial portions of data.
- The figures at top right count what is drawn on screen, and show a dash when Mountains is off.
- A few hexagons crossing the date line in the western Aleutians are left out.
- Puerto Rico and other territories are not included.

## Troubleshooting

| Problem | What to do |
|---|---|
| "No map data yet" | Run step 5, then reload. If you set `TIDE_DATA`, use the same `.env` for both commands |
| Old data still showing | Reload with Ctrl+F5 (tiles are cached for a day) |
| `port is already allocated` | Set another `TIDE_PORT` in `.env`, then `docker compose up -d` |
| `retry ... for <url>` then `could not download` | Check your connection and that the source site is up, then run the same command again |
| "the HPMS download was not a zip file" | The address returned something else. Try again later, or set `HPMS_URL` |
| Pipeline stops with `Killed` | Give Docker more memory (Docker Desktop: Settings, Resources), or build fewer states |
| Dark background with no coastlines or borders | The CARTO basemap could not be loaded |

## Development

Tests use small made-up inputs and need no network:

    python -m venv .venv
    .venv/bin/pip install -r pipeline/requirements.txt pytest      # Windows: .venv\Scripts\pip
    .venv/bin/python -m pytest -q tests                            # Windows: .venv\Scripts\python

`site/index.html?geojson=1` is a test mode that reads `h4.geojson` to `h8.geojson` and `roads.geojson` from `site/data/dev/` instead of the tiles (you supply those files).

| Path | What it is |
|---|---|
| `pipeline/build.py` | The three data stages |
| `pipeline/Dockerfile` | Python 3.12 and tippecanoe |
| `site/index.html` | The MapLibre page |
| `web.Dockerfile`, `Caddyfile` | Static web server |
| `docker-compose.yml`, `.env.example` | Services `pipeline`, `web`, `tunnel` and settings |
| `tests/` | Tests |

## Data sources

- U.S. Census Bureau, LEHD Origin-Destination Employment Statistics (LODES) 8: https://lehd.ces.census.gov/data/
- U.S. Census Bureau, county population estimates, Vintage 2024: https://www.census.gov/programs-surveys/popest.html
- Federal Highway Administration HPMS 2024, via BTS NTAD: https://geodata.bts.gov/datasets/5e6a977c2d7c4ec1bdc82e684d3384f2/about
- Basemap: © CARTO, © OpenStreetMap contributors

This project is not endorsed by any of these organisations.

## License

MIT, see `LICENSE`. Third-party software, fonts and data keep their own terms; see `THIRD-PARTY-NOTICES.md`.
