#!/usr/bin/env python3
"""US Daily Tide data pipeline.

Stages (run all, or pick with --stage):
  lodes  Census LODES home/work counts for every state -> H3 hexes (res 4-8) + job hubs
  roads  FHWA HPMS 2024 roads -> lines carrying AADT, K/D peak factors and per-hour coefficients
  tiles  tippecanoe -> /out/hex.pmtiles and /out/roads.pmtiles, plus /out/meta.json

Downloads are cached in $RAW, so re-runs do not fetch finished files again (a half-finished file
starts over). Intermediate files go to $WORK.
Every source URL can be overridden with an environment variable (file:// paths work too).
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import h3
import numpy as np
import pandas as pd
import requests

RAW = Path(os.environ.get("RAW", "/data/raw"))
WORK = Path(os.environ.get("WORK", "/data/work"))
OUT = Path(os.environ.get("OUT", "/out"))
LODES_BASE = os.environ.get("LODES_BASE", "https://lehd.ces.census.gov/data/lodes/LODES8")
POP_URL = os.environ.get("POP_URL", "https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/counties/totals/co-est2024-alldata.csv")
HPMS_URL = os.environ.get("HPMS_URL", "https://www.arcgis.com/sharing/rest/content/items/5e6a977c2d7c4ec1bdc82e684d3384f2/data")
STATES = ("al ak az ar ca co ct de dc fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt ne nv nh nj nm "
          "ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy").split()
FIPS = dict(zip(STATES, "01 02 04 05 06 08 09 10 11 12 13 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31 32 33 34 35 "
                        "36 37 38 39 40 41 42 44 45 46 47 48 49 50 51 53 54 55 56".split()))
RES = [4, 5, 6, 7, 8]
HEX_ZOOMS = {4: (0, 3), 5: (4, 5), 6: (6, 7), 7: (8, 9), 8: (10, 13)}  # tile zooms each resolution is shown at
ROAD_MINZOOM = {1: 3, 2: 5, 3: 7, 4: 9}  # by HPMS F_SYSTEM: interstate, freeway/expressway, principal art., minor art.
UA = {"User-Agent": "us-daily-tide/1.0"}


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------------------------------------------------------- small helpers
def parse_states(text):
    """'all' or a comma list of two-letter codes -> list of state codes. Raises ValueError on unknown codes."""
    if text.strip().lower() == "all":
        return list(STATES)
    sts = list(dict.fromkeys(s.strip().lower() for s in text.split(",") if s.strip()))
    bad = [s for s in sts if s not in FIPS]
    if bad or not sts:
        raise ValueError(f"unknown state code(s): {', '.join(bad) or '(none given)'}")
    return sts


def people_per_worker(county_pop, county_workers):
    """County population / resident workers, clipped to 1.3-4.0. Both Series are indexed by 5-digit county FIPS.

    A county with no population row (Connecticut: LODES blocks use the old counties, the 2024 estimates use
    planning regions) gets its state's ratio. 2.1 is the last resort.
    """
    workers = county_workers.replace(0, np.nan)
    ppw = county_pop.reindex(workers.index) / workers
    state_pop = county_pop.groupby(county_pop.index.str[:2]).sum()
    state_workers = county_workers.groupby(county_workers.index.str[:2]).sum().replace(0, np.nan)
    state_ppw = state_pop.reindex(state_workers.index) / state_workers
    fallback = pd.Series(state_ppw.reindex(workers.index.str[:2]).values, index=workers.index)
    return ppw.fillna(fallback).clip(1.3, 4.0).fillna(2.1)


def road_name(value):
    """Route name or number as text; missing values (None/NaN) become ''."""
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


# ---------------------------------------------------------------- downloads
def fetch(url, dest):
    """Download url to dest once. Accepts file:// URLs for offline tests."""
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    if url.startswith("file://"):
        shutil.copy(url[7:], dest)
        return dest
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(4):
        try:
            with requests.get(url, stream=True, timeout=120, headers=UA) as r:
                r.raise_for_status()
                total, done, last = int(r.headers.get("Content-Length", 0)), 0, 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        done += len(chunk)
                        if done - last > 200 << 20:
                            log(f"  {dest.name}: {done >> 20} MB" + (f" of {total >> 20} MB" if total else ""))
                            last = done
            part.rename(dest)
            return dest
        except Exception as e:  # network hiccup: back off and retry
            log(f"  retry {attempt + 1} for {url}: {e}")
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"could not download {url}")


def listdir(url):
    if url.startswith("file://"):
        return os.listdir(url[7:])
    r = requests.get(url, timeout=60, headers=UA)
    r.raise_for_status()
    return re.findall(r'href="([^"]+)"', r.text)


