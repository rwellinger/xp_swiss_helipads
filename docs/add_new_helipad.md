# Adding a hospital / helipad

The procedure for onboarding a new hospital into the **CH_Hospital_Helipads** pack. Hand this
file to a fresh session together with the hospital name, e.g.:

> Read `docs/add_new_helipad.md` and onboard Kantonsspital Luzern.

`CLAUDE.md` holds the environment and the domain gotchas; read it first. References in
`hospitals/`:

| Id | Case |
|---|---|
| `LSHI` Inselspital Bern | rooftop pad, pad building defined by hand, elevated deck (safety net) |
| `LSHA` Kantonsspital Aarau | rooftop + ground pad, pad building from the campus; Gateway entry at the right site but ground level only |
| `LSHJ` Kinderspital Zürich | hospital moved; Gateway entry at the old site; campus = multipolygon relation (outer ways) |
| `LSHG` / `LSHN` St. Gallen | two heliports on one campus: LSHN's campus is its single building, LSHG skips it; both Gateway entries at old sites |
| `LUKS` Luzerner Kantonsspital | two rooftop pads (`roof_pads`), one deck height estimated; new buildings missing in the DSM skipped |
| `LSHK` Spital Interlaken | rooftop H1 + two ground pads; Gateway entry 2D only |
| `SEBU` Spital Burgdorf | ground pad only: no `pad`, top-level `terrain_msl` |
| `LSH8` Spital Thun | no helipad in OSM: outline from the DSM (flat area at deck height) |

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
   A rooftop pad must be an area (way with 4+ nodes). If OSM only has a node or nothing, stop and
   ask the user — the outline then has to come from somewhere else, and that is a decision. LSH8:
   the deck is visible in SWISSIMAGE, the outline comes from the DSM (flood-fill the flat area at
   deck height, erode attached roof parts, minimum-area rectangle). SWISSIMAGE is no true
   orthophoto: a roof is shifted by the building lean, so do not take corners from it.
   Query via the project helper (`python -c "import fetch_campus as f; f.overpass('...')"` from
   `scripts/`): it tries `OVERPASS_URL` first (overpass.ch, current to the minute, set in the
   conda env) and prints the server and `data as of` of every answer. Without it, plain `curl`
   gets HTTP 406 from overpass-api.de, and the public mirrors it falls back to can be weeks old. For a recently built or moved hospital confirm the pad, building and campus
   against the OSM API: `https://api.openstreetmap.org/api/0.6/way/<id>.json` (or `relation/`).
2. **Pad building.** The OSM building (way or multipolygon relation) under the pad.
3. **Campus area.** The `amenity=hospital` way(s) covering the hospital grounds →
   `campus.osm_areas`. Every OSM building whose centroid lies inside is drawn. `osm_areas` takes
   **way** ids only: for a multipolygon relation use all its `outer` member ways (open ones are
   stitched into a ring, EHSL). An `inner`
   member, or any building that belongs to another heliport of this pack (e.g. the OKS building
   inside the KSSG campus), goes into `skip_buildings` so it is drawn once. A hospital tagged on the
   building itself can use that building way as its area (LSHN).
4. **Gateway check.** Search `$XPLANE_ROOT/Global Scenery/Global Airports/Earth nav data/apt.dat`
   for a heliport at this hospital (name `[H] ...`, `1302 icao_code <code>` with the code from
   OSM `icao=`, or helipad `102` lines within ~1 km). If one exists, set
   `"apt": {"id": "<gateway id>", "icao_code": "<code>", "gateway_status": "<why>"}` so this pack
   replaces it instead of adding a duplicate (see LSHA, which replaces `XLS000D`).
   `gateway_status` (`old site`, `same site, pad at ground level, no rooftop deck`, ...) ends up
   in the pack README. A Gateway entry can be out of date: LSHJ's `XLS000P` still sat at the old
   Kinderspital site 2.3 km away — search by name and code, not only by distance. Gateway 3D
   objects at an old site stay (they live in the Global Airports DSF, outside our exclusions);
   tell the user.
