from pathlib import Path

from alembic import command
from alembic.config import Config

from autointel.storage.db import Connection

CONFIG = Config(Path(__file__).parents[2] / "alembic.ini")


def test_component_migration_keeps_data_both_ways(conn: Connection) -> None:
    command.downgrade(CONFIG, "0001")
    conn.execute("""
        INSERT INTO ingestion_run (source, snapshot, status) VALUES ('x', 'x', 'succeeded');
        INSERT INTO vehicle (make, model, model_year) VALUES ('FORD', 'EDGE', 2022);
        INSERT INTO complaint SELECT 1, vehicle_id, 'EDGE', 'text', NULL, '2024-01-01', NULL,
            false, false, 0, 0, NULL, NULL, NULL, 'hash', run_id FROM vehicle, ingestion_run;
        INSERT INTO complaint_component VALUES (1, 'ENGINE:FAN', 'ENGINE', 'FAN');
    """)
    conn.commit()
    command.upgrade(CONFIG, "head")
    command.downgrade(CONFIG, "0001")
    rows = conn.execute("SELECT * FROM complaint_component").fetchall()
    assert rows == [(1, "ENGINE:FAN", "ENGINE", "FAN")]
