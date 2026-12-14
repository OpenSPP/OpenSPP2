"""Contract tests for the security scanning workflow and Trivy exceptions."""

from __future__ import annotations

import datetime as dt
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/security.yml").read_text()
TRIVY_IGNORE = (ROOT / ".trivyignore.yaml").read_text()
POSTGIS_TRIVY_IGNORE = (ROOT / ".trivyignore-postgis.yaml").read_text()


def job(name: str) -> str:
    """Return one top-level job from the workflow as text."""
    match = re.search(
        rf"(?ms)^  {re.escape(name)}:\n(?P<body>.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)",
        WORKFLOW,
    )
    if not match:
        raise AssertionError(f"workflow job not found: {name}")
    return match.group(0)


class SecurityWorkflowTest(unittest.TestCase):
    def test_official_postgis_image_is_smoked_and_scanned(self) -> None:
        postgis = job("postgis-scan")

        self.assertIn("docker pull --platform linux/amd64 postgis/postgis:18-3.7-alpine", postgis)
        self.assertIn("docker/tests/test_postgis_image.sh postgis/postgis:18-3.7-alpine", postgis)
        self.assertIn("docker/tests/test_postgis_upgrade.sh", postgis)
        self.assertIn("image-ref: postgis/postgis:18-3.7-alpine", postgis)
        self.assertIn("output: trivy-postgis-results.sarif", postgis)
        self.assertIn("vuln-type: os", postgis)
        self.assertIn("ignore-unfixed: true", postgis)
        self.assertIn('exit-code: "1"', postgis)
        self.assertNotIn("docker build", postgis)

    def test_temporary_postgis_acceptance_only_affects_the_gate(self) -> None:
        postgis = job("postgis-scan")
        report, gate = postgis.split("- name: Gate on fixable PostGIS OS findings", 1)

        self.assertNotIn("trivyignores:", report)
        self.assertIn("trivyignores: .trivyignore-postgis.yaml", gate)
        self.assertNotIn(".trivyignore-postgis.yaml", job("trivy"))

        accepted_ids = set(re.findall(r"(?m)^\s*- id:\s*(CVE-\d{4}-\d+)\s*$", POSTGIS_TRIVY_IGNORE))
        self.assertEqual(
            accepted_ids,
            {
                "CVE-2026-140044",
                "CVE-2026-119373",
                "CVE-2026-119374",
                "CVE-2026-119379",
            },
        )
        self.assertEqual(POSTGIS_TRIVY_IGNORE.count("- id:"), 4)
        self.assertIn("owner:", POSTGIS_TRIVY_IGNORE)
        self.assertIn("expires", POSTGIS_TRIVY_IGNORE.lower())
        for entry in re.split(r"(?m)^\s*- id:\s*", POSTGIS_TRIVY_IGNORE)[1:]:
            finding_id = entry.splitlines()[0].strip()
            expiry = re.search(r"(?m)^\s+expired_at:\s*(\d{4}-\d{2}-\d{2})\s*$", entry)
            self.assertIsNotNone(expiry, f"{finding_id} has no expiry")
            self.assertEqual(expiry.group(1), "2026-12-21")
            self.assertGreater(dt.date.fromisoformat(expiry.group(1)), dt.date.today())
            self.assertRegex(entry, r"(?ms)^\s+statement:\s*\S")

    def test_compose_and_ci_use_official_postgis_37(self) -> None:
        for compose_file in (
            "docker-compose.yml",
            "docker/docker-compose.production.yml",
            "docker/docker-compose.nginx.yml",
        ):
            compose = (ROOT / compose_file).read_text()
            self.assertIn("image: postgis/postgis:18-3.7-alpine", compose)
            self.assertNotIn("openspp-postgis:", compose)
            self.assertNotIn("dockerfile: docker/postgis/Dockerfile", compose)

        for workflow in ("ci.yml", "ci-full.yml"):
            ci = (ROOT / ".github/workflows" / workflow).read_text()
            self.assertIn("image: postgis/postgis:18-3.7-alpine", ci)
            self.assertNotIn("image: postgis/postgis:18-3.6-alpine", ci)

    def test_dependency_scan_audits_the_built_application_environment(self) -> None:
        dependency_scan = job("dependency-scan")

        self.assertIn("docker/Dockerfile", dependency_scan)
        self.assertIn("--target builder", dependency_scan)
        self.assertIn("/opt/venv", dependency_scan)
        self.assertIn("pip-audit", dependency_scan)
        self.assertIn("pip-audit==2.10.1", dependency_scan)
        self.assertIn("for vulnerability_service in pypi osv", dependency_scan)
        self.assertIn("--path", dependency_scan)
        self.assertNotIn('python-version: "3.12"', dependency_scan)

    def test_dependency_findings_fail_the_job(self) -> None:
        dependency_scan = job("dependency-scan")
        audit_step = dependency_scan.split("- name: Run pip-audit", 1)[1]

        self.assertNotIn("::warning::pip-audit found vulnerabilities", audit_step)
        self.assertNotRegex(audit_step, r"pip-audit[\s\\\S]*\|\|\s*true")

    def test_trivy_scans_pull_requests_and_blocks_high_findings(self) -> None:
        trivy = job("trivy")

        self.assertNotRegex(trivy, r"(?m)^    if:.*event_name")
        self.assertEqual(trivy.count("exit-code: \"1\""), 3)
        self.assertEqual(trivy.count("exit-code: \"0\""), 2)
        self.assertEqual(trivy.count("ignore-unfixed: true"), 2)
        self.assertIn("--target runtime", trivy)
        self.assertIn("Other external sidecars", WORKFLOW)
        self.assertNotIn("aquasecurity/trivy-action@master", trivy)
        self.assertEqual(
            len(
                re.findall(
                    r"aquasecurity/trivy-action@[0-9a-f]{40} # v\d+\.\d+\.\d+",
                    trivy,
                )
            ),
            5,
        )
        self.assertIn("python3 .github/tests/test_security_scanning.py", trivy)
        self.assertIn("Enforce Trivy gates", trivy)
        for outcome in ("FS_VULN_OUTCOME", "FS_MISCONFIG_OUTCOME", "IMAGE_OUTCOME"):
            self.assertIn(f'"${outcome}" == "failure"', trivy)


class TrivyIgnoreTest(unittest.TestCase):
    def test_no_custom_postgis_image_exception_remains(self) -> None:
        self.assertNotIn("docker/postgis/Dockerfile", TRIVY_IGNORE)

    def test_ignore_schema_uses_trivys_expiration_field(self) -> None:
        self.assertNotIn("expiry_date:", TRIVY_IGNORE)

    def test_every_exception_is_reviewed_and_unexpired(self) -> None:
        entries = re.split(r"(?m)^\s*- id:\s*", TRIVY_IGNORE)[1:]
        today = dt.date.today()

        for entry in entries:
            finding_id = entry.splitlines()[0].strip()
            expiry = re.search(r"(?m)^\s+expired_at:\s*(\d{4}-\d{2}-\d{2})\s*$", entry)
            self.assertIsNotNone(expiry, f"{finding_id} has no expired_at review limit")
            self.assertGreater(
                dt.date.fromisoformat(expiry.group(1)),
                today,
                f"{finding_id} has an expired exception",
            )


if __name__ == "__main__":
    unittest.main()