def latest_year(st, kind):
    pat = re.compile(rf"{st}_{kind}_S000_JT00_(\d{{4}})\.csv\.gz$")
    years = [int(m.group(1)) for n in listdir(f"{LODES_BASE}/{st}/{kind}/") if (m := pat.search(n))]
    return max(years) if years else None


# ---------------------------------------------------------------- shared time model (mirrored in site/index.html)
def gauss(t, m, s):
    return np.exp(-((t - m) ** 2) / (2 * s * s))


T = np.arange(0, 24, 0.05)
BASE = 0.15 + 0.6 * gauss(T, 13.5, 4)
PEAKS = gauss(T, 7.9, 0.9) + gauss(T, 17.3, 1.1)


def shape_for_k(k):
    """Find lam so that max(base+lam*peaks)/integral == K. Returns (lam, integral)."""
    lo, hi = 0.0, 40.0
    for _ in range(40):
        lam = (lo + hi) / 2
        v = BASE + lam * PEAKS
        if v.max() / (v.sum() * 0.05) < k:
            lo = lam
        else:
            hi = lam
    v = BASE + lo * PEAKS
    return lo, v.sum() * 0.05


K_TABLE = {round(k, 3): shape_for_k(k) for k in np.arange(0.040, 0.2505, 0.001)}


# ---------------------------------------------------------------- stage: lodes
def hex_feature(cell, props):
    ring = [(round(lng, 5), round(lat, 5)) for lat, lng in h3.cell_to_boundary(cell)]
    lngs = [p[0] for p in ring]
    if max(lngs) - min(lngs) > 180:  # crosses the antimeridian (western Aleutians): skip
        return None
    ring.append(ring[0])
    return {"type": "Feature", "properties": props, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def stage_lodes(states):
    WORK.mkdir(parents=True, exist_ok=True)
    pop = pd.read_csv(fetch(POP_URL, RAW / "co-est2024-alldata.csv"), encoding="latin-1",
                      dtype={"STATE": str, "COUNTY": str})
    pop = pop[pop["SUMLEV"].astype(int) == 50]
    popmap = pd.Series(pop["POPESTIMATE2024"].values, index=pop["STATE"].str.zfill(2) + pop["COUNTY"].str.zfill(3))

    frames, years = [], {}
    for st in states:
        yr = latest_year(st, "rac")
        yw = latest_year(st, "wac")
        if not yr or not yw:
            log(f"{st}: no LODES files found, skipping")
            continue
        years[st] = {"rac": yr, "wac": yw}
        d = RAW / "lodes" / st
        xw = pd.read_csv(fetch(f"{LODES_BASE}/{st}/{st}_xwalk.csv.gz", d / f"{st}_xwalk.csv.gz"),
                         usecols=["tabblk2020", "blklatdd", "blklondd"], dtype={"tabblk2020": str})
        rac = pd.read_csv(fetch(f"{LODES_BASE}/{st}/rac/{st}_rac_S000_JT00_{yr}.csv.gz", d / f"rac_{yr}.csv.gz"),
                          usecols=["h_geocode", "C000"], dtype={"h_geocode": str})
        wac = pd.read_csv(fetch(f"{LODES_BASE}/{st}/wac/{st}_wac_S000_JT00_{yw}.csv.gz", d / f"wac_{yw}.csv.gz"),
                          usecols=["w_geocode", "C000"], dtype={"w_geocode": str})
        b = pd.DataFrame({"wk": rac.set_index("h_geocode")["C000"]}).join(
            wac.set_index("w_geocode")["C000"].rename("w"), how="outer").fillna(0)
        b = b.join(xw.set_index("tabblk2020"), how="inner")
        b["county"] = b.index.str[:5]
        b["h8"] = [h3.latlng_to_cell(la, lo, 8) for la, lo in zip(b["blklatdd"], b["blklondd"])]
        frames.append(b[["county", "wk", "w", "h8"]])
        log(f"{st}: {len(b):,} blocks, {int(b.wk.sum()):,} resident workers, {int(b.w.sum()):,} jobs (RAC {yr}, WAC {yw})")
    if not frames:
        sys.exit("no LODES data loaded")
    allb = pd.concat(frames)

    # People per resident worker, per county: county population / resident workers (clipped to sane bounds).
    wbc = allb.groupby("county")["wk"].sum()
    ppw = people_per_worker(popmap, wbc)
    allb["res"] = allb["wk"] * allb["county"].map(ppw).fillna(2.1)

    g = allb.groupby("h8")[["res", "wk", "w"]].sum()
    totals = {k: int(v) for k, v in g.sum().items()}
    for r in sorted(RES, reverse=True):
        if r != 8:
            g = g.groupby(g.index.map(lambda c, r=r: h3.cell_to_parent(c, r))).sum()
        area = round(h3.average_hexagon_area(r, "km^2"), 3)
        n = 0
        with open(WORK / f"h{r}.geojsonl", "w") as f:
            for cell, row in g.iterrows():
                if row.res < 1 and row.w < 1:
                    continue
                feat = hex_feature(cell, {"id": cell, "h": int(round(row.res)), "wk": int(row.wk), "w": int(row.w), "a": area})
                if feat:
                    f.write(json.dumps(feat, separators=(",", ":")) + "\n")
                    n += 1
        log(f"res {r}: {n:,} hexes")
        if r == 6:  # job hubs = local maxima of jobs among res-6 hexes, used to tell inbound from outbound
            w = g["w"]
            hubs = [c for c, v in w[w >= 15000].items()
                    if all(w.get(nb, 0) <= v for nb in h3.grid_disk(c, 2) if nb != c)]
            hub_pts = [[*h3.cell_to_latlng(c), int(w[c])] for c in hubs]
            (WORK / "hubs.json").write_text(json.dumps(hub_pts))
            log(f"{len(hub_pts)} job hubs")
    (WORK / "lodes_meta.json").write_text(json.dumps({"years": years, "totals": totals,
                                                      "ppw_median": round(float(ppw.median()), 2)}))


# ---------------------------------------------------------------- stage: roads
def unit_vectors(latlng):
    la, lo = np.radians(latlng[:, 0]), np.radians(latlng[:, 1])
    return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)]


