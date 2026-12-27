"""Exercise the actual migration predicates without opening a PostgreSQL connection."""

import re
import sqlite3
import unittest
from pathlib import Path


class ManagedPg17MembershipTests(unittest.TestCase):
    def test_only_expected_managed_dba_entry_qualifies(self):
        migrations = Path(__file__).resolve().parents[1] / "alembic" / "versions"
        for revision, granted_role in (
            ("002_mvp", "ordura_worker_queue"),
            ("006_auth", "ordura_definer_auth"),
        ):
            with self.subTest(revision=revision):
                migration = next(migrations.glob(f"*{revision}*.py")).read_text(encoding="utf-8")
                matched = re.search(
                    r"AND NOT \(\s*(v_managed_pg17\s+AND.+?AND NOT am\.set_option)\s*\);",
                    migration,
                    re.S,
                )
                self.assertIsNotNone(matched)
                predicate = matched.group(1)
                self.assertIn("oid = 10 AND rolname = 'supabase_admin' AND rolsuper", migration)
                self.assertIn("BETWEEN 170000 AND 179999", migration)
                self.assertIn("current_database() = 'postgres'", migration)
                self.assertIn("ordura.managed_pg17_migrations", migration)

                query = f"""
                    SELECT ({predicate})
                    FROM (SELECT ? AS v_managed_pg17),
                         (SELECT ? AS rolname) r,
                         (SELECT ? AS rolname, ? AS rolcreaterole, ? AS rolsuper) m,
                         (SELECT ? AS grantor, ? AS admin_option,
                                 ? AS inherit_option, ? AS set_option) am
                """
                valid = [1, granted_role, "postgres", 1, 0, 10, 1, 0, 0]
                with sqlite3.connect(":memory:") as conn:
                    self.assertEqual(conn.execute(query, valid).fetchone(), (1,))
                    denied = (
                        (0, 0), (1, "unrelated"), (2, "ordura_app"),
                        (2, "PUBLIC"), (2, "service_role"), (3, 0),
                        (4, 1), (5, 11), (6, 0), (7, 1), (8, 1),
                    )
                    for column, value in denied:
                        with self.subTest(column=column, value=value):
                            row = valid.copy()
                            row[column] = value
                            self.assertEqual(conn.execute(query, row).fetchone(), (0,))


if __name__ == "__main__":
    unittest.main()
