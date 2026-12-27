# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Unit tests for the CEL translator's module-level translation cache."""

from datetime import date

from freezegun import freeze_time

from odoo.tests import TransactionCase, tagged

from ..models import cel_translator as ct


@tagged("post_install", "-at_install")
class TestCelTranslatorCache(TransactionCase):
    """Cover the module-level translation cache helpers."""

    def setUp(self):
        super().setUp()
        ct.invalidate_translation_cache()
        self.addCleanup(ct.invalidate_translation_cache)

    def test_make_cache_key_deterministic_and_config_sensitive(self):
        """Same inputs yield the same key; a different config yields a different key."""
        k1 = ct._make_cache_key("a > 1", "res.partner", {"x": 1})
        k2 = ct._make_cache_key("a > 1", "res.partner", {"x": 1})
        k3 = ct._make_cache_key("a > 1", "res.partner", {"x": 2})
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)

    def test_make_cache_key_unsortable_config_falls_back(self):
        """An unsortable config (mixed-type keys) uses the fallback hash path."""
        key = ct._make_cache_key("a", "m", {1: "x", "y": 2})
        self.assertEqual(key[0], "a")
        self.assertEqual(key[1], "m")

    def test_cache_roundtrip_and_invalidate(self):
        """A cached translation can be retrieved and then invalidated."""
        self.assertIsNone(ct.get_cached_translation("e", "m", {}))
        ct.cache_translation("e", "m", {}, ("plan", "explain"))
        self.assertEqual(ct.get_cached_translation("e", "m", {}), ("plan", "explain"))
        ct.invalidate_translation_cache()
        self.assertIsNone(ct.get_cached_translation("e", "m", {}))

    def test_cache_fifo_eviction(self):
        """Exceeding the cache limit evicts the oldest entries (FIFO)."""
        total = ct._TRANSLATION_CACHE_MAX_SIZE + ct._TRANSLATION_CACHE_EVICT_SIZE + 1
        for i in range(total):
            ct.cache_translation(f"expr_{i}", "m", {}, (i, ""))
        # The oldest entry has been evicted, and the cache stays bounded.
        self.assertIsNone(ct.get_cached_translation("expr_0", "m", {}))
        self.assertLessEqual(len(ct._translation_cache), ct._TRANSLATION_CACHE_MAX_SIZE)

    def _matches(self, expression, person):
        result = self.env["spp.cel.service"].compile_expression(
            expression, "registry_individuals", base_domain=[("id", "=", person.id)], limit=1
        )
        self.assertTrue(result["valid"], result.get("error"))
        return result["count"] == 1

    def test_age_years_follows_the_date(self):
        """A person who turns 60 matches from their birthday without a restart."""
        person = self.env["res.partner"].create(
            {"name": "Turns 60", "is_registrant": True, "is_group": False, "birthdate": date(1966, 3, 15)}
        )
        expression = "age_years(r.birthdate) >= 60"
        with freeze_time("2026-03-14 12:00:00"):
            self.assertFalse(self._matches(expression, person))
        with freeze_time("2026-03-15 12:00:00"):
            self.assertTrue(self._matches(expression, person))

    def test_today_follows_the_date(self):
        """today() is not kept from the day the expression was first translated."""
        person = self.env["res.partner"].create(
            {"name": "Newborn", "is_registrant": True, "is_group": False, "birthdate": date(2026, 3, 14)}
        )
        expression = "r.birthdate < today()"
        with freeze_time("2026-03-14 12:00:00"):
            self.assertFalse(self._matches(expression, person))
        with freeze_time("2026-03-15 12:00:00"):
            self.assertTrue(self._matches(expression, person))

    def test_today_follows_the_user_timezone(self):
        """Users whose local dates differ do not share a cached today()."""
        translator = self.env["spp.cel.translator"]
        with freeze_time("2026-03-14 20:00:00"):
            plans = [
                translator.with_context(tz=tz).translate("res.partner", "r.birthdate < today()", {})[0]
                for tz in ("UTC", "Asia/Manila")
            ]
        self.assertEqual([plan.domain[0][2] for plan in plans], [date(2026, 3, 14), date(2026, 3, 15)])

    def test_now_is_not_cached(self):
        """now() is evaluated on every translation."""
        translator = self.env["spp.cel.translator"]
        with freeze_time("2026-03-14 12:00:00"):
            first, _explain = translator.translate("res.partner", "r.create_date < now()", {})
        with freeze_time("2026-03-14 13:00:00"):
            second, _explain = translator.translate("res.partner", "r.create_date < now()", {})
        self.assertNotEqual(first.domain, second.domain)

    def test_same_day_translation_is_cached(self):
        """The same expression is translated once per day."""
        translator = self.env["spp.cel.translator"]
        with freeze_time("2026-03-14 12:00:00"):
            first = translator.translate("res.partner", "age_years(r.birthdate) >= 60", {})
            second = translator.translate("res.partner", "age_years(r.birthdate) >= 60", {})
        self.assertIs(first, second)
