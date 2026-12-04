"""Tests for scripts/check_docs.py, the CI gate that requires comments on code a PR touches.

Run: python3 -m unittest discover -s scripts -p 'test_check_docs.py'
The TypeScript cases need frontend/node_modules (npm ci in frontend/).
"""

import tempfile
import textwrap
import unittest
from pathlib import Path

import check_docs

DOCUMENTED_PY = textwrap.dedent('''\
    """Counts vials so the stock badge can warn before a lab runs out."""


    class Counter:
        """Running vial total for one lot."""

        class Config:
            orm_mode = True

        def __init__(self):
            self.total = 0

        def add(self, n):
            """Add vials received in one delivery."""
            self.total += n


    def helper():
        """Return nothing; exists so tests have a module-level function."""
        def inner():
            return 1
        return inner()
''')

UNDOCUMENTED_PY = textwrap.dedent('''\
    import os


    class Counter:
        def add(self, n):
            self.total += n


    def helper():
        """Helper."""
        return 1


    def untouched():
        return 2
''')


class PythonFindingsTest(unittest.TestCase):
    """Which Python definitions the gate asks to document."""

    def messages(self, source, touched=None, path="backend/app/x.py"):
        """Finding messages only, without line numbers."""
        return [m for _, m in check_docs.python_findings(path, source, touched)]

    def test_documented_file_passes(self):
        self.assertEqual(self.messages(DOCUMENTED_PY), [])

    def test_whole_file_reports_module_class_method_and_thin_docstring(self):
        self.assertEqual(
            self.messages(UNDOCUMENTED_PY),
            [
                "module has no docstring saying what it is for",
                "class Counter has no docstring",
                "function add has no docstring",
                "function helper has no docstring",
                "function untouched has no docstring",
            ],
        )

    def test_only_definitions_containing_changed_lines_are_checked(self):
        # Line 6 is inside Counter.add, so Counter and add are owed comments, untouched() is not.
        self.assertEqual(
            self.messages(UNDOCUMENTED_PY, touched={6}),
            [
                "module has no docstring saying what it is for",
                "class Counter has no docstring",
                "function add has no docstring",
            ],
        )

    def test_deletion_only_change_owes_nothing(self):
        self.assertEqual(self.messages(UNDOCUMENTED_PY, touched=set()), [])

    def test_test_functions_are_exempt_but_test_helpers_are_not(self):
        source = '"""Tests for lots."""\n\ndef test_receive():\n    pass\n\ndef make_lot():\n    pass\n'
        self.assertEqual(
            self.messages(source, path="backend/tests/test_lots.py"),
            ["function make_lot has no docstring"],
        )

    def test_scope_covers_backend_and_scripts_but_not_migrations(self):
        self.assertTrue(check_docs.is_python("backend/app/services/lot_service.py"))
        self.assertTrue(check_docs.is_python("scripts/seed_demo_labs.py"))
        self.assertFalse(check_docs.is_python("backend/alembic/versions/abc_add_column.py"))


class TypeScriptFindingsTest(unittest.TestCase):
    """Which TypeScript files and functions the gate asks to document."""

    def findings(self, source, suffix=".tsx"):
        """Run the TypeScript lister on a temporary file and return its finding messages."""
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / f"Sample{suffix}")
            Path(path).write_text(source)
            return [m for _, m in check_docs.typescript_findings([path], None)[path]]

    def test_documented_file_passes(self):
        source = textwrap.dedent('''\
            /** Shows a lot's vial count on the inventory card. */
            import { useState } from "react";

            /** Count badge for one lot, red once the lab drops below its reorder point. */
            export default function VialBadge() {
              const handleClick = () => setOpen(true);
              return null;
            }

            /** Format a count with its unit so "1 vial" and "3 vials" read naturally. */
            export const plural = (n: number) => `${n} vial${n === 1 ? "" : "s"}`;
        ''')
        self.assertEqual(self.findings(source), [])

    def test_missing_header_functions_and_line_comments_are_reported(self):
        source = textwrap.dedent('''\
            import { useState } from "react";

            export default function VialBadge() {
              return null;
            }

            // Plain line comments don't show on hover, so they don't count.
            export const plural = (n: number) => String(n);

            /** Short. */
            function tiny() {}

            const LIMIT = 5;
        ''')
        self.assertEqual(
            self.findings(source),
            [
                "file has no opening comment saying what it is for",
                "VialBadge has no /** */ comment",
                "plural has no /** */ comment",
                "tiny has no /** */ comment",
            ],
        )

    def test_scope_covers_app_and_e2e_but_not_type_declarations(self):
        self.assertTrue(check_docs.is_typescript("frontend/src/pages/InventoryPage.tsx"))
        self.assertTrue(check_docs.is_typescript("e2e/tests/orders.spec.ts"))
        self.assertFalse(check_docs.is_typescript("frontend/src/vite-env.d.ts"))
        self.assertFalse(check_docs.is_typescript("frontend/vite.config.ts"))


if __name__ == "__main__":
    unittest.main()
