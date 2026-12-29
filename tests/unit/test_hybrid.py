from pathlib import Path

import pytest
import Stemmer

from autointel.core.settings import load_retrieval_config
from autointel.evaluation.search import load_questions, summarise
from autointel.retrieval.dense import Hit
from autointel.retrieval.hybrid import asks_owners, blend, fuse
from autointel.retrieval.keywords import terms
from autointel.retrieval.vehicles import Vehicle, VehicleFinder, load_vehicle_words

ROOT = Path(__file__).parents[2]
MODELS = {
    "FORD": "EXPLORER,EXPLORER HYBRID,BRONCO,BRONCO SPORT,F-150,F-150 LIGHTNING BEV,F-250 SD,"
    "ESCAPE,EDGE,MUSTANG,MUSTANG MACH E,TRANSIT,TRANSIT CONNECT",
    "CHEVROLET": "BOLT EV,BOLT EUV,SILVERADO 1500,SILVERADO EV,3500,EQUINOX",
    "TOYOTA": "RAV4,RAV4 HYBRID,4RUNNER,86,COROLLA,COROLLA CROSS",
}
VEHICLES = [
    Vehicle(number, make, model, year)
    for number, (make, model, year) in enumerate(
        (make, model, year)
        for make, models in MODELS.items()
        for model in models.split(",")
        for year in (2021, 2022, 2023)
    )
]
FINDER = VehicleFinder(VEHICLES, load_vehicle_words(ROOT / "config/vehicle_words.yaml"))


@pytest.mark.parametrize(
    ("question", "models", "years"),
    [
        ("2022 Ford Explorer rear axle bolt", "EXPLORER,EXPLORER HYBRID", "2022"),
        ("my Silverado 6.2L died", "SILVERADO 1500", "2021,2022,2023"),
        ("Is the Bolt safe? chevy bolt 2021", "BOLT EV,BOLT EUV", "2021"),
        ("2022 Explorer Hybrid stalls", "EXPLORER,EXPLORER HYBRID", "2022"),
        ("Bronco roof leak", "BRONCO", "2021,2022,2023"),
        ("Bronco Sport 2021-2022 stalls", "BRONCO SPORT", "2021,2022"),
        ("f150 lightning trailer lights", "F-150 LIGHTNING BEV", "2021,2022,2023"),
        ("F150 2023 radio", "F-150", "2023"),
        ("Mach-E windshield", "MUSTANG MACH E", "2021,2022,2023"),
        ("super duty battery", "F-250 SD", "2021,2022,2023"),
        ("rav 4 fuel smell", "RAV4,RAV4 HYBRID", "2021,2022,2023"),
        ("2021 or 2022 4 Runner", "4RUNNER", "2021,2022"),
        ("Ford Escape vs Toyota RAV4", "ESCAPE,RAV4,RAV4 HYBRID", "2021,2022,2023"),
        ("2015 Ford Edge", "EDGE", "2021,2022,2023"),
        ("Toyota problems", MODELS["TOYOTA"], "2021,2022,2023"),
        ("Explorer recall announced in 2023", "EXPLORER,EXPLORER HYBRID", "2021,2022,2023"),
        ("Honda Civic 2021 light", "", ""),
        ("escape a burning car at the edge of the road after 86 miles", "", ""),
    ],
)
def test_vehicles_in_a_question(question: str, models: str, years: str) -> None:
    found = FINDER.find(question)
    assert {v.model for v in found} == set(filter(None, models.split(",")))
    assert {str(v.model_year) for v in found} == set(filter(None, years.split(",")))


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("2021 Explorer vs 2023 Ford Escape", "EXPLORER 2021,EXPLORER HYBRID 2021,ESCAPE 2023"),
        ("2021 Ford Bronco vs 2023 Toyota 4Runner", "BRONCO 2021,4RUNNER 2023"),
        ("Bronco and 4Runner 2022", "BRONCO 2022,4RUNNER 2022"),
        ("compare 2022 bronco with escape", "BRONCO 2022,ESCAPE 2022"),
        ("2019 Bronco", ""),
        ("2019-2021 Bronco", ""),
        ("2019 Bronco and 2021 4Runner", ""),
    ],
)
def test_each_vehicle_keeps_its_own_year(question: str, expected: str) -> None:
    found = FINDER.find(question, exact=True, names=["escape"])
    assert {f"{v.model} {v.model_year}" for v in found} == set(filter(None, expected.split(",")))


def test_terms_keep_codes_and_unify_campaign_numbers() -> None:
    stemmer = Stemmer.Stemmer("english")
    assert terms("25V-274", stemmer) == terms("25V274000", stemmer) == ["25v274"]
    assert terms("6.2L TSB 24-2182", stemmer) == ["6.2l", "tsb", "24-2182", "24", "2182"]
    assert terms("flickering", stemmer) == terms("the flicker", stemmer)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("What do owners say about the brakes?", True),
        ("Owner experiences with the Tacoma", True),
        ("Are drivers complaining about windshields?", True),
        ("How does Ford fix the screen?", False),
        ("When will Toyota send owners their second key?", False),
    ],
)
def test_questions_about_owner_experience(question: str, expected: bool) -> None:
    assert asks_owners(question) is expected


def test_fusion_rewards_agreement_and_weight() -> None:
    scores = fuse([([1, 2], 1.0), ([2, 3], 1.0)], 60)
    assert max(scores, key=lambda i: scores[i]) == 2
    assert fuse([([1], 1.0), ([2], 1.1)], 60)[2] > fuse([([1], 1.0)], 60)[1]


def test_reranking_keeps_official_sources_up() -> None:
    kinds = ["recall", "complaint", "recall", "complaint"]
    hits = [Hit(n, kind, str(n), None, "", 0.5) for n, kind in enumerate(kinds)]
    # The reranker likes the complaints most, and the second recall more than the first.
    order = [hit.passage_id for hit in blend(hits, [0.0, 0.9, 0.5, 0.8], 60, 1.1)]
    assert set(order[:2]) == {0, 2}
    assert order[2:] == [1, 3]


def test_scores() -> None:
    assert summarise([1, 4, 8, None]) == (4, 0.5, 0.75, (1 + 1 / 4 + 1 / 8) / 4)


def test_project_files_are_valid() -> None:
    questions = load_questions(ROOT / "evaluation/search.yaml")
    assert {q.split for q in questions} == {"dev", "test"}
    assert len({q.question for q in questions}) == len(questions)
    assert all(q.split == "dev" for q in questions if q.known)
    load_retrieval_config(ROOT / "config/retrieval.yaml")
