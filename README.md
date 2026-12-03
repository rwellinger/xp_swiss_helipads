# xp_swiss_helipads

X-Plane 12 scenery pack **CH_Hospital_Helipads**: Swiss hospital helipads (incl. rooftop pads)
with the surrounding hospital buildings, generated from open data, so HEMS missions
(e.g. with SimRESC) can actually land at the hospital.

Hospitals:
- **LSHI – Inselspital Bern** (rooftop pad on Operationstrakt Ost, 50 campus buildings)
- **LSHA – Kantonsspital Aarau** (rooftop pad H1 + ground pad H2, 38 campus buildings;
  replaces Gateway heliport XLS000D)

## How it works

| Step | Source / tool |
|---|---|
| Pad outline, campus area, building footprints | OpenStreetMap (Overpass API) |
| Roof / deck heights | swisstopo **swissSURFACE3D** raster (DSM, 0.5 m) |
| Terrain heights | swisstopo height service (swissALTI3D) |
| X-Plane ground height | elevation raster inside the X-Plane 12 global scenery DSF |
| DSF compile | Laminar **DSFTool** (xptools) |

Generated per hospital:

- `apt.dat` heliport entry (transparent helipad; hard textured deck lives in the OBJ)
- one OBJ per building, placed with plain `OBJECT` on the X-Plane terrain
  (`OBJECT_MSL` put objects far below the ground in X-Plane, so it is not used)
- exclusion zones for the hospital grounds, plus the X-Plane autogen/forest polygons
  that the exclusion would wipe out, re-emitted with the hospital area cut out
  (`scripts/autogen_restore.py`), so the city around the hospital stays intact

## Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS: source .venv/bin/activate
pip install -r requirements.txt
```

Download xptools from <https://developer.x-plane.com/tools/xptools/> and unpack it to
`tools/xptools/` (so `tools/xptools/tools/DSFTool[.exe]` exists).

Environment (defaults are for the original Windows machine):

| Variable | Default |
|---|---|
| `XPLANE_ROOT` | `C:\flightsim\xp12` |
| `DSFTOOL` | `tools/xptools/tools/DSFTool[.exe]` |

swissSURFACE3D tiles go to `data/swisssurface3d/<E>-<N>.tif` (1 km LV95 tiles, from
`https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swisssurface3d-raster`).
`fetch_campus.py --extent-only` lists the tiles a hospital needs.

## Adding a hospital

1. Create `hospitals/<ICAO-or-id>_<name>.json` (see `hospitals/LSHI_inselspital.json`):
   pad polygon, deck height (`scripts/roof_height.py`), terrain height, pad building,
   OSM campus area way id(s).
2. `python scripts/fetch_campus.py hospitals/<file>.json` → writes `hospitals/<id>.campus.json`.
   The Overpass answer is cached in `data/osm/<id>.json`; add `--refresh` to query OSM again.
   Multipolygon buildings (incl. courtyards) are supported; roofs with clearly different
   levels get extra "part" blocks. If the hospital already exists on the X-Plane Gateway,
   set `"apt": {"id": "<gateway id>"}` so this pack replaces it (see `LSHA_kantonsspital_aarau.json`);
   ground-level pads go into `"ground_pads"`.
3. Build and install:

```bash
python scripts/build_scenery.py --install "<X-Plane>/Custom Scenery"
```

X-Plane puts the new pack at the top of `scenery_packs.ini`, which it must be
(above SFD / global airports) for the exclusions to work.

When a scenery manager handles activation (e.g. xplaunch on macOS), install into its
storage folder instead and enable the pack there; the manager links it into `Custom Scenery`:

```bash
python scripts/build_scenery.py --install "<X-Plane>/xplaunchData/Scenery"
```

All objects are forced visible via `sim/require_object`, so the pad building shows up at
any "world objects" density setting.

## Data licences

- OpenStreetMap data © OpenStreetMap contributors, ODbL
- swisstopo data: free geodata of the Swiss Confederation (OGD), source: Federal Office of Topography swisstopo
