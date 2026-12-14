"""Unit tests for JavaScript checks in scripts/lint/check_odoo19.py."""

import importlib
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1]


def _load_lint_modules():
    """Import scripts/lint modules regardless of the current working directory."""
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    check_odoo19 = importlib.import_module("lint.check_odoo19")
    common = importlib.import_module("lint.common")
    return check_odoo19, common


check_odoo19, lint_common = _load_lint_modules()


class TestCheckOdoo19JavaScript(unittest.TestCase):
    """Focused tests for Odoo19Checker.check_js_file and CLI --js mode."""

    def setUp(self):
        super().setUp()
        self.checker = check_odoo19.Odoo19Checker(lint_common.LintConfig())

    def _write_js(self, tmp_dir: str, name: str, content: str) -> Path:
        path = Path(tmp_dir) / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_flags_removed_use_service_calls(self):
        """useService('rpc') and useService('user') are reported as errors."""
        source = (
            "/** @odoo-module **/\n"
            'import {useService} from "@web/core/utils/hooks";\n'
            "export class Demo {\n"
            "    setup() {\n"
            '        this.rpc = useService("rpc");\n'
            "        this.user = useService('user');\n"
            "        this.rpcTemplate = useService(`rpc`, {optional: true});\n"
            "        this.wrapped = useService(\n"
            '            "user"\n'
            "        );\n"
            "    }\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            js_file = self._write_js(tmp_dir, "removed_services.js", source)
            violations = self.checker.check_js_file(str(js_file))

        self.assertEqual(len(violations), 4)
        self.assertEqual([v.line for v in violations], [5, 6, 7, 8])
        self.assertTrue(all(v.rule_id == "odoo19.removed_web_service" for v in violations))
        self.assertTrue(all(v.severity == lint_common.Severity.ERROR for v in violations))
        self.assertTrue(all(v.doc_link is None for v in violations))
        self.assertIn("'rpc'", violations[0].message)
        self.assertIn("@web/core/network/rpc", violations[0].suggestion)
        self.assertIn("'user'", violations[1].message)
        self.assertIn("@web/core/user", violations[1].suggestion)

    def test_flags_env_services_access(self):
        """Direct env.services.rpc and env.services.user access is reported."""
        source = (
            "export function load(env) {\n"
            '    const res = this.env.services.rpc("/dci/security/warnings", {});\n'
            '    const ok = env.services.user.hasGroup("base.group_system");\n'
            "    return [res, ok];\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            js_file = self._write_js(tmp_dir, "env_services.js", source)
            violations = self.checker.check_js_file(str(js_file))

        self.assertEqual(len(violations), 2)
        self.assertEqual([v.line for v in violations], [2, 3])
        self.assertIn("'rpc'", violations[0].message)
        self.assertIn("'user'", violations[1].message)
        self.assertTrue(all(v.severity == lint_common.Severity.ERROR for v in violations))

    def test_ignores_comments_and_preserves_line_numbers(self):
        """Removed service calls inside comments are ignored without shifting line numbers."""
        source = (
            "// Previously: this.rpc = useService('rpc');\n"
            "// Also removed: this.env.services.user\n"
            "/*\n"
            ' * Migration note: replaced useService("user")\n'
            " * and env.services.rpc with direct imports.\n"
            " */\n"
            "export class StillBroken {\n"
            "    setup() {\n"
            '        this.rpc = useService("rpc");\n'
            "    }\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            js_file = self._write_js(tmp_dir, "comments.js", source)
            violations = self.checker.check_js_file(str(js_file))

        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].line, 9)
        self.assertIn("'rpc'", violations[0].message)

    def test_detects_removed_service_calls_after_quoted_urls_and_globs(self):
        """Quoted URLs and globs do not hide later removed service calls or shift line numbers."""
        source = (
            'const a = "https://example.com/a"; this.rpc = useService("rpc");\n'
            "const b = 'http://example.com/b'; this.user = useService('user');\n"
            "const c = `https://example.com/c`; const u = env.services.user;\n"
            'const d = "escaped \\" https://example.com/d"; const empty = ""; this.r = env.services.rpc;\n'
            'const glob = "static/*";\n'
            "export class AfterGlob {\n"
            "    setup() {\n"
            '        this.rpc = useService("rpc");\n'
            "    }\n"
            "}\n"
            '/* real comment quoting useService("user") */\n'
            "const glob2 = 'assets/*';\n"
            "const broken = useService('user');\n"
            "const closing = '*/index.js';\n"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            js_file = self._write_js(tmp_dir, "urls_and_globs.js", source)
            violations = self.checker.check_js_file(str(js_file))

        self.assertEqual([v.line for v in violations], [1, 2, 3, 4, 8, 13])
        self.assertEqual(
            [v.rule_id for v in violations],
            ["odoo19.removed_web_service"] * 6,
        )
        self.assertTrue(all(v.doc_link is None for v in violations))

    def test_allows_valid_imports_and_supported_services(self):
        """Odoo 19 direct rpc/user imports, valid services, and lookalike names pass."""
        source = (
            "/** @odoo-module **/\n"
            'import {rpc} from "@web/core/network/rpc";\n'
            'import {user} from "@web/core/user";\n'
            'import {useService} from "@web/core/utils/hooks";\n'
            "export class ValidComponent {\n"
            "    setup() {\n"
            '        this.action = useService("action");\n'
            '        this.orm = useService("orm");\n'
            '        this.custom = myuseService("rpc");\n'
            "        this.settings = this.env.services.user_settings;\n"
            "        this.client = this.env.services.rpc_client;\n"
            "    }\n"
            "    async check() {\n"
            '        if (await user.hasGroup("base.group_system")) {\n'
            '            return rpc("/dci/security/warnings", {});\n'
            "        }\n"
            "        return null;\n"
            "    }\n"
            "}\n"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            js_file = self._write_js(tmp_dir, "valid.js", source)
            violations = self.checker.check_js_file(str(js_file))

        self.assertEqual(violations, [])

    def test_reports_error_on_invalid_utf8_read_error(self):
        """An undecodable UTF-8 JavaScript file fails visibly with an error violation."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            js_file = Path(tmp_dir) / "bad_encoding.js"
            js_file.write_bytes(b"\xff\xfe\x00useService('rpc')")
            violations = self.checker.check_js_file(str(js_file))

        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].file_path, str(js_file))
        self.assertEqual(violations[0].rule_id, "odoo19.js_read_error")
        self.assertEqual(violations[0].severity, lint_common.Severity.ERROR)
        self.assertIn("Could not read JavaScript file", violations[0].message)

    def test_reports_error_on_os_read_errors(self):
        """OSErrors (permission, directory, missing file) report an error instead of returning silently."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            dir_named_js = Path(tmp_dir) / "directory.js"
            dir_named_js.mkdir()
            missing_js = Path(tmp_dir) / "missing.js"
            unreadable_js = self._write_js(tmp_dir, "unreadable.js", "export const x = 1;\n")

            dir_violations = self.checker.check_js_file(str(dir_named_js))
            missing_violations = self.checker.check_js_file(str(missing_js))
            with mock.patch("builtins.open", side_effect=PermissionError("permission denied")):
                perm_violations = self.checker.check_js_file(str(unreadable_js))

        for label, violations in (
            ("directory", dir_violations),
            ("missing", missing_violations),
            ("permission", perm_violations),
        ):
            with self.subTest(case=label):
                self.assertEqual(len(violations), 1)
                self.assertEqual(violations[0].rule_id, "odoo19.js_read_error")
                self.assertEqual(violations[0].severity, lint_common.Severity.ERROR)
                self.assertIn("Could not read JavaScript file", violations[0].message)

    def test_cli_js_mode_exits_nonzero_on_read_error(self):
        """CLI --js exits with code 1 when a JavaScript file cannot be read."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            bad_js = Path(tmp_dir) / "corrupt.js"
            bad_js.write_bytes(b"\xff\xfe")
            stdout = io.StringIO()
            with (
                mock.patch.object(sys, "argv", ["check_odoo19.py", "--js", str(bad_js)]),
                redirect_stdout(stdout),
            ):
                exit_code = check_odoo19.main()

        self.assertEqual(exit_code, 1)
        self.assertIn("Could not read JavaScript file", stdout.getvalue())

    def test_skips_non_js_and_ignored_files(self):
        """Non-.js files and ignored paths produce no violations."""
        checker = check_odoo19.Odoo19Checker(lint_common.LintConfig(ignore_patterns=["*/ignored.js"]))
        with tempfile.TemporaryDirectory() as tmp_dir:
            txt_file = Path(tmp_dir) / "notes.txt"
            txt_file.write_text('useService("rpc")', encoding="utf-8")
            ignored_js = Path(tmp_dir) / "ignored.js"
            ignored_js.write_bytes(b"\xff\xfe")

            self.assertEqual(checker.check_js_file(str(txt_file)), [])
            self.assertEqual(checker.check_js_file(str(ignored_js)), [])


if __name__ == "__main__":
    unittest.main()
