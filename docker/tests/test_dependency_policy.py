import re
import unittest
from pathlib import Path

DOCKER_DIR = Path(__file__).resolve().parents[1]
REQUIREMENTS = DOCKER_DIR / "requirements.txt"
DOCKERFILE = DOCKER_DIR / "Dockerfile"


class TestProductionDependencyPolicy(unittest.TestCase):
    def test_security_overrides_meet_advisory_floors(self):
        exact_pins = {}
        for line in REQUIREMENTS.read_text().splitlines():
            match = re.fullmatch(r"([A-Za-z0-9_.-]+)==([0-9]+(?:\.[0-9]+)*)", line.strip())
            if match:
                exact_pins[match.group(1).lower()] = tuple(map(int, match.group(2).split(".")))

        minimum_versions = {
            "pillow": (13, 0, 0),
            "fastapi": (0, 138, 0),
            "fastapi-openapi-overrides": (0, 1, 0),
            "starlette": (1, 3, 1),
            "pypdf": (6, 21, 4),
            "cryptography": (50, 0, 0),
            "pyopenssl": (26, 3, 0),
            "urllib3": (2, 8, 0),
            "lxml": (6, 1, 0),
            "cbor2": (5, 9, 0),
            "idna": (3, 15),
            "jinja2": (3, 1, 6),
            "lxml-html-clean": (0, 4, 7),
            "python-ldap": (3, 4, 5),
            "requests": (2, 33, 0),
            "werkzeug": (3, 1, 9),
            "zeep": (4, 3, 3),
        }
        for package, minimum in minimum_versions.items():
            with self.subTest(package=package):
                self.assertIn(package, exact_pins)
                self.assertGreaterEqual(exact_pins[package], minimum)

    def test_upstream_python_inputs_use_immutable_commits(self):
        requirements = REQUIREMENTS.read_text()
        dockerfile = DOCKERFILE.read_text()

        self.assertRegex(
            requirements,
            r"(?m)^git\+https://github\.com/OCA/openupgradelib\.git@[0-9a-f]{40}$",
        )
        odoo_ref = re.search(r"^ARG ODOO_REF=([0-9a-f]{40})$", dockerfile, re.MULTILINE)
        self.assertIsNotNone(odoo_ref)
        self.assertIn(
            '"https://raw.githubusercontent.com/${ODOO_SOURCE}/${ODOO_REF}/requirements.txt"',
            dockerfile,
        )
        self.assertIn(
            '"https://github.com/${ODOO_SOURCE}/archive/${ODOO_REF}.tar.gz"',
            dockerfile,
        )
        addon_refs = re.findall(
            r"^ARG (?:OCA_[A-Z_]+|ODOO_JOB_WORKER_REF|MUK_IT_REF)=([0-9a-f]{40})$",
            dockerfile,
            re.MULTILINE,
        )
        self.assertEqual(len(addon_refs), 6)
        self.assertRegex(
            dockerfile,
            r"COPY --from=ghcr\.io/astral-sh/uv:[0-9.]+@sha256:[0-9a-f]{64}",
        )
        self.assertRegex(
            dockerfile,
            r"(?m)^ARG PYTHON_BASE=python:[^\s]+@sha256:[0-9a-f]{64}$",
        )
        self.assertNotIn("geoipupdate", dockerfile)

    def test_runtime_does_not_ship_python_package_managers(self):
        dockerfile = DOCKERFILE.read_text()

        for runtime_tool in (
            "/usr/local/lib/python3.13/ensurepip",
            "/usr/local/lib/python3.13/site-packages/pip",
            "/opt/venv/lib/python3.13/site-packages/pip",
            "/opt/venv/bin/uv",
            "/opt/venv/bin/uvx",
        ):
            with self.subTest(runtime_tool=runtime_tool):
                self.assertIn(runtime_tool, dockerfile)


if __name__ == "__main__":
    unittest.main()
