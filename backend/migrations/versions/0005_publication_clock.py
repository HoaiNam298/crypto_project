"""Stamp publication at the database write, rather than before a delayed flush."""

from alembic import op

revision = "0005_publication_clock"
down_revision = "9842935b8885"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION stamp_signal_publication() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            delay_seconds integer;
            generation_delay numeric;
            reception_delay numeric;
        BEGIN
            SELECT (manifest->>'max_live_delay_seconds')::integer INTO delay_seconds
                FROM analysis_versions WHERE key=NEW.evaluation_version AND kind='EVALUATION';
            IF delay_seconds IS NULL THEN
                RAISE EXCEPTION 'evaluation publication policy missing';
            END IF;
            NEW.generated_at := clock_timestamp();
            generation_delay := extract(epoch FROM NEW.generated_at-NEW.market_as_of);
            reception_delay := extract(epoch FROM NEW.received_at-NEW.market_as_of);
            NEW.late := NEW.execution_mode='LIVE' AND (
                generation_delay < 0 OR generation_delay > delay_seconds OR
                reception_delay < 0 OR reception_delay > delay_seconds);
            IF NEW.late THEN
                NEW.effective := false;
                IF NEW.quality_status <> 'INCOMPLETE' THEN NEW.quality_status := 'STALE'; END IF;
            END IF;
            NEW.timing := jsonb_build_object(
                'received_delay_seconds', reception_delay,
                'generation_delay_seconds', generation_delay,
                'live_deadline', NEW.market_as_of + make_interval(secs=>delay_seconds));
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER stamp_publication BEFORE INSERT ON signal_decisions
        FOR EACH ROW EXECUTE FUNCTION stamp_signal_publication()
    """)


def downgrade():
    op.execute("DROP TRIGGER stamp_publication ON signal_decisions")
    op.execute("DROP FUNCTION stamp_signal_publication()")
