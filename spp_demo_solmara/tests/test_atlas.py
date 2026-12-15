# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
from datetime import date
from io import StringIO
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open

from .. import atlas


@tagged("post_install", "-at_install")
class TestSolmaraAtlas(TransactionCase):
    def test_pinned_scenario(self):
        households, people, places, dates = atlas.load()
        self.assertEqual(len(households), 8)
        self.assertEqual(len(people), 22)
        self.assertEqual(set(places), {home["settlementId"] for home in households})
        self.assertEqual({row["householdId"] for row in people}, {home["id"] for home in households})
        self.assertEqual(
            [row["id"] for row in people if row["householdId"] == "HH-0000001"],
            ["P-001", "P-002", "P-003", "P-004"],
        )
        self.assertEqual(
            dates,
            {
                "E-008": date(2026, 2, 3),
                "E-012": date(2026, 3, 12),
                "E-013": date(2026, 3, 17),
                "E-014": date(2026, 3, 24),
            },
        )

    def test_missing_data(self):
        with patch.object(atlas, "file_open", side_effect=FileNotFoundError), self.assertRaises(ValidationError):
            atlas.load()

    def test_altered_data(self):
        for field in ("ST-0516", "XS-0303", "P-001", "E-013", "SW-001", "2026-03-24", "scenario"):

            def altered(path, field=field):
                with file_open(path) as stream:
                    return StringIO(stream.read().replace(field, "invalid", 1))

            with (
                self.subTest(field=field),
                patch.object(atlas, "file_open", altered),
                self.assertRaises(ValidationError),
            ):
                atlas.load()
