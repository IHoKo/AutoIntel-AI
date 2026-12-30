from datetime import date
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autointel.api import schemas
from autointel.api.limits import RateLimit, VisitorLimit
from autointel.api.quality import load_quality
from autointel.core.settings import load_app_config
from autointel.ui import charts, client, photos
from autointel.ui.text import export, plain

ROOT = Path(__file__).parents[2]
DAY = date(2024, 3, 15)
SOURCE = schemas.Source(
    number=2, title="Recall 24V001", date=DAY, page=4, url="https://example.com/a.pdf",
    vehicles="FORD EDGE", replaced_by=None, quotes=["see [here](http://evil.example) ![x](y)"],
)  # fmt: skip
WRITTEN = schemas.WrittenAnswer(
    data_through=DAY,
    claims=[schemas.Claim(text="It stalls.", sources=[2], only_owners=True)],
    missing="", sources=[SOURCE], vehicles="FORD EDGE", removed_quotes=0, removed_claims=0,
    model="fake",
)  # fmt: skip
COUNT = schemas.CountAnswer(
    data_through=DAY, headline="5 complaints", facts=["Vehicles: all"],
    trend=["Unusual: 2024-03 is not over"], group_by="month",
    rows=[schemas.Count(label="2024-02", value=2), schemas.Count(label="2024-03", value=3)],
    unfinished="2024-03", notes=["Not a failure rate."],
)  # fmt: skip
SCOPE = schemas.Scope(
    data_through=DAY,
    vehicles=[
        schemas.Model(make="FORD", model="EDGE", years=[2021, 2022]),
        schemas.Model(make="TOYOTA", model="TACOMA", years=[2021]),
    ],
    systems=["ENGINE", "STEERING"],
    max_question_chars=500,
)


class FakeApi:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.filters: list[dict[str, object]] = []
        self.answer: schemas.Answer = WRITTEN
        self.complaints = 5
        self.scope = SCOPE
        self.evaluations = load_quality(ROOT / "evaluation/results")
        monkeypatch.setattr(client, "get", self.get)
        monkeypatch.setattr(client, "ask", self.ask)

    def ask(self, question: str, visitor: str = "") -> schemas.Answer:
        if question == "broken":
            raise client.ApiError("Please try again.")
        return self.answer

    def get(self, schema: type, path: str, **filters: object) -> object:
        if schema is schemas.Scope:
            return self.scope
        if schema is schemas.Evaluations:
            return self.evaluations
        if schema is schemas.Freshness:
            return schemas.Freshness(data_through=DAY, sources=[])
        self.filters.append(filters)
        if schema is schemas.Totals:
            return schemas.Totals(
                data_through=DAY, complaints=self.complaints, crashes=1, fires=0, recalls=2,
                investigations=None,
            )  # fmt: skip
        if schema is schemas.Trend:
            return schemas.Trend(
                data_through=DAY, months=COUNT.rows, unfinished="2024-03", summary=COUNT.trend
            )
        parts = [schemas.Count(label="ENGINE", value=3, share=0.6)]
        return schemas.Components(data_through=DAY, total=5, components=parts)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> FakeApi:
    return FakeApi(monkeypatch)


def open_page(name: str) -> AppTest:
    script = f"from autointel.ui import {name}\n{name}.page()"
    return AppTest.from_string(script, default_timeout=30).run()


def shown(page: AppTest) -> str:
    return "\n".join(str(item.value) for item in [*page.markdown, *page.info, *page.error])


def test_question_shows_answer_with_label_and_harmless_quote(api: FakeApi) -> None:
    page = open_page("ask")
    page.chat_input[0].set_value("Why does it stall?").run()
    assert not page.exception
    text = shown(page)
    assert "It stalls\\." in text and "owner reports only" in text
    # A quote must not turn into a link or load an image.
    assert "](http" not in text and "![" not in text


def test_example_question_can_be_clicked(api: FakeApi) -> None:
    api.answer = COUNT
    page = open_page("ask")
    page.button[0].click().run()
    assert not page.exception
    assert "5 complaints" in shown(page)
    assert "Unusual" in page.warning[0].value
    assert not page.button


def test_failed_question_is_explained_and_the_next_one_works(api: FakeApi) -> None:
    page = open_page("ask")
    page.chat_input[0].set_value("broken").run()
    assert page.error[0].value == "Please try again."
    page.chat_input[0].set_value("Why?").run()
    assert not page.exception and "It stalls" in shown(page)