5. **Id.** File and airport id: the ICAO-style code of the heliport if there is one (`LSHx`);
   otherwise ask the user. Made-up ids have 4 characters: the GTN waypoint names in `user.wpt`
   are `<id>` and `<id><pad>` (e.g. `LSHKH2`), at most 6 characters. If `<id>` is an airport elsewhere in the Navigraph
   navdata (LSHG = Gampel), the build stops: set a free `"gtn_id"` in the hospital json (St. Gallen: `KSSG`). The id names the files (`hospitals/<id>_<name>.json`,
   `hospitals/<id>.campus.json`, `objects/<id>_*.obj`).

## 3. swisstopo heights

1. **DSM tiles (swissSURFACE3D raster, 0.5 m, 1 km LV95 tiles).** Look up the tiles via STAC:
   ```
   https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swisssurface3d-raster/items?bbox=<w>,<s>,<e>,<n>
   ```
   Each item has a `..._0.5_2056_5728.tif` asset. Save it as `data/swisssurface3d/<E>-<N>.tif`
   (e.g. `2598-1199.tif`); `data/` is not in git, so a fresh machine has none. STAC returns one
   item per flight year (e.g. 2018 and 2024): take the newest and compare it with the building's
   construction / opening date (OSM `opening_date`, `start_date`). A building finished after the
   flight shows as construction site or terrain — stop and tell the user. Once the hospital file
   exists, `fetch_campus.py --extent-only` lists every tile the campus needs — campuses often
   span 2–4 tiles. Campus buildings newer than the flight: check the DSM spread inside each
   footprint (a flat roof = existed then, a pit = new) and skip the new ones (LUKS Haus 36).
2. **Deck height.** `python scripts/roof_height.py data/swisssurface3d/<tile>.tif "lat,lon;lat,lon;..."`
   with the pad polygon. Use the median as `deck_msl` when p25..p75 are tight (< ~0.5 m); a wide
   spread means railings, lights or a sloped deck — look at the distribution before choosing.
   Sample the roof around the pad too: it tells whether the deck is flush or raised (LSHJ:
   deck 2.7 m above the roof), which the build uses for the safety net.
3. **Terrain.** swisstopo height service (swissALTI3D) at the pad centre (LV95 coordinates):
   `https://api3.geo.admin.ch/rest/services/height?easting=<E>&northing=<N>&sr=2056` → `terrain_msl`.
   `deck_msl - terrain_msl` is the deck height above ground; the build places it on the X-Plane
   ground, not on swisstopo terrain.

## 4. Write `hospitals/<id>_<name>.json`

Copy the closest reference (table at the top). Fields:

| Field | Content |
|---|---|
| `id`, `name`, `city` | `name` in Gateway style: `[H] <Hospital>` |
| `apt` | only when replacing a Gateway heliport (step 2.4): `id`, `icao_code`, `gateway_status` |
| `sources` | OSM ways/relations, swisstopo tile ids + year, terrain value |
| `pad.polygon` | `[lat, lon]` corners of the OSM pad way (no closing duplicate). Ground pads only: leave `pad` out and set a top-level `terrain_msl`; the first ground pad is the origin (SEBU) |
| `pad.deck_msl`, `pad.terrain_msl` | step 3 |
| `roof_pads` | further rooftop pads `{"name": "H2", "polygon": [...], "deck_msl": ...}`; each gets its own OBJ + texture, placed at H1's origin (LUKS) |
| `ground_pads` | ground-level pads `{"name": "H2", "marking": "cross", "polygon": [...]}`: a hard textured slab on the X-Plane ground (top 0.1 m above its highest point under the pad), transparent in apt.dat. `marking` from SWISSIMAGE: `cross` = red cross + white H (most hospitals), `h` = white H only (SROL) |
| `beacon` | optional, default `false`: heliport beacon (white flashes, Morse "H") on the windsock mast. Only where the hospital really has one (BAZL 3.11.4: rare) |
| `windsock` | optional, default `true`: lit windsock 10 m from the pad edge, on a roof near deck height (rooftop pads) or open ground (ground pads); left out automatically if there is no such spot |
| `base_below_ground_m` | `10.0` (walls reach below ground to hide terrain mismatch) |
| `buildings` | see below |
| `campus.osm_areas`, `campus.skip_buildings` | step 2.3; OSM ids to leave out |
| `exclude` | `{"buildings_margin_m": 8, "trees_radius_m": 120}` unless there is a reason; optional `ground_clear_m` (default 20): no autogen within this radius of a ground pad |

**The pad building — two ways, both in use:**

