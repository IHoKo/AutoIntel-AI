"""Ingestion runs, vehicles and complaints."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE ingestion_run (
            run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            source text NOT NULL,
            snapshot text NOT NULL,
            files jsonb NOT NULL DEFAULT '[]',
            stats jsonb NOT NULL DEFAULT '{}',
            status text NOT NULL CHECK (status IN ('running', 'succeeded', 'failed')),
            error text,
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz
        );

        CREATE TABLE rejected_record (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            run_id bigint NOT NULL REFERENCES ingestion_run,
            file_name text NOT NULL,
            line_number integer NOT NULL,
            reason text NOT NULL
        );
        COMMENT ON TABLE rejected_record IS
            'Points to the raw line instead of copying it, because raw rows hold personal data.';

        CREATE TABLE vehicle (
            vehicle_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            make text NOT NULL,
            model text NOT NULL,
            model_year smallint NOT NULL,
            UNIQUE (make, model, model_year)
        );

        CREATE TABLE complaint (
            odi_number bigint PRIMARY KEY,
            vehicle_id integer NOT NULL REFERENCES vehicle,
            raw_model text NOT NULL,
            narrative text NOT NULL,
            incident_date date,
            received_date date NOT NULL,
            added_date date,
            crash boolean NOT NULL,
            fire boolean NOT NULL,
            injuries integer NOT NULL,
            deaths integer NOT NULL,
            mileage integer,
            vin11 text,
            state text,
            content_hash text NOT NULL,
            run_id bigint NOT NULL REFERENCES ingestion_run
        );
        COMMENT ON COLUMN complaint.crash IS 'false means not reported, not confirmed absent';
        COMMENT ON COLUMN complaint.fire IS 'false means not reported, not confirmed absent';
        COMMENT ON COLUMN complaint.run_id IS 'run that last changed this complaint';
        CREATE INDEX complaint_vehicle_received ON complaint (vehicle_id, received_date);

        CREATE TABLE complaint_component (
            odi_number bigint NOT NULL REFERENCES complaint ON DELETE CASCADE,
            component text NOT NULL,
            system text NOT NULL,
            subsystem text,
            PRIMARY KEY (odi_number, component)
        );
        CREATE INDEX complaint_component_system ON complaint_component (system);
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE complaint_component, complaint, vehicle, rejected_record, ingestion_run;
    """)
