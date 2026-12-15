# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
from datetime import date

from odoo import _, models
from odoo.exceptions import AccessError, UserError

from .. import atlas

JANUARY = date(2026, 1, 1)
LANGUAGES = {"eo": "eo", "ar": "ar_001", "en": "en_US", "fr": "fr_FR"}
GRANT = "Child Support Grant"
MARKER = "spp_demo_solmara.intake"
ID_TYPES = "urn:openspp:vocab:id-type"


def _is_demo_database(name):
    return name == "solmara_demo" or (name.startswith("solmara_demo_") and bool(name.removeprefix("solmara_demo_")))


def _require(condition):
    if not condition:
        raise UserError(_("The registry does not match the Solmara demo. Start with a fresh demo database."))


class SolmaraDemoWizard(models.TransientModel):
    _name = "spp.demo.solmara.wizard"
    _description = "Solmara Demo"

    def action_baseline(self):
        return self._run(intake=False)

    def action_intake(self):
        return self._run(intake=True)

    def _run(self, intake):
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(_("Only Settings administrators can run the Solmara demo."))
        self.ensure_one()
        self.check_access("write")
        if not _is_demo_database(self.env.cr.dbname):
            raise UserError(_("Use a fresh database named solmara_demo for this demonstration."))
        # Discard caller-supplied defaults, including manager and enrolment settings.
        demo = self.with_context({}, active_test=False, tracking_disable=True, lang="en_US")
        with self.env.cr.savepoint():
            record = demo._replay(intake)
        return {
            "type": "ir.actions.act_window",
            "res_model": record._name,
            "res_id": record.id,
            "views": [(False, "form")],
            "target": "current",
        }

    def _replay(self, intake):
        households, people, places, dates = atlas.load()
        _require(not self.env.user.center_area_ids and self.env["res.company"].search_count([]) == 1)
        params = self.env["ir.config_parameter"]
        marker = params.get_param(MARKER)
        if not marker:
            if intake:
                raise UserError(_("Load the January household before starting March intake."))
            self._create_baseline(households, people, places)
        home, grant, draft = self._check_registry(households, people, dates)
        # Bind both stages to the actual records. Updating the same row also
        # makes concurrent intake attempts conflict in the current transaction.
        identity = f"{grant.id}:{draft.id or 0}"
        if marker:
            _require(marker == identity)
        else:
            params.set_param(MARKER, identity)
        if intake and not draft:
            draft = self._create_intake(home, grant, dates)
            self._check_registry(households, people, dates)
            params.set_param(MARKER, f"{grant.id}:{draft.id}")
        return draft if intake else home

    def _create_baseline(self, households, people, places):
        _require(not self.env["res.partner"].search_count([("is_registrant", "=", True)]))
        for model in ("spp.program", "spp.area", "spp.registry.id", "spp.group.membership", "spp.program.membership"):
            _require(not self.env[model].search_count([]))
        _require(not self.env["res.currency"].search_count([("name", "=", "XSL")]))
        codes = self.env["spp.vocabulary.code"]
        _require(not codes.search_count([("code", "in", ["solmara_household", "solmara_person"])]))
        vocab = self.env["spp.vocabulary"].search([("namespace_uri", "=", ID_TYPES)])
        household_type = codes.search(
            [("namespace_uri", "=", "urn:openspp:vocab:group-type"), ("code", "=", "household")]
        )
        _require(len(vocab) == len(household_type) == 1 and vocab.active and household_type.active)

        # Atlas E-003 and L-005 predate the March visit. Terms are descriptive.
        currency = self.env["res.currency"].create({"name": "XSL", "symbol": "St"})
        self.env["spp.program"].with_context(skip_default_managers=True).create(
            {
                "name": GRANT,
                "target_type": "individual",
                "currency_id": currency.id,
                "description": (
                    "Ministry of Social Protection. 600 XSL per month per eligible child under five. "
                    "A registered birth and a household below the social registry threshold are required. "
                    "Intake only. No eligibility assessment or payment is configured."
                ),
            }
        )
        areas = self._create_areas(places)
        # Esperanto is a preference only. No translations are downloaded.
        for code in LANGUAGES.values():
            if not self.env["res.lang"]._activate_lang(code):
                _require(code == "eo")
                self.env["res.lang"].create({"code": code, "name": "Esperanto", "url_code": code, "active": True})

        kinds = {}
        for kind, target in [("household", "group"), ("person", "individual")]:
            kinds[kind] = codes.create(
                {
                    "vocabulary_id": vocab.id,
                    "code": "solmara_" + kind,
                    "display": "Atlas " + kind,
                    "is_local": True,
                    "target_type": target,
                }
            )

        def registrant(kind, row, area, **values):
            partner = self.env["res.partner"].create(
                {
                    "is_registrant": True,
                    "is_group": kind == "household",
                    "registration_date": JANUARY,
                    "area_id": area.id,
                    **values,
                }
            )
            self.env["spp.registry.id"].create(
                {"partner_id": partner.id, "id_type_id": kinds[kind].id, "value": row["id"]}
            )
            return partner

        groups = {
            row["id"]: registrant(
                "household", row, areas[row["settlementId"]], name=row["id"], group_type_id=household_type.id
            )
            for row in households
        }
        for row in people:
            home = groups[row["householdId"]]
            resident = registrant(
                "person",
                row,
                home.area_id,
                name=f"{row['givenName']} {row['familyName']}",
                given_name=row["givenName"],
                family_name=row["familyName"],
                birthdate=row["birthDate"],
                lang=LANGUAGES[row["preferredLanguage"]],
            )
            self.env["spp.group.membership"].create(
                {"group": home.id, "individual": resident.id, "start_date": JANUARY}
            )

    def _create_areas(self, places):
        areas = {}
        for code, place in places.items():
            parent = False
            for key, name in [
                ("XS", "Republic of Solmara"),
                (place["province_code"], place["province_name"]),
                (place["district_code"], place["district_name"]),
                (place["commune_code"], place["commune_name"]),
                (code, place["name"]),
            ]:
                if key not in areas:
                    areas[key] = self.env["spp.area"].create({"code": key, "draft_name": name, "parent_id": parent})
                parent = areas[key].id
        return areas

    def _check_registry(self, households, people, dates):
        grant = self.env["spp.program"].search([])
        _require(
            len(grant) == 1
            and grant.active
            and grant.name == GRANT
            and grant.state == "active"
            and grant.target_type == "individual"
            and grant.currency_id.name == "XSL"
            and grant.currency_id.active
            and not any(grant[field] for field in grant._configuration_fields())
        )
        for model in ("spp.cycle", "spp.entitlement", "spp.payment"):
            _require(not self.env[model].search_count([]))
        draft = self.env["spp.program.membership"].search([])
        _require(len(draft) <= 1)
        records = self.env["res.partner"].search([("is_registrant", "=", True)])
        _require(
            len(records) == 30 + len(draft) and all(records.mapped("active")) and not any(records.mapped("disabled"))
        )
        ids = self.env["spp.registry.id"].search([])
        _require(len(ids) == len(ids.partner_id) == 30 and ids.partner_id == records - draft.partner_id)
        partners = {(item.id_type_id.code, item.value): item.partner_id for item in ids}
        groups = {}
        for row in households:
            home = partners.get(("solmara_household", row["id"]))
            _require(
                home
                and home.is_group
                and home.area_id.code == row["settlementId"]
                and home.registration_date == JANUARY
            )
            groups[row["id"]] = home
        expected = {}
        for row in people:
            resident = partners.get(("solmara_person", row["id"]))
            home = groups[row["householdId"]]
            _require(
                resident
                and not resident.is_group
                and resident.registration_date == JANUARY
                and resident.area_id == home.area_id
                and resident.given_name == row["givenName"]
                and resident.family_name == row["familyName"]
                and str(resident.birthdate) == row["birthDate"]
                and resident.lang == LANGUAGES[row["preferredLanguage"]]
            )
            expected[resident] = home
        home = groups["HH-0000001"]
        if draft:
            child = draft.partner_id
            _require(
                draft.program_id == grant
                and draft.state == "draft"
                and not draft.enrollment_date
                and child in records
                and not child.is_group
                and child.given_name == "Nela"
                and child.family_name == "Corgan"
                and child.area_id == home.area_id
                and child.birthdate == dates["E-012"]
                and child.registration_date == dates["E-014"]
            )
            expected[child] = home
        links = self.env["spp.group.membership"].search([])
        _require(len(links) == len(links.individual) == len(expected))
        for link in links:
            _require(
                link.active
                and not link.ended_date
                and expected.get(link.individual) == link.group
                and link.start_date
                and link.start_date.date() == link.individual.registration_date
            )
        return home, grant, draft

    def _create_intake(self, home, grant, dates):
        child = self.env["res.partner"].create(
            {
                "name": "Nela Corgan",
                "given_name": "Nela",
                "family_name": "Corgan",
                "is_registrant": True,
                "is_group": False,
                "area_id": home.area_id.id,
                "birthdate": dates["E-012"],
                "registration_date": dates["E-014"],
            }
        )
        self.env["spp.group.membership"].create(
            {"group": home.id, "individual": child.id, "start_date": dates["E-014"]}
        )
        return self.env["spp.program.membership"].create(
            {"partner_id": child.id, "program_id": grant.id, "state": "draft"}
        )
