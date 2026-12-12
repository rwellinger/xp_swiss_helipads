# xp_swiss_helipads

X-Plane 12 scenery pack **CH_Hospital_Helipads**: Swiss hospital helipads (incl. rooftop pads)
with the surrounding hospital buildings, generated from open data, so HEMS missions
(e.g. with SimRESC) can actually land at the hospital.

**Compatibility:** tested only with the X-Plane default scenery and simHeaven, not with
the many payware or freeware sceneries available worldwide. The pack is free; using it
is your own choice.

### What's New in v0.5
- *NEW:* Night lighting after the BAZL guideline for hospital landing sites (3.11), so the
  hospitals can be found and flown to in the dark:
  - green steady perimeter lights around every pad (max. 3 m apart on rooftop decks,
    5 m on ground pads)
  - floodlights at the pad corners; the whole deck is evenly lit
  - lit windsock (turns with the wind) with a red obstacle light on the mast, 10 m from the
    pad edge outside the safety area, on a neighbouring roof or open ground; left out where
    there is no such spot
  - low-intensity red obstacle lights on the corners of campus buildings that rise above
    the deck near the pad, and on buildings of 60 m or more
  - lit windows: part of the storeys and the ground floors glow at night; from far away
    the campus shows as a softly lit block
- *FIX:* Rooftop safety net: the ground showed through the net instead of the roof below
  it (also by day).
- *CHANGE:* All buildings share one facade texture (less texture memory); each pad has its
  own smaller deck texture.

### What's New in v0.4
- *NEW:* 5 hospitals in and around Yverdon-les-Bains:
  - EHYV – Hôpital d'Yverdon-les-Bains (raised deck beside the main building)
  - RSBJ – Hôpital de Sainte-Croix (ground pad)
  - EHSL – Hôpital de Saint-Loup, Pompaples (ground pad)
  - HIBP – HIB Payerne (ground pad)
  - RHVT – RHNe Val-de-Travers, Couvet (rooftop pad)
- *FIX:* Restored autogen and forest polygons around the hospitals no longer contain
  duplicate (overlapping) nodes.
- *FIX:* Heliport country in apt.dat now uses the Gateway form `CHE Switzerland`.

### What's New in v0.3.1
- *FIX:* BSSO (Bürgerspital Solothurn): the ground pad was partly buried and floated on its
  east side. Ground heights now follow the terrain X-Plane actually draws (mesh triangles
  instead of the coarse elevation raster), and ground pad slabs reach below the lowest point
  under the pad.
- *FIX:* Main buildings floating several metres above the ground: BSSO Haus 1, HIAA Haus A
  (Aarau), LSHG Haus 07A (St. Gallen). OSM `layer=1` is now only read as a bridge for narrow
  connecting elements.
- *FIX:* Rooftop heliport elevations corrected where the old ground height was off (up to
  ±15 m in hilly places, e.g. FMIF Frutigen, SELA Langnau, SZBI Biel, LUKS Luzern), so the
  helicopter spawns on the deck.

### What's New in v0.3
- *NEW:* 10 hospitals around Birrfeld (LSZF) and Dübendorf (LSMD):
  - HIAA – Hirslanden Klinik Aarau (rooftop pad)
  - SLIM – Spital Limmattal, Schlieren (rooftop pad, raised deck)
  - SLAU – Spital Laufenburg (ground pad)
  - SMUR – Spital Muri (ground pad)
  - LSHZ – Universitätsspital Zürich (rooftop pad; replaces Gateway XLS000W, 2D only)
  - LSHW – Kantonsspital Winterthur (two rooftop pads; replaces Gateway XLS000Y, 2D at ground level)
  - STRI – Stadtspital Triemli, Zürich (rooftop pad + ground pad; replaces Gateway XLS000O, no rooftop deck)
  - HIZH – Klinik Hirslanden Zürich (rooftop pad, raised platform)
  - SUST – Spital Uster (rooftop pad)
  - SEHO – See-Spital Horgen (rooftop pad)
- *NEW:* `user.wpt` in the pack folder: Garmin GTN user waypoints for every pad (TDS GTNXi,
  RealityXP GTN), since a GTN does not know the made-up ids. Import: see the pack's README.md.
- *NEW:* Hospital facades with window rows (two styles: classic concrete block, glass curtain
  wall) close up; the simple striped walls remain as the far level of detail.
- *FIX:* Ground pads: no autogen houses or trees within 20 m of the pad (autogen trees stood
  next to the Laufenburg pad).

### What's New in v0.2
- *FIX:* SZBI (Spitalzentrum Biel) was inside the building.

### What's New in v0.1
- *Initial Version:* Read the README.md for more information.
