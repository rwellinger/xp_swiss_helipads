#!/usr/bin/env python3
"""Render ABOUT.pdf for the release ZIP: the "About the developer" page of thWelly's
X-Plane add-ons (same content as the ImGui page in xp_wellys_about), plus the pack's
licence notice.

    python scripts/make_about.py --photo vendor/xp_wellys_about/images/profile.jpg \
        --version 0.2.0 --out build/CH_Hospital_Helipads/ABOUT.pdf

The photo is embedded unmodified (reportlab passes JPEG data through as DCTDecode).
"""

import argparse
from pathlib import Path

from reportlab import rl_config
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (HRFlowable, Image, ListFlowable, ListItem, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

PACK_NAME = "CH_Hospital_Helipads"
DEVELOPER_NAME = "Robert Wellinger"
DEVELOPER_LINE = "thWelly&nbsp;&nbsp;|&nbsp;&nbsp;Switzerland"
PLUGINS_URL = "https://thwelly.ch/xplane-plugins/"
COFFEE_URL = "https://buymeacoffee.com/thwelly"
REPO_URL = "https://github.com/rwellinger/xp_swiss_helipads"
COPYRIGHT = "Copyright (C) 2026 thWelly"
LICENSE_LINE = ("Generator code released under the MIT License, without any warranty. "
                "The scenery data keeps the licences of its sources:")
THIRD_PARTY = [
    ("Building and pad outlines: &copy; OpenStreetMap contributors",
     "ODbL, https://www.openstreetmap.org/copyright"),
    ("Roof, deck and terrain heights: Federal Office of Topography swisstopo "
     "(swissSURFACE3D, swissALTI3D)", "OGD"),
    ("Re-emitted autogen / forest polygons: X-Plane 12 global scenery (Laminar Research)",
     "Laminar terms"),
]

ACCENT = colors.HexColor("#1f6feb")
MUTED = colors.HexColor("#6e7781")
PHOTO_SIZE = 4.0 * cm

# Binary streams instead of ASCII85, so the JPEG lands in the PDF byte for byte.
rl_config.useA85 = 0


def styles():
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=10.5, leading=14.5,
                          alignment=TA_LEFT)
    return {
        "body": body,
        "name": ParagraphStyle("name", parent=body, fontName="Helvetica-Bold", fontSize=20,
                               leading=24),
        "muted": ParagraphStyle("muted", parent=body, textColor=MUTED),
        "small": ParagraphStyle("small", parent=body, fontSize=9, leading=12, textColor=MUTED),
        "heading": ParagraphStyle("heading", parent=body, fontName="Helvetica-Bold",
                                  fontSize=12, leading=16, spaceBefore=4),
    }


def link(url, label):
    return f'<link href="{url}" color="{ACCENT.hexval()}"><u>{label}</u></link>'


def build(photo: Path, version: str, out: Path):
    s = styles()
    profile = [
        Paragraph(DEVELOPER_NAME, s["name"]),
        Paragraph(DEVELOPER_LINE, s["muted"]),
        Spacer(1, 6),
        Paragraph("Software developer for more than 30 years, passionate about aviation and "
                  f"AI. {PACK_NAME} is one of several X-Plane add-ons I build in my spare "
                  "time.", s["body"]),
        Spacer(1, 8),
        Paragraph(f"{link(PLUGINS_URL, 'More X-Plane plugins')}&nbsp;&nbsp;&nbsp;&nbsp;"
                  f"{link(COFFEE_URL, 'Buy me a coffee')}", s["body"]),
    ]
    header = Table([[Image(str(photo), PHOTO_SIZE, PHOTO_SIZE), profile]],
                   colWidths=[PHOTO_SIZE + 0.8 * cm, None])
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
    ]))

    includes = ListFlowable(
        [ListItem(Paragraph(f"{name}&nbsp;&nbsp;<font color='{MUTED.hexval()}'>({lic})</font>",
                            s["body"]), leftIndent=12)
         for name, lic in THIRD_PARTY],
        bulletType="bullet", start="•", leftIndent=12)

    story = [
        header,
        Spacer(1, 18),
        Paragraph("License", s["heading"]),
        HRFlowable(width="100%", thickness=0.6, color=MUTED, spaceBefore=2, spaceAfter=8),
        Paragraph(f"<b>{PACK_NAME}</b> v{version}", s["body"]),
        Paragraph(COPYRIGHT, s["body"]),
        Spacer(1, 4),
        Paragraph(LICENSE_LINE, s["body"]),
        Spacer(1, 4),
        includes,
        Spacer(1, 8),
        Paragraph("The full license texts ship with the scenery pack (LICENSE). "
                  f"Source and releases: {link(REPO_URL, REPO_URL)}", s["small"]),
    ]

    out.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(out), pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm,
                            topMargin=2.2 * cm, bottomMargin=2.2 * cm,
                            title=f"About {PACK_NAME}", author=DEVELOPER_NAME,
                            subject=f"{PACK_NAME} v{version}")
    doc.build(story)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--photo", type=Path, required=True, help="profile.jpg from xp_wellys_about")
    ap.add_argument("--version", required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if not a.photo.is_file():
        ap.error(f"photo not found: {a.photo}")
    build(a.photo, a.version, a.out)
    print(f"Wrote {a.out}")


if __name__ == "__main__":
    main()
