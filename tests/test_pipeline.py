"""Small synthetic-input tests for the data pipeline. No network access."""
import gzip
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import h3
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
import build  # noqa: E402


def test_parse_states():
    assert build.parse_states("OH, in,oh,") == ["oh", "in"]
    assert build.parse_states("ALL") == build.STATES
    assert len(build.STATES) == len(build.FIPS) == 51
    for bad in ("xx", "", "oh,zz"):
        with pytest.raises(ValueError):
            build.parse_states(bad)


def test_people_per_worker():
    pop = pd.Series({"39001": 2000, "39003": 9000, "09110": 4000})
    workers = pd.Series({"39001": 1000, "39003": 1000, "09001": 2000, "72001": 10})
    ppw = build.people_per_worker(pop, workers)
    assert ppw["39001"] == 2.0
    assert ppw["39003"] == 4.0       # clipped
    assert ppw["09001"] == 2.0       # no county row: state ratio
    assert ppw["72001"] == 2.1       # nothing known


def test_road_name():
    assert build.road_name(None) == ""
    assert build.road_name(float("nan")) == ""
    assert build.road_name(70.0) == "70"
    assert build.road_name(" I-70 ") == "I-70"


@pytest.mark.parametrize("k", [0.08, 0.09, 0.12, 0.18])
def test_peak_hour_equals_k(k):
    lam, integ = build.shape_for_k(k)
    curve = build.BASE + lam * build.PEAKS
    assert curve.max() / integ == pytest.approx(k, abs=1e-4)


def test_low_k_has_no_commute_peak():
    # documented limitation: the midday base alone already peaks near 7.8 % of the day's traffic
    lam, integ = build.shape_for_k(0.05)
    assert lam == pytest.approx(0, abs=1e-6)
    assert 0.075 < build.BASE.max() / integ < 0.080


def test_hex_feature():
    f = build.hex_feature(h3.latlng_to_cell(38.5, -96.0, 6), {"id": 1})
    ring = f["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1] and -97 < ring[0][0] < -95 and 38 < ring[0][1] < 39
    assert build.hex_feature(h3.latlng_to_cell(52.0, 180.0, 4), {}) is None  # antimeridian


def test_page_uses_same_time_model():
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    assert "0.15 + 0.6 * gauss(t, 13.5, 4)" in html
    assert "gauss(t, 7.9, 0.9)" in html and "gauss(t, 17.3, 1.1)" in html


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_page_script_parses(tmp_path):
    html = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    js = tmp_path / "page.js"
    js.write_text(html.split("<script>")[1].split("</script>")[0], encoding="utf-8")
    subprocess.run(["node", "--check", str(js)], check=True)


def write_gz(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        f.write(text)


def test_stage_lodes(tmp_path, monkeypatch):
    src = tmp_path / "lodes"
    home, job = "390490001001000", "390490002001000"
    write_gz(src / "oh" / "oh_xwalk.csv.gz",
             f"tabblk2020,blklatdd,blklondd\n{home},38.50,-96.00\n{job},38.60,-96.00\n")
    write_gz(src / "oh" / "rac" / "oh_rac_S000_JT00_2022.csv.gz", f"h_geocode,C000\n{home},20000\n")
    write_gz(src / "oh" / "wac" / "oh_wac_S000_JT00_2022.csv.gz", f"w_geocode,C000\n{job},20000\n")
    pop = tmp_path / "pop.csv"
    pop.write_text("SUMLEV,STATE,COUNTY,POPESTIMATE2024\n050,39,049,40000\n")
    monkeypatch.setattr(build, "RAW", tmp_path / "raw")
    monkeypatch.setattr(build, "WORK", tmp_path / "work")
    monkeypatch.setattr(build, "LODES_BASE", "file://" + str(src))
    monkeypatch.setattr(build, "POP_URL", "file://" + str(pop))

    build.stage_lodes(["oh"])

    meta = json.loads((tmp_path / "work" / "lodes_meta.json").read_text())
    assert meta["totals"] == {"res": 40000, "wk": 20000, "w": 20000}
    assert meta["years"] == {"oh": {"rac": 2022, "wac": 2022}}
    for r in build.RES:
        feats = [json.loads(x) for x in (tmp_path / "work" / f"h{r}.geojsonl").read_text().splitlines()]
        assert sum(f["properties"]["w"] for f in feats) == 20000
    assert len(json.loads((tmp_path / "work" / "hubs.json").read_text())) == 1


def test_stage_roads(tmp_path, monkeypatch):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import LineString
    gdf = gpd.GeoDataFrame(
        {"aadt": [10000, 20000], "f_system": [1, 1], "stateid": [39, 39],  # no k_factor column at all
         "dir_factor": [60.0, np.nan], "routename": [None, "Main"], "route_number": [70.0, np.nan]},
        geometry=[LineString([(-96.0, 38.0), (-96.0, 38.1)]), LineString([(-96.0, 38.2), (-96.0, 38.1)])],
        crs="EPSG:4326")
    gdf.to_file(tmp_path / "roads.gpkg", driver="GPKG")
    with zipfile.ZipFile(tmp_path / "hpms.zip", "w") as z:
        z.write(tmp_path / "roads.gpkg", "roads.gpkg")
    work = tmp_path / "work"
    work.mkdir()
    (work / "hubs.json").write_text(json.dumps([[38.5, -96.0, 50000]]))
    monkeypatch.setattr(build, "RAW", tmp_path / "raw")
    monkeypatch.setattr(build, "WORK", work)
    monkeypatch.setattr(build, "HPMS_URL", "file://" + str(tmp_path / "hpms.zip"))

    build.stage_roads(["oh"])

    a, b = [json.loads(x)["properties"] for x in (work / "roads.geojsonl").read_text().splitlines()]
    assert (a["n"], b["n"]) == ("70", "Main")
    assert a["k"] == 0.09 and a["d"] == 0.6 and b["d"] == 0.6  # class default K, state median D
    assert a["g"] > 0      # drawn toward the hub
    assert b["g"] < 0      # drawn away from it


def test_bad_hpms_download_is_not_kept(tmp_path, monkeypatch):
    pytest.importorskip("geopandas")
    bad = tmp_path / "bad.zip"
    bad.write_text('{"error": 1}')
    monkeypatch.setattr(build, "RAW", tmp_path / "raw")
    monkeypatch.setattr(build, "WORK", tmp_path / "work")
    monkeypatch.setattr(build, "HPMS_URL", "file://" + str(bad))
    with pytest.raises(SystemExit):
        build.stage_roads(["oh"])
    assert not (tmp_path / "raw" / "hpms2024.zip").exists()
