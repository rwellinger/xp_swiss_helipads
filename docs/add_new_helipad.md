# Adding a hospital / helipad

The procedure for onboarding a new hospital into the **CH_Hospital_Helipads** pack. Hand this
file to a fresh session together with the hospital name, e.g.:

> Read `docs/add_new_helipad.md` and onboard Kantonsspital Luzern.

`CLAUDE.md` holds the environment and the domain gotchas; read it first. The two existing
hospitals are the reference: `hospitals/LSHI_inselspital.json` (Inselspital Bern, rooftop pad,
pad building defined by hand) and `hospitals/LSHA_kantonsspital_aarau.json` (Kantonsspital
Aarau, rooftop + ground pad, replaces a Gateway heliport, pad building taken from the campus).

The risk in every step is the same: a value that looks plausible but was not measured. Every
height comes from swisstopo, every outline from OSM, and the `sources` block of the hospital
file says which tile, way or relation it came from.

---

## 0. Before starting

- Shell has the conda env (`xp_swiss_helipads_py312`); `echo $XPLANE_ROOT $DSFTOOL` shows both.
- `tools/xptools/tools/DSFTool` exists (see `CLAUDE.md` for the download).
- Ask the user what is not derivable: which pad(s) when a hospital has several, and whether
  ground pads should be included.

## 1. Does it already exist in X-Plane?

Find the **current** pad location first (OSM `aeroway=helipad`, see 2.1 — hospitals move,
e.g. Kinderspital Zürich to Lengg in 2024). Then search the Gateway
(`$XPLANE_ROOT/Global Scenery/Global Airports/Earth nav data/apt.dat`) and every `apt.dat` under
`Custom Scenery` and `xplaunchData/Scenery` for the hospital name, the `icao_code` (OSM `icao=`)
and helipad `102` lines within ~1 km of that location.

- **Exists and fits** (right location; for a rooftop pad: a 3D deck at the right height, check
  in X-Plane): do not onboard. Add it to the README section *Already in X-Plane (not in this
  pack)* with airport id and source (Gateway / pack name), and stop.
- **Exists but does not fit** (old site, ground pad instead of the roof, 2D only): onboard, and
  replace that entry via `apt.id` (2.4). Say which case it is to the user before going on.
- **Does not exist:** onboard.

## 2. Research (OSM, X-Plane Gateway)

1. **Pad outline.** Find the helipad in OSM near the hospital, e.g. via Overpass:
   ```
   [out:json];nwr["aeroway"="helipad"](around:600,<lat>,<lon>);out geom;
   ```
   A rooftop pad must be an area (way with 4+ nodes). If OSM only has a node, stop and ask the
   user — the outline then has to come from somewhere else (orthophoto), and that is a decision.
2. **Pad building.** The OSM building (way or multipolygon relation) under the pad.
3. **Campus area.** The `amenity=hospital` way(s) covering the hospital grounds →
   `campus.osm_areas`. Every OSM building whose centroid lies inside is drawn.
4. **Gateway check.** Search `$XPLANE_ROOT/Global Scenery/Global Airports/Earth nav data/apt.dat`
   for a heliport at this hospital (name `[H] ...`, `1302 icao_code <code>` with the code from
   OSM `icao=`, or helipad `102` lines within ~1 km). If one exists, set
   `"apt": {"id": "<gateway id>", "icao_code": "<code>"}` so this pack replaces it instead of
   adding a duplicate (see LSHA, which replaces `XLS000D`). A Gateway entry can be out of date:
   LSHJ's `XLS000P` still sat at the old Kinderspital site 2.3 km away — search by name and
   code, not only by distance.
5. **Id.** File and airport id: the ICAO-style code of the heliport if there is one (`LSHx`);
   otherwise ask the user. The id names the files (`hospitals/<id>_<name>.json`,
   `hospitals/<id>.campus.json`, `objects/<id>_*.obj`).

## 3. swisstopo heights

1. **DSM tiles (swissSURFACE3D raster, 0.5 m, 1 km LV95 tiles).** Look up the tiles via STAC:
   ```
   https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swisssurface3d-raster/items?bbox=<w>,<s>,<e>,<n>
   ```
   Each item has a `..._0.5_2056_5728.tif` asset. Save it as `data/swisssurface3d/<E>-<N>.tif`
   (e.g. `2598-1199.tif`). Once the hospital file exists, `fetch_campus.py --extent-only` lists
   every tile the campus needs — campuses often span 2–4 tiles.
2. **Deck height.** `python scripts/roof_height.py data/swisssurface3d/<tile>.tif "lat,lon;lat,lon;..."`
   with the pad polygon. Use the median as `deck_msl` when p25..p75 are tight (< ~0.5 m); a wide
   spread means railings, lights or a sloped deck — look at the distribution before choosing.