def stage_roads(states):
    import geopandas as gpd
    import pyogrio
    import shapely
    from scipy.spatial import cKDTree

    src = fetch(HPMS_URL, RAW / "hpms2024.zip")
    hp = WORK / "hpms"
    if not hp.exists():
        if not zipfile.is_zipfile(src):  # e.g. an error page saved under the zip's name: don't keep it
            src.unlink()
            sys.exit("the HPMS download was not a zip file; it has been deleted. Check HPMS_URL and run again.")
        log("unzipping HPMS")
        tmp = WORK / "hpms.part"
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(src) as z:
            z.extractall(tmp)
        tmp.rename(hp)  # only a complete unzip is reused
    ds = next((p for p in hp.rglob("*") if p.suffix.lower() in (".gdb", ".gpkg")), None)
    if ds is None:
        sys.exit("no .gdb or .gpkg found inside the HPMS download")

    hubs = np.array(json.loads((WORK / "hubs.json").read_text())) if (WORK / "hubs.json").exists() else np.zeros((0, 3))
    tree = cKDTree(unit_vectors(hubs[:, :2])) if len(hubs) else None
    want = {FIPS[s] for s in states}
    stats, n_out = {}, 0
    with open(WORK / "roads.geojsonl", "w") as out:
        for lyr in pyogrio.list_layers(ds)[:, 0]:
            info = pyogrio.read_info(ds, layer=lyr)
            fl = {f.lower(): f for f in info["fields"]}
            if "aadt" not in fl or "f_system" not in fl:
                continue
            cols = [fl[c] for c in ("aadt", "f_system", "k_factor", "dir_factor", "routename", "route_number", "stateid") if c in fl]
            gdf = pyogrio.read_dataframe(ds, layer=lyr, columns=cols,
                                         where=f"{fl['f_system']} <= 4 AND {fl['aadt']} > 0")
            if gdf.empty:
                continue
            gdf.columns = [c.lower() if c != gdf.geometry.name else c for c in gdf.columns]
            if "stateid" in gdf and want != set(FIPS.values()):
                gdf = gdf[gdf["stateid"].astype(str).str.zfill(2).isin(want)]
                if gdf.empty:
                    continue
            if gdf.crs and gdf.crs.to_epsg() != 4326:
                gdf = gdf.to_crs(4326)
            gdf = gdf.explode(index_parts=False)
            gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty]
            gdf["geometry"] = shapely.force_2d(gdf.geometry.values)

            if gdf.empty:
                continue

            def norm(col, lo, hi):
                v = pd.to_numeric(gdf[col], errors="coerce") if col in gdf else pd.Series(np.nan, index=gdf.index)
                v = v.where(v <= 1, v / 100)  # some states report percent
                return v.where((v >= lo) & (v <= hi))
            gdf["k"], gdf["d"] = norm("k_factor", 0.04, 0.25), norm("dir_factor", 0.5, 0.85)
            for c, dflt in (("k", {1: 0.09, 2: 0.092, 3: 0.095, 4: 0.098}), ("d", {1: 0.55, 2: 0.56, 3: 0.56, 4: 0.57})):
                by = ([gdf["stateid"]] if "stateid" in gdf else []) + [gdf["f_system"]]  # median per state and class
                med = gdf.groupby(by, dropna=False)[c].transform("median")
                gdf[c] = gdf[c].fillna(med).fillna(gdf["f_system"].map(dflt)).fillna(dflt[3])
            # direction relative to the nearest job hub: g > 0 means the line's own direction runs inbound
            coords = [np.asarray(gm.coords) for gm in gdf.geometry]
            a = np.array([c[0][::-1] for c in coords])
            b = np.array([c[-1][::-1] for c in coords])
            g = np.zeros(len(gdf))
            if tree is not None:
                da, ia = tree.query(unit_vectors(a))
                db, _ = tree.query(unit_vectors(b))
                chord = np.linalg.norm(unit_vectors(a) - unit_vectors(b), axis=1)
                near = da * 6371 < 80
                w_in = np.clip((1 + (da - db) / np.maximum(chord, 1e-9)) / 2, 0, 1)
                g = np.where(near, (gdf["d"].values - 0.5) * (2 * w_in - 1), 0)
            gdf["g"] = g
            for row, geom in zip(gdf.itertuples(index=False), gdf.geometry):
                k = round(min(max(row.k, 0.04), 0.25), 3)
                lam, integ = K_TABLE[k]
                aadt = float(row.aadt)
                fs = int(row.f_system)
                name = road_name(getattr(row, "routename", None)) or road_name(getattr(row, "route_number", None))
                props = {"aadt": int(aadt), "k": k, "d": round(float(row.d), 3), "f": fs,
                         "a0": round(aadt / integ, 1), "a1": round(aadt * lam / integ, 1), "g": round(float(row.g), 3),
                         "n": name[:40]}
                feat = {"type": "Feature", "tippecanoe": {"minzoom": ROAD_MINZOOM.get(fs, 9)}, "properties": props,
                        "geometry": shapely.geometry.mapping(shapely.set_precision(geom, 1e-5))}
                out.write(json.dumps(feat, separators=(",", ":")) + "\n")
                n_out += 1
            stats[lyr] = len(gdf)
            log(f"{lyr}: {len(gdf):,} road segments")
    (WORK / "roads_meta.json").write_text(json.dumps({"segments": n_out, "layers": stats}))


