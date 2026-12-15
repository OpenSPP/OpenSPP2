# pylint: disable=pointless-statement
# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
{
    "name": "OpenSPP Demo: Solmara",
    "category": "OpenSPP/Demo",
    "version": "19.0.1.0.0",
    "author": "OpenSPP.org",
    "website": "https://github.com/OpenSPP/OpenSPP2",
    "license": "LGPL-3",
    "development_status": "Beta",
    "summary": "Rehearse a synthetic household update and draft Child Support Grant intake",
    "depends": ["spp_programs"],
    "data": ["security/ir.model.access.csv", "wizard/solmara_demo_view.xml"],
    "oca_data_manual": [
        "data/households.csv",
        "data/people.csv",
        "data/solmara-gazetteer.csv",
        "data/timeline.csv",
    ],
    "assets": {},
    "demo": [],
    "images": [],
    "application": False,
    "installable": True,
    "auto_install": False,
}
