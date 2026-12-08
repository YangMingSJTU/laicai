"""Freeze prediction facts and append complete, serialized evaluation revision chains."""

from alembic import op

revision = "0009_predictions"
down_revision = "0008_strategy_visibility"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE predictions (
            id varchar(64) PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY NOT NULL UNIQUE,
            release_id varchar(36) NOT NULL REFERENCES strategy_releases(id),
            snapshot_id varchar(64) NOT NULL REFERENCES data_snapshots(id),
            calendar_id varchar(64) NOT NULL REFERENCES calendar_snapshots(id),
            instrument_id varchar(64) NOT NULL REFERENCES instruments(id),
            data_mode varchar(16) NOT NULL, kind varchar(16) NOT NULL,
            decision_date date NOT NULL, matures_at timestamptz NOT NULL,
            generated_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
            input_hash varchar(64) NOT NULL, payload jsonb NOT NULL,
            UNIQUE(release_id, kind, decision_date),
            CONSTRAINT prediction_data_mode CHECK(data_mode IN ('real', 'fixture')),
            CONSTRAINT prediction_kind CHECK(kind IN ('formal', 'backfill')),
            CONSTRAINT prediction_fixture_identity
                CHECK((data_mode = 'fixture') = (instrument_id LIKE 'TEST:%'))
        );
        CREATE INDEX ix_predictions_release_sequence ON predictions(release_id, sequence);
        CREATE INDEX ix_predictions_matures_at ON predictions(matures_at);
        CREATE TABLE prediction_evaluations (
            id varchar(64) PRIMARY KEY,
            sequence bigint GENERATED ALWAYS AS IDENTITY NOT NULL UNIQUE,
            prediction_id varchar(64) NOT NULL REFERENCES predictions(id),
            version integer NOT NULL,
            evaluated_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
            status varchar(16) NOT NULL, reason_code varchar(64),
            evidence_hash varchar(64) NOT NULL,
            revises_id varchar(64) REFERENCES prediction_evaluations(id),
            revision_reason varchar(512), payload jsonb NOT NULL,
            UNIQUE(prediction_id, version), UNIQUE(prediction_id, evidence_hash),
            CONSTRAINT prediction_evaluation_version CHECK(version >= 1),
            CONSTRAINT prediction_evaluation_status
                CHECK(status IN ('pending', 'evaluated', 'missing', 'anomalous')),
            CONSTRAINT prediction_evaluation_revision CHECK(
                (version = 1 AND revises_id IS NULL AND revision_reason IS NULL) OR
                (version > 1 AND revises_id IS NOT NULL AND revision_reason IS NOT NULL
                 AND revision_reason ~ '[^[:space:]]')
            )
        );
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON predictions
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON prediction_evaluations
            FOR EACH ROW EXECUTE FUNCTION reject_immutable_rewrite();
        CREATE FUNCTION validate_prediction_revision_chain() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE previous prediction_evaluations%ROWTYPE;
        BEGIN
            -- A shared parent lock serializes all writers, including independent workers.
            PERFORM 1 FROM predictions WHERE id = NEW.prediction_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'prediction revision requires an existing prediction';
            END IF;
            SELECT * INTO previous FROM prediction_evaluations
                WHERE prediction_id = NEW.prediction_id ORDER BY version DESC LIMIT 1;
            IF NOT FOUND THEN
                IF NEW.version <> 1 OR NEW.revises_id IS NOT NULL THEN
                    RAISE EXCEPTION 'prediction evaluation chain must start at version one';
                END IF;
            ELSIF NEW.version <> previous.version + 1
                  OR NEW.revises_id IS DISTINCT FROM previous.id THEN
                RAISE EXCEPTION 'prediction evaluation must extend its latest revision';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER prediction_revision_chain BEFORE INSERT ON prediction_evaluations
            FOR EACH ROW EXECUTE FUNCTION validate_prediction_revision_chain();
    """)


def downgrade() -> None:
    op.drop_table("prediction_evaluations")
    op.drop_table("predictions")
    op.execute("DROP FUNCTION validate_prediction_revision_chain()")