# ---------------------------------------------------------------- stage: tiles
def stage_tiles():
    OUT.mkdir(parents=True, exist_ok=True)
    tip = shutil.which("tippecanoe")
    if not tip:
        sys.exit("tippecanoe not found (it is built into the Docker image)")
    layers = [json.dumps({"file": str(WORK / f"h{r}.geojsonl"), "layer": f"h{r}", "minzoom": z0, "maxzoom": z1})
              for r, (z0, z1) in HEX_ZOOMS.items()]
    # build under temporary names, then swap in, so a failed run leaves the previous map intact
    hex_tmp, roads_tmp = OUT / "hex.tmp.pmtiles", OUT / "roads.tmp.pmtiles"
    cmd = [tip, "-o", str(hex_tmp), "--force", "-P", "-Z0", "-z13", "--no-feature-limit",
           "--no-tile-size-limit", "--no-simplification", "--attribution=Census LODES"] + [f"-L{l}" for l in layers]
    log("tippecanoe hexes"); subprocess.run(cmd, check=True)
    hex_tmp.replace(OUT / "hex.pmtiles")
    if (WORK / "roads.geojsonl").exists():
        cmd = [tip, "-o", str(roads_tmp), "--force", "-P", "-l", "roads", "-Z3", "-z13",
               "--drop-densest-as-needed", "--simplification=4", "--attribution=FHWA HPMS 2024",
               str(WORK / "roads.geojsonl")]
        log("tippecanoe roads"); subprocess.run(cmd, check=True)
        roads_tmp.replace(OUT / "roads.pmtiles")
    meta = {"built": time.strftime("%Y-%m-%d")}
    for m in ("lodes_meta.json", "roads_meta.json"):
        if (WORK / m).exists():
            meta.update(json.loads((WORK / m).read_text()))
    (OUT / "meta.json").write_text(json.dumps(meta))
    log("done:", ", ".join(p.name for p in OUT.glob("*.pmtiles")))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", choices=["lodes", "roads", "tiles", "all"], default="all")
    ap.add_argument("--states", default="all", help="comma list like oh,in,ky for a quick test run")
    args = ap.parse_args()
    try:
        sts = parse_states(args.states)
    except ValueError as e:
        ap.error(str(e))
    if args.stage in ("lodes", "all"):
        stage_lodes(sts)
    if args.stage in ("roads", "all"):
        stage_roads(sts)
    if args.stage in ("tiles", "all"):
        stage_tiles()
