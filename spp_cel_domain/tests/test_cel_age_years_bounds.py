# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""age_years() comparisons must select the same people as age_years() itself."""

import operator
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo.tests import TransactionCase, tagged
from odoo.tools.sql import SQL

from ..services.cel_functions import age_years

OPERATORS = {
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}


@tagged("post_install", "-at_install")
class TestCelAgeYearsBounds(TransactionCase):
    """Compare both compiled forms with age_years() around each birthday."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        today = date.today()
        # Day before, on and after each birthday, plus mid-year.
        cls.people = cls.env["res.partner"].create(
            [
                {
                    "name": f"Aged about {age}, offset {offset}",
                    "is_registrant": True,
                    "is_group": False,
                    "birthdate": today - relativedelta(years=age) - timedelta(days=offset),
                }
                for age in (17, 18, 19, 48, 49, 50)
                for offset in (-1, 0, 1, 180)
            ]
        )

    def _expected(self, symbol, bound):
        return self.people.filtered(lambda p: OPERATORS[symbol](age_years(p.birthdate), bound))

    def test_domain_matches_age_years(self):
        """The search domain selects exactly the people age_years() selects."""
        for symbol in OPERATORS:
            for bound in (18, 49):
                expression = f"age_years(r.birthdate) {symbol} {bound}"
                with self.subTest(expression=expression):
                    result = self.env["spp.cel.service"].compile_expression(
                        expression,
                        "registry_individuals",
                        base_domain=[("id", "in", self.people.ids)],
                        limit=len(self.people),
                    )
                    self.assertTrue(result["valid"], result.get("error"))
                    self.assertEqual(set(result["ids"]), set(self._expected(symbol, bound).ids))

    def test_quoted_bound(self):
        """A quoted bound keeps working and selects the same people as a number."""
        for symbol in ("<", "<=", ">", ">="):
            with self.subTest(symbol=symbol):
                result = self.env["spp.cel.service"].compile_expression(
                    f'age_years(r.birthdate) {symbol} "49"',
                    "registry_individuals",
                    base_domain=[("id", "in", self.people.ids)],
                    limit=len(self.people),
                )
                self.assertTrue(result["valid"], result.get("error"))
                self.assertEqual(set(result["ids"]), set(self._expected(symbol, 49).ids))

    def test_sql_case_matches_age_years(self):
        """The SQL CASE form selects exactly the people age_years() selects."""
        self.people.flush_recordset()
        for symbol in OPERATORS:
            for bound in (18, 49):
                expression = f'age_years(r.birthdate) {symbol} {bound} ? "yes" : "no"'
                with self.subTest(expression=expression):
                    case = self.env["spp.cel.translator"].to_sql_case(expression, "res.partner", "p")
                    self.env.cr.execute(
                        SQL("SELECT p.id FROM res_partner p WHERE p.id IN %s AND %s = 'yes'", self.people._ids, case)
                    )
                    selected = {row[0] for row in self.env.cr.fetchall()}
                    self.assertEqual(selected, set(self._expected(symbol, bound).ids))
