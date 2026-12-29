from datetime import date
from pathlib import Path

import pytest

from autointel.analytics.metrics import Query, Row, is_complete, run
from autointel.analytics.report import write
from autointel.analytics.route import CannotCount, Form, Request, check
from autointel.evaluation.answers import load
from autointel.evaluation.counts import CountQuestion
from autointel.retrieval.vehicles import VehicleFinder, load_vehicle_words, load_vehicles
from autointel.storage.db import Connection

ROOT = Path(__file__).parents[2]
FORM = Form(
    kind="count", record="complaints", measure="records", system=None, word=None, date_from=None,
    date_to=None, group_by="none", trend=False, vehicles=[], unsupported="",
)  # fmt: skip


@pytest.fixture
def stored(conn: Connection) -> Connection:
    conn.execute("""
        INSERT INTO ingestion_run (source, snapshot, status) VALUES ('x', 'x', 'succeeded');
        INSERT INTO vehicle (make, model, model_year) VALUES
            ('FORD', 'EDGE', 2022), ('FORD', 'BRONCO', 2021), ('TOYOTA', 'TACOMA', 2021);
        INSERT INTO component VALUES ('ENGINE', 'ENGINE', 'ENGINE', NULL),
            ('ENGINE:FAN', 'ENGINE', 'ENGINE', 'FAN'), ('STEERING', 'STEERING', 'STEERING', NULL);
        INSERT INTO complaint SELECT n, vehicle_id, model, narrative, NULL, day, NULL,
            crash, false, injuries, 0, NULL, NULL, NULL, 'h',
            (SELECT max(run_id) FROM ingestion_run)
        FROM (VALUES
            (1, 'EDGE', 'The brakes failed', date '2024-01-10', true, 2),
            (2, 'EDGE', 'Handbrake is fine', date '2024-03-05', false, 0),
            (3, 'BRONCO', '100% dead (engine)', date '2024-03-15', true, 1)
        ) AS c (n, model, narrative, day, crash, injuries) JOIN vehicle USING (model);
        INSERT INTO complaint_component VALUES
            (1, 'ENGINE'), (1, 'ENGINE:FAN'), (1, 'STEERING'), (2, 'STEERING'), (3, 'ENGINE');
        INSERT INTO recall SELECT '24V001000', 'Ford', NULL, NULL, date '2024-02-01', NULL, NULL,
            NULL, NULL, 'd', 'c', 'r', NULL, false, false, 'h', max(run_id) FROM ingestion_run;
        INSERT INTO recall_vehicle
            SELECT '24V001000', vehicle_id, 'ENGINE', NULL, NULL FROM vehicle WHERE make = 'FORD';
    """)
    conn.commit()
    return conn


def finder(conn: Connection) -> VehicleFinder:
    return VehicleFinder(
        load_vehicles(conn), load_vehicle_words(ROOT / "config/vehicle_words.yaml")
    )


def test_records_with_several_components_or_vehicles_count_once(stored: Connection) -> None:
    assert run(stored, Query(system="ENGINE")).total == 2
    assert run(stored, Query(measure="injuries", system="ENGINE")).total == 3
    by_system = run(stored, Query(group_by="system"))
    assert (by_system.total, by_system.rows) == (3, [Row("ENGINE", 2), Row("STEERING", 2)])
    recalls = run(stored, Query(record="recalls", group_by="model"))
    assert (recalls.total, len(recalls.rows)) == (1, 2)


def test_filters(stored: Connection) -> None:
    assert run(stored, Query(measure="crashes")).total == 2
    assert run(stored, Query(word="brake")).total == 1
    assert run(stored, Query(word="dead (")).total == 1
    assert run(stored, Query(word=".*")).total == 0
    assert run(stored, Query(date_from=date(2024, 3, 5), date_to=date(2024, 3, 5))).total == 1
    assert run(stored, Query(vehicle_ids=[])).total == 0
    with pytest.raises(ValueError, match="only for complaints"):
        run(stored, Query(record="recalls", measure="deaths"))


def test_quiet_months_are_shown_as_zero(stored: Connection) -> None:
    result = run(stored, Query(group_by="month"))
    assert result.rows == [Row("2024-01", 1), Row("2024-02", 0), Row("2024-03", 2)]
    assert not is_complete("2024-03", "month", result.last_day)
    assert is_complete("2024-02", "month", result.last_day)
    assert is_complete("2024-02", "month", date(2024, 2, 29))


@pytest.mark.parametrize(
    ("changes", "question"),
    [
        ({"vehicles": ["Honda Civic"]}, "How many Honda Civic complaints?"),
        ({"vehicles": ["Edge", "Honda CR-V"]}, "Compare the Ford Edge and Honda CR-V"),
        ({"vehicles": ["2019 Ford Edge"]}, "How many 2019 Ford Edge complaints?"),
        ({"vehicles": ["2019-2022 Ford Edge"]}, "2019-2022 Ford Edge complaints"),
        ({"vehicles": ["Toyota", "Ford Edge"]}, "Toyota against the Ford Edge"),
        ({"unsupported": "state"}, "How many in Texas?"),
        ({"system": "WINGS"}, "Wing complaints"),
        ({"record": "recalls", "measure": "deaths"}, "Deaths in recalls"),
    ],
)
def test_never_counts_when_a_condition_would_be_lost(
    stored: Connection, changes: dict[str, object], question: str
) -> None:
    form = Form.model_validate(FORM.model_dump() | changes)
    with pytest.raises(CannotCount):
        check(form, question, finder(stored), ["ENGINE", "STEERING"])


def test_report_has_number_share_and_limits(stored: Connection) -> None:
    form = FORM.model_copy(update={"system": "ENGINE", "vehicles": ["Ford Bronco"]})
    request = check(form, "Ford Bronco engine", finder(stored), ["ENGINE"])
    text = "\n".join(write(stored, request, "FORD BRONCO"))
    assert text.startswith("1 complaints")
    assert "100.0% of the 1 complaints" in text
    assert "not a failure rate" in text
    trend = "\n".join(write(stored, Request(Query(group_by="month"), True, []), "all"))
    assert "too few records" in trend and "(incomplete)" in trend


def test_question_file_is_valid() -> None:
    questions = load(ROOT / "evaluation/counts.yaml", CountQuestion)
    assert {q.expect for q in questions if q.split == "test"} == {"count", "text", "refuse"}
