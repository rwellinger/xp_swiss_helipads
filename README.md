# Swiss Hospital Helipads

X-Plane 12 scenery pack **CH_Hospital_Helipads**: Swiss hospital helipads (incl. rooftop pads)
with the surrounding hospital buildings, generated from open data, so HEMS missions
(e.g. with SimRESC) can actually land at the hospital.

**Download:** the ready-to-use pack is attached to each
[GitHub release](https://github.com/rwellinger/xp_swiss_helipads/releases) as
`CH_Hospital_Helipads-<version>.zip`. Unzip it into `Custom Scenery` (or your scenery
manager's folder) and make sure it is listed **above** `*Global Airports*` in
`scenery_packs.ini`.

**Compatibility:** tested only with the X-Plane default scenery and simHeaven, not with
the many payware or freeware sceneries available worldwide. The pack is free; using it
is your own choice.

Hospitals:
- **LSHI – Inselspital Bern** (rooftop pad on Operationstrakt Ost, 50 campus buildings)
- **LSHA – Kantonsspital Aarau** (rooftop pad H1 + ground pad H2, 38 campus buildings;
  replaces XLS000D – exists in Global Airports at the same site, but only at ground level)
- **LSHJ – Universitäts-Kinderspital Zürich** (new site Lengg, rooftop pad, 2 campus buildings;
  replaces XLS000P – exists in Global Airports, but at the old site in Hottingen)
- **LSHG – Kantonsspital St. Gallen** (rooftop pad on Haus 07A, 47 campus buildings;
  replaces XLS0010 – exists in Global Airports, but on the old pad ~140 m north)
- **LSHN – Ostschweizer Kinderspital St. Gallen** (new building on the KSSG campus, opened
  2026-09, rooftop pad, 2 campus buildings; replaces XLS000Z – exists in Global Airports, but
  at the old site on Claudiusstrasse)
- **LUKS – Luzerner Kantonsspital** (two rooftop pads H1 "LUKS 1" + H2 "LUKS 2" on Haus 31,
  33 campus buildings; no Gateway heliport). H2's deck height is estimated (platform built after
  the 2020 swisstopo flight); the new Haus 36 (Kinderspital / Frauenklinik) is left out until
  newer swisstopo heights exist
- **SEBU – Spital Burgdorf** (ground pad, 8 campus buildings)
- **SELA – Spital Langnau** (raised deck 4.4 m above ground, 7 campus buildings)
- **HFRF – HFR Fribourg Hôpital cantonal** (rooftop pad, 9 campus buildings)
- **BSSO – Bürgerspital Solothurn** (ground pad, 21 campus buildings)
- **SZBI – Spitalzentrum Biel** (rooftop pad, 11 campus buildings)
- **LSHK – Spital Interlaken** (rooftop pad H1 + ground pads H2, H3, 15 campus buildings;
  replaces XLS0014 – exists in Global Airports at the same site, but 2D only, without H1's deck)
- **LSH8 – Spital Thun** (rooftop pad, 8 campus buildings; no helipad in OSM, the outline comes
  from the swisstopo surface model)
- **FMIF – Spital Frutigen** (rooftop pad, 2 campus buildings)
- **SROL – SRO Spital Langenthal** (ground pad, 10 campus buildings)
- **HIAA – Hirslanden Klinik Aarau** (rooftop pad, 6 campus buildings)
- **SLIM – Spital Limmattal**, Schlieren (rooftop pad, raised deck with safety net, 8 campus buildings)
- **SLAU – Spital Laufenburg** (ground pad, 3 campus buildings)
- **SMUR – Spital Muri** (ground pad, 6 campus buildings)
- **LSHZ – Universitätsspital Zürich** (rooftop pad, 67 campus buildings;
  replaces XLS000W – exists in Global Airports at the same site, but 2D only, without the deck)
- **LSHW – Kantonsspital Winterthur** (two rooftop pads H1 + H2, 22 campus buildings;
  replaces XLS000Y – exists in Global Airports at the same site, but 2D only at ground level)
- **STRI – Stadtspital Triemli**, Zürich (rooftop pad H1 on Haus 3 + ground pad H2, 29 campus
  buildings; replaces XLS000O – exists in Global Airports at the same site, but without the
  rooftop deck; airport id stays XLS000O)
- **HIZH – Klinik Hirslanden Zürich** (rooftop pad on a raised platform, 3 campus buildings)
- **SUST – Spital Uster** (rooftop pad, 6 campus buildings)
- **SEHO – See-Spital Horgen** (rooftop pad, 8 campus buildings)
- **EHYV – Hôpital d'Yverdon-les-Bains** (raised deck beside the main building, 15.7 m above
  ground, 6 campus buildings)
- **RSBJ – Hôpital de Sainte-Croix** (ground pad, 5 campus buildings)
- **EHSL – Hôpital de Saint-Loup**, Pompaples (ground pad, 14 campus buildings)
- **HIBP – HIB Payerne** (ground pad, 14 campus buildings)
- **RHVT – RHNe Val-de-Travers**, Couvet (rooftop pad, 1 campus building)

Ids without an official code (SEBU, SELA, HFRF, BSSO, SZBI, FMIF, SROL, HIAA, SLIM, SLAU, SMUR,
STRI, HIZH, SUST, SEHO, EHYV, RSBJ, EHSL, HIBP, RHVT): operator abbreviation +
site, checked to be free in the Gateway. They exist only in X-Plane: its own GPS units, FMS and
map find them (they read the pack's apt.dat), a GTN add-on (TDS GTNXi, RealityXP GTN) does not.
For the GTN the pack ships `user.wpt`, a Garmin user waypoint file with one waypoint per pad
(`LSHI`, `LSHKH2`, ...; St. Gallen is `KSSG`, as `LSHG` is the Gampel heliport in the
Garmin/Navigraph database); the pack's own `README.md` describes the import (TDS GTNXi: copy it to
`C:\ProgramData\TDS\GTNXi\`, then Home > Waypoints > Import Waypoints).

Already in X-Plane (not in this pack): hospitals whose helipad the X-Plane Gateway or another
pack already models correctly are listed here instead of being onboarded.
- **Stadtspital Waid**, Zürich – XLS000Q (Global Airports): ground pad at the right site

Finding a heliport in X-Plane: in the map / location search enter its airport id (column
"Airport ID" in the pack's README, e.g. `XLS000O` for Triemli) or simply a word of the
hospital name, e.g. "Triemli" or "Insel". Made-up ids that replace a Gateway entry
(STRI) are not searchable in X-Plane.

The built pack carries its own `README.md` listing every heliport (airport id, pads, deck
height), generated by `build_scenery.py`.

## How it works

| Step | Source / tool |
|---|---|
| Pad outline, campus area, building footprints | OpenStreetMap (Overpass API) |
| Roof / deck heights | swisstopo **swissSURFACE3D** raster (DSM, 0.5 m) |
| Terrain heights | swisstopo height service (swissALTI3D) |
| X-Plane ground height | terrain mesh + elevation raster of the X-Plane 12 global scenery DSF |
| DSF compile | Laminar **DSFTool** (xptools) |

Generated per hospital:

- `apt.dat` heliport entry (transparent helipad; hard textured deck lives in the OBJ)
- helideck marking (steel grating, red circle with Swiss cross and H) scaled to the pad, and
  a 1.5 m perimeter safety net when the deck sits at least 1 m above the roof below it
- night lighting after the BAZL guideline for hospital landing sites (3.11): green
  perimeter lights (rooftop max. 3 m apart, ground 5 m), corner floodlights, a lit windsock
  turning with the wind (10 m from the pad edge on a roof / open ground, else left out), red obstacle lights on campus buildings rising above the deck
  near the pad (and on any building of 60 m or more), optional heliport beacon (white
  Morse "H", `"beacon": true`); lit windows on the shared facade texture (`facade_LIT.png`)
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

## Release (maintainer, macOS)

```bash
make help                       # all targets
make install                    # build + install into $XPLANE_ROOT/xplaunchData/Scenery
make release VERSION=0.3.0      # build, zip, tag, push, GitHub release (needs gh)
```

The build needs the local X-Plane 12 global scenery and the swisstopo tiles in `data/`,
so releases are built locally, not in GitHub Actions. Add a `### What's New in v0.3`
section to `RELEASE.md` first; `make release` refuses to run without it. The ZIP also
carries `ABOUT.pdf` (developer page + licence notice), rendered by `scripts/make_about.py`
with the photo from a pinned [xp_wellys_about](https://github.com/rwellinger/xp_wellys_about)
tag (`ABOUT_VERSION` in the Makefile, fetched into `vendor/`).

## Licence

Code: MIT, see [`LICENSE`](LICENSE). The derived data keeps its own licences:


- OpenStreetMap data © OpenStreetMap contributors, ODbL
- swisstopo data: free geodata of the Swiss Confederation (OGD), source: Federal Office of Topography swisstopo
