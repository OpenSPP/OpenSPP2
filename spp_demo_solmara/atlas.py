# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Read the bundled synthetic snapshot. See data/README.md for its provenance."""

import csv
from datetime import date
from hashlib import sha256
from io import StringIO

from odoo.exceptions import ValidationError
from odoo.tools import file_open
from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__, default_lang="en_US")

# These are fixed inputs, never user uploads. Pin the entire projection, including
# every household link, event identity, site, phase, date and row order.
_DIGESTS = {
    "households.csv": "6280b88c03bda825e3d087a64158da47b3b3e7083d5cf0e95b5655cb8be1c21f",
    "people.csv": "7769812f5f10f181f577a3303328918c64b634d25961c18174443bd60f33336a",
    "solmara-gazetteer.csv": "f450ee49cc3ea807705ff2b9bc5a950ffb854ec1b066056f14c2090ec5521701",
    "timeline.csv": "1af11235452475bf0c6c25034c3d7cc05a472b5fc1d46c39e387f2428bcfb008",
}


def _rows(filename):
    try:
        with file_open(f"spp_demo_solmara/data/{filename}") as stream:
            text = stream.read()
    except (OSError, UnicodeError) as exc:
        raise ValidationError(_lt("Cannot read the Solmara Atlas file %s.", filename)) from exc
    if sha256(text.encode()).hexdigest() != _DIGESTS[filename]:
        raise ValidationError(_lt("The Solmara Atlas file %s does not match the 2026.4 demo.", filename))
    return list(csv.DictReader(StringIO(text)))


def load():
    """Validate all four files before either stage can create records."""
    households = _rows("households.csv")
    people = _rows("people.csv")
    places = {row["place_id"]: row for row in _rows("solmara-gazetteer.csv")}
    dates = {row["id"]: date.fromisoformat(row["date"]) for row in _rows("timeline.csv")}
    return households, people, places, dates