- **From the campus (LSHA, simpler).** `"buildings": []`. The OSM pad building is drawn as an
  ordinary campus building; the build caps the roof of any campus building or roof tier whose
  footprint intersects the pad to 0.3 m below the deck — in X-Plane terms, i.e. including the
  difference of the X-Plane ground between the building centroid and the pad centre. The pad
  block + hard deck come from the pad polygon.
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
make install     # = python scripts/build_scenery.py --install "$XPLANE_ROOT/xplaunchData/Scenery"
```

Check in the console:

- `<id>: X-Plane ground ... deck ... m AGL -> ... m (... ft)` — deck AGL matches step 3;
  X-Plane ground may differ from swisstopo terrain by a few metres, on slopes up to ~10 m
  (St. Gallen); buildings follow the X-Plane ground, so that alone is no error.
- `<id> <pad>: deck ... m above the roof below -> safety net yes/no` — per rooftop pad; net only for a raised deck
  (>= 1 m); a negative value means flush, the roof under the pad gets capped.
- `skip ...: footprint not triangulable` — each one is a missing building; look at it.
- `autogen/forest restore: ... dropped` — dropped polygons leave gaps around the hospital;
  each one is listed as `dropped <type> at <lat>,<lon>`. A block lying mostly under the campus is
  fine; one mostly outside leaves a visible hole — mention it for the test flight.
- DSFTool converted every tile without error.

Optionally verify the DSF: `"$DSFTOOL" --dsf2text "build/CH_Hospital_Helipads/Earth nav data/<folder>/<tile>.dsf" -`
must contain `PROPERTY sim/require_object 0/0` and the `OBJECT_DEF objects/<id>_building.obj`.

## 7. Test in X-Plane (the user flies, Claude reads the log)

The user activates `CH_Hospital_Helipads` in xplaunch (macOS) and starts at `<id>` / `H1`,
**with "world objects" density at medium or lower** — that is where missing objects show up.

- The helicopter spawns **on the deck**, not on the ground below it, and not sunk into a grey
  roof (= a building roof above the deck; check the roof cap and the X-Plane ground offset).
- Pad building and campus buildings are all there; nothing floats or sinks.
- Autogen around the hospital is intact (no meadow beyond the campus).
- No trees in the approach: no forest within `trees_radius_m` of the pad, and at a ground pad
  no autogen (houses with their trees) within `ground_clear_m` (SLAU: pad outside the hospital area).
- With a Gateway replacement: only one heliport of that name in the map.

Afterwards read `$XPLANE_ROOT/Log.txt` (written in full only after X-Plane quits) for
`E/OBJ`, `E/SCN` or load errors of the pack.

## 8. Finish

- README: add the hospital to the list at the top (pad type, building count; for a replacement
  "replaces <gateway id> – exists in Global Airports, but <old site / ground level only>").
  If step 1 found it already correct in X-Plane, it goes to *Already in X-Plane* instead.
  The pack's own `README.md` is generated by the build; check the new row there.
- `RELEASE.md`: add the hospital under a new `### What's New in v<next>` section at the top
  (or to the open one, if several onboardings go into one release).
- Commit only when the user asks: `hospitals/<id>_<name>.json`, `hospitals/<id>.campus.json`,
  README, `RELEASE.md`, and any changed scripts / `CLAUDE.md`. `data/`, `build/`, `tools/` stay out of git.
- The Windows machine can take the built pack folder as is, as long as it runs the same X-Plane
  12 version: the build reads ground heights, autogen and Gateway ids from the local Global
  Scenery. After an X-Plane update that changes them, rebuild on the machine that flies.
- A new lesson about X-Plane or the data goes into the gotchas in `CLAUDE.md`.

## 9. Release (when the user asks)

Several onboardings can share one release: repeat steps 1-8 per hospital, release once.

```bash
make release VERSION=0.3.0
```

Runs on the Mac only (needs the global scenery, `data/`, DSFTool; no GitHub Action can build
the pack). It refuses to start on a dirty tree, an existing tag, or when the newest
`RELEASE.md` section is not `v0.3` / `v0.3.0`; then it rebuilds from the committed state,
zips `CH_Hospital_Helipads/` (+ `RELEASE.md`, `LICENSE`), commits `VERSION.txt`, pushes,
tags `v0.3.0` and creates the GitHub release with the ZIP as its only asset (`gh`).
