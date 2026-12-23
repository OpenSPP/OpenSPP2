# pylint: disable=pointless-statement
{
    "name": "Registry Discovery for CEL Data Providers",
    "summary": "Review published API operations before preparing a new external data provider",
    "version": "19.0.1.0.0",
    "author": "OpenSPP.org, OpenSPP Community",
    "website": "https://github.com/OpenSPP/OpenSPP2",
    "license": "LGPL-3",
    "category": "OpenSPP/Integration",
    "development_status": "Alpha",
    "depends": ["spp_cel_domain"],
    "data": ["security/ir.model.access.csv", "wizard/discover_views.xml"],
    "application": False,
    "auto_install": False,
    "installable": True,
    "maintainers": ["jeremi"],
}
