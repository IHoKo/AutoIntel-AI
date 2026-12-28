"""Shared component table, recalls, investigations and manufacturer communications."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE component (
            component text PRIMARY KEY,
            raw_system text NOT NULL,
            system text NOT NULL,
            subsystem text
        );
        COMMENT ON COLUMN component.system IS
            'raw_system after grouping by config/component_systems.yaml';
        CREATE INDEX component_system ON component (system);

        INSERT INTO component (component, raw_system, system, subsystem)
        SELECT DISTINCT component, system, system, subsystem FROM complaint_component;
        ALTER TABLE complaint_component
            DROP COLUMN system,
            DROP COLUMN subsystem,
            ADD FOREIGN KEY (component) REFERENCES component;
        CREATE INDEX complaint_component_component ON complaint_component (component);

        CREATE TABLE recall (
            campaign_number text PRIMARY KEY,
            manufacturer text NOT NULL,
            mfr_campaign_number text,
            units_affected integer,
            report_received_date date NOT NULL,
            owners_notified_date date,
            added_date date,
            influenced_by text,
            fmvss text,
            defect text NOT NULL,
            consequence text NOT NULL,
            remedy text NOT NULL,
            notes text,
            do_not_drive boolean NOT NULL,
            park_outside boolean NOT NULL,
            content_hash text NOT NULL,
            run_id bigint NOT NULL REFERENCES ingestion_run
        );
        COMMENT ON COLUMN recall.units_affected IS
            'whole campaign, including vehicles outside the project scope; not a population';

        CREATE TABLE recall_vehicle (
            campaign_number text NOT NULL REFERENCES recall ON DELETE CASCADE,
            vehicle_id integer NOT NULL REFERENCES vehicle,
            component text NOT NULL REFERENCES component,
            manufactured_from date,
            manufactured_to date,
            UNIQUE NULLS NOT DISTINCT
                (campaign_number, vehicle_id, component, manufactured_from, manufactured_to)
        );
        CREATE INDEX recall_vehicle_vehicle ON recall_vehicle (vehicle_id);

        CREATE TABLE investigation (
            action_number text PRIMARY KEY,
            opened_date date NOT NULL,
            closed_date date,
            subject text NOT NULL,
            summary text NOT NULL,
            content_hash text NOT NULL,
            run_id bigint NOT NULL REFERENCES ingestion_run
        );

        CREATE TABLE investigation_vehicle (
            action_number text NOT NULL REFERENCES investigation ON DELETE CASCADE,
            vehicle_id integer NOT NULL REFERENCES vehicle,
            component text NOT NULL REFERENCES component,
            PRIMARY KEY (action_number, vehicle_id, component)
        );
        CREATE INDEX investigation_vehicle_vehicle ON investigation_vehicle (vehicle_id);

        CREATE TABLE investigation_recall (
            action_number text NOT NULL REFERENCES investigation ON DELETE CASCADE,
            campaign_number text NOT NULL,
            PRIMARY KEY (action_number, campaign_number)
        );
        COMMENT ON TABLE investigation_recall IS
            'Official NHTSA links. A campaign may be missing from recall when out of scope.';

        CREATE TABLE communication (
            nhtsa_id bigint PRIMARY KEY,
            document_number text,
            communication_type text,
            communication_date date,
            added_date date NOT NULL,
            mfr_campaign_id text,
            summary text NOT NULL,
            content_hash text NOT NULL,
            run_id bigint NOT NULL REFERENCES ingestion_run
        );

        CREATE TABLE communication_vehicle (
            nhtsa_id bigint NOT NULL REFERENCES communication ON DELETE CASCADE,
            vehicle_id integer NOT NULL REFERENCES vehicle,
            component text NOT NULL REFERENCES component,
            PRIMARY KEY (nhtsa_id, vehicle_id, component)
        );
        CREATE INDEX communication_vehicle_vehicle ON communication_vehicle (vehicle_id);
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE communication_vehicle, communication, investigation_recall,
            investigation_vehicle, investigation, recall_vehicle, recall;
        ALTER TABLE complaint_component ADD system text, ADD subsystem text;
        UPDATE complaint_component cc SET system = c.raw_system, subsystem = c.subsystem
        FROM component c WHERE c.component = cc.component;
        ALTER TABLE complaint_component ALTER system SET NOT NULL;
        DROP INDEX complaint_component_component;
        CREATE INDEX complaint_component_system ON complaint_component (system);
        ALTER TABLE complaint_component DROP CONSTRAINT complaint_component_component_fkey;
        DROP TABLE component;
    """)