def test_overview_sends_its_filters(api: FakeApi) -> None:
    page = open_page("overview")
    assert not page.exception
    assert all(value is None for value in api.filters[0].values())
    assert page.metric[3].value == "Not loaded"
    page.selectbox(key="make").set_value("FORD").run()
    page.selectbox(key="model-FORD").set_value("EDGE").run()
    page.selectbox(key="system").set_value("STEERING").run()
    assert not page.exception
    assert api.filters[-1] == {
        "make": "FORD", "model": "EDGE", "year_from": None, "year_to": None, "system": "STEERING",
    }  # fmt: skip
    page.selectbox(key="make").set_value("TOYOTA").run()
    assert api.filters[-1]["model"] is None


def test_car_card_selects_the_vehicle(api: FakeApi) -> None:
    scope = SCOPE.model_copy(
        update={"vehicles": [schemas.Model(make="FORD", model="F-150", years=[2021, 2022])]}
    )
    api.scope = scope
    page = open_page("overview")
    page.button(key="pick-ford-f-150").click().run()
    assert not page.exception
    assert (api.filters[-1]["make"], api.filters[-1]["model"]) == ("FORD", "F-150")
    # The large photo replaces the cards.
    assert not page.button


def test_every_photo_exists_and_is_credited() -> None:
    listed = photos.load()
    stored = {path.name for path in photos.FOLDER.glob("*.jpg")}
    assert {photo.file for photo in listed} == stored
    assert all(photo.author and photo.license for photo in listed)
    assert all(photo.source.startswith("https://commons.wikimedia.org/") for photo in listed)
    assert all(photo.license_url for photo in listed if photo.license.startswith("CC"))
    assert photos.find("FORD", "F-150 HYBRID") and photos.find("FORD", "TRANSIT") is None


def test_overview_without_complaints(api: FakeApi) -> None:
    api.complaints = 0
    page = open_page("overview")
    assert not page.exception and "no complaints" in page.info[0].value


def test_results_page_shows_scores_and_failures(api: FakeApi) -> None:
    page = open_page("quality")
    assert not page.exception
    assert [m.label for m in page.metric][-1] == "Counts right"
    assert any("still gets wrong" in e.label for e in page.expander)


def test_results_page_without_runs(api: FakeApi, tmp_path: Path) -> None:
    api.evaluations = load_quality(tmp_path)
    page = open_page("quality")
    assert not page.exception and "no saved test runs" in page.info[0].value


def test_pages_explain_a_stopped_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTOINTEL_API_URL", "http://127.0.0.1:1")
    for name in ("ask", "overview", "quality"):
        assert "not running" in open_page(name).error[0].value


def test_unfinished_month_is_not_joined_to_the_line() -> None:
    line, dot = charts.over_time(COUNT.rows, "2024-03", True, charts.LIGHT).data
    assert list(line.x) == ["2024-02"]
    assert (list(dot.x), dot.text[0].strip()) == (["2024-03"], "3 so far")


def test_export_has_the_answer_quotes_and_limits() -> None:
    text = export("Why?", WRITTEN)
    assert "owner reports only" in text and "https://example.com/a.pdf" in text
    assert "](http" not in text and "not a failure rate" in text
    assert "| 2024\\-03 (incomplete) | 3 |" in export("How many?", COUNT)


def test_plain_shows_markdown_as_text() -> None:
    assert plain("*a* [b](c)\n$1") == r"\*a\* \[b\]\(c\) \$1"


def test_rate_limit_opens_again_after_a_minute() -> None:
    now = 0.0
    limit = RateLimit(2, lambda: now)
    assert [limit.allow() for _ in range(3)] == [True, True, False]
    now = 60.0
    assert limit.allow()


def test_visitor_limit_is_per_network_and_resets_each_day() -> None:
    today = DAY
    limit = VisitorLimit(1, lambda: today)
    assert limit.allow("192.0.2.1") and limit.allow("192.0.2.2")
    assert not limit.allow("192.0.2.1")
    assert limit.allow("2001:db8::1")
    assert not limit.allow("2001:db8::ffff"), "same IPv6 network"
    assert limit.allow("") and not limit.allow("nonsense"), "unknown visitors share one limit"
    today = date(2024, 3, 16)
    assert limit.allow("192.0.2.1")


def test_public_limits_are_stricter() -> None:
    public = load_app_config(ROOT / "config/app.public.yaml").model_dump()
    local = load_app_config(ROOT / "config/app.yaml").model_dump()
    assert all(public[name] <= local[name] for name in local)
