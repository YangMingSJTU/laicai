import unittest

from verify_restore import fingerprint, normalize_constraint


class ConstraintNormalizationTests(unittest.TestCase):
    def test_partial_index_constant_array_round_trip_is_equivalent(self):
        class Result:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class Connection:
            def __init__(self, definition):
                self.definition = definition

            def execute(self, query):
                if "FROM pg_indexes" in query:
                    return Result([("observations", "effective_day", self.definition)])
                return Result([])

        original = (
            "CREATE UNIQUE INDEX effective_day ON public.observations USING btree (day) "
            "WHERE ((kind)::text = ANY ((ARRAY['formal'::character varying, "
            "'initialization'::character varying])::text[]))"
        )
        restored = (
            "CREATE UNIQUE INDEX effective_day ON public.observations USING btree (day) "
            "WHERE ((kind)::text = ANY (ARRAY[('formal'::character varying)::text, "
            "('initialization'::character varying)::text]))"
        )
        baseline = fingerprint(Connection(original))["schema"]
        self.assertEqual(baseline, fingerprint(Connection(restored))["schema"])
        for changed in (
            restored.replace("formal", "backfill"),
            restored.replace("CREATE UNIQUE", "CREATE"),
            restored.replace("(day)", "(account_id)"),
        ):
            self.assertNotEqual(baseline, fingerprint(Connection(changed))["schema"])

    def test_partial_indexes_and_trigger_bodies_affect_fingerprint(self):
        class Result:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class Connection:
            def __init__(self, changed):
                self.changed = changed

            def execute(self, query):
                if "FROM pg_indexes" in query:
                    return Result(
                        [
                            (
                                "actions",
                                "phase_unique",
                                "unique" if self.changed == "index" else "normal",
                            )
                        ]
                    )
                if "FROM pg_proc" in query:
                    return Result(
                        [("immutable", "", "reject" if self.changed == "function" else "allow")]
                    )
                return Result([])

        baseline = fingerprint(Connection(None))["schema"]
        for kind in ("index", "function"):
            self.assertNotEqual(
                baseline["sha256"], fingerprint(Connection(kind))["schema"]["sha256"]
            )
        self.assertIn("indexes", baseline["components"])
        self.assertIn("functions", baseline["components"])

    def test_identity_generation_changes_schema_fingerprint(self):
        class Result:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class Connection:
            def __init__(self, generation):
                self.generation = generation

            def execute(self, query):
                if "information_schema.columns" in query:
                    self.query = query
                    return Result([("account_valuations", "sequence", self.generation)])
                return Result([])

        always, by_default = Connection("ALWAYS"), Connection("BY DEFAULT")
        self.assertNotEqual(
            fingerprint(always)["schema"]["sha256"],
            fingerprint(by_default)["schema"]["sha256"],
        )
        self.assertIn("is_identity,identity_generation", always.query)

    def test_known_postgres_dump_round_trip_cast_is_equivalent(self):
        original = (
            "CHECK (mode = ANY ((ARRAY['real'::character varying, "
            "'fixture'::character varying])::text[]))"
        )
        restored = (
            "CHECK (mode = ANY (ARRAY[('real'::character varying)::text, "
            "('fixture'::character varying)::text]))"
        )
        self.assertEqual(normalize_constraint(original), restored)

    def test_already_distributed_form_is_unchanged(self):
        value = "CHECK (mode = ANY (ARRAY[('real'::character varying)::text]))"
        self.assertEqual(normalize_constraint(value), value)

    def test_changed_allowed_values_are_not_treated_as_equivalent(self):
        value = "CHECK (mode = ANY ((ARRAY['real'::character varying])::text[]))"
        self.assertNotEqual(
            normalize_constraint(value), normalize_constraint(value.replace("real", "fixture"))
        )

    def test_escaped_literal_keeps_exact_content(self):
        value = "(ARRAY['it''s'::character varying])::text[]"
        self.assertEqual(normalize_constraint(value), "ARRAY[('it''s'::character varying)::text]")

    def test_other_casts_and_expressions_are_preserved(self):
        for value in ("CHECK (x::integer > 0)", "(ARRAY[1,2])::text[]", "(ARRAY[field])::text[]"):
            self.assertEqual(normalize_constraint(value), value)

    def test_non_check_constraints_are_unchanged(self):
        value = "FOREIGN KEY (snapshot_id) REFERENCES data_snapshots(id)"
        self.assertEqual(normalize_constraint(value), value)


if __name__ == "__main__":
    unittest.main()