3. **Terrain.** swisstopo height service (swissALTI3D) at the pad centre (LV95 coordinates):
   `https://api3.geo.admin.ch/rest/services/height?easting=<E>&northing=<N>&sr=2056` → `terrain_msl`.
   `deck_msl - terrain_msl` is the deck height above ground; the build places it on the X-Plane
   ground, not on swisstopo terrain.

## 4. Write `hospitals/<id>_<name>.json`

Copy the closer of the two references. Fields:

| Field | Content |
|---|---|
| `id`, `name`, `city` | `name` in Gateway style: `[H] <Hospital>` |
| `apt` | only when replacing a Gateway heliport (step 2.4) |
| `sources` | OSM ways/relations, swisstopo tile ids + year, terrain value |
| `pad.polygon` | `[lat, lon]` corners of the OSM pad way (no closing duplicate) |
| `pad.deck_msl`, `pad.terrain_msl` | step 3 |
| `ground_pads` | ground-level pads drawn by X-Plane (apt.dat surface, `2` = concrete) |
| `base_below_ground_m` | `10.0` (walls reach below ground to hide terrain mismatch) |
| `buildings` | see below |
| `campus.osm_areas`, `campus.skip_buildings` | step 2.3; OSM ids to leave out |
| `exclude` | `{"buildings_margin_m": 8, "trees_radius_m": 120}` unless there is a reason |

**The pad building — two ways, both in use:**

- **From the campus (LSHA, simpler).** `"buildings": []`. The OSM pad building is drawn as an
  ordinary campus building; the build caps the roof of any campus building whose footprint
  intersects the pad to 0.3 m below the deck. The pad block + hard deck come from the pad polygon.
- **Defined by hand (LSHI).** The pad building goes into `buildings` with its footprint and
  `roof_msl`, and its OSM id into `campus.skip_buildings` so it is not drawn twice. Use this when
  the OSM building does not fit (wrong outline, the pad spans several OSM buildings, ...).

## 5. Campus

```bash
python scripts/fetch_campus.py hospitals/<id>_<name>.json --extent-only   # tiles needed
python scripts/fetch_campus.py hospitals/<id>_<name>.json                 # writes hospitals/<id>.campus.json
```

The Overpass answer is cached in `data/osm/<id>.json`; `--refresh` queries OSM again. Read the
printed list, don't just count it:

- heights (`h=`) plausible for each building; outliers are usually cranes, trees over low
  buildings or tunnels;
- `+ high part` blocks where a tower stands on a podium;
- buildings that should not be there (parking decks, neighbours inside the area) →
  `skip_buildings`, rerun.

## 6. Build and check the output

```bash
python scripts/build_scenery.py --install "$XPLANE_ROOT/xplaunchData/Scenery"
```

Check in the console:

- `<id>: X-Plane ground ... deck ... m AGL -> ... m (... ft)` — deck AGL matches step 3;
  X-Plane ground may differ from swisstopo terrain by a few metres, that is expected.
- `skip ...: footprint not triangulable` — each one is a missing building; look at it.
- `autogen/forest restore: ... dropped` — dropped polygons leave gaps around the hospital.
- DSFTool converted every tile without error.

Optionally verify the DSF: `"$DSFTOOL" --dsf2text "build/CH_Hospital_Helipads/Earth nav data/<folder>/<tile>.dsf" -`
must contain `PROPERTY sim/require_object 0/0` and the `OBJECT_DEF objects/<id>_building.obj`.

## 7. Test in X-Plane (the user flies, Claude reads the log)

The user activates `CH_Hospital_Helipads` in xplaunch (macOS) and starts at `<id>` / `H1`,
**with "world objects" density at medium or lower** — that is where missing objects show up.

- The helicopter spawns **on the deck**, not on the ground below it.
- Pad building and campus buildings are all there; nothing floats or sinks.
- Autogen around the hospital is intact (no meadow beyond the campus).
- No trees in the approach (radius `trees_radius_m` around the pad).
- With a Gateway replacement: only one heliport of that name in the map.

Afterwards read `$XPLANE_ROOT/Log.txt` (written in full only after X-Plane quits) for
`E/OBJ`, `E/SCN` or load errors of the pack.

## 8. Finish

- README: add the hospital to the list at the top (pad type, building count, Gateway id replaced).
  The pack's own `README.md` is generated by the build; check the new row there.
- Commit only when the user asks: `hospitals/<id>_<name>.json`, `hospitals/<id>.campus.json`,
  README. `data/`, `build/`, `tools/` stay out of git.
- The Windows machine needs a rebuild to get the new hospital.
- A new lesson about X-Plane or the data goes into the gotchas in `CLAUDE.md`.
