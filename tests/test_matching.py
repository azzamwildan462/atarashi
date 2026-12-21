from dataclasses import replace

import pytest

from atarashi.matching import match
from atarashi.models import Keyword


@pytest.mark.parametrize("title,abstract,score", [
    ("Motion Planning for Arms", "", 100),
    ("Arms", "We study motion-planning.", 50),
    ("Robot motion plannings", "", 100),
    ("Arms", "motion\nplanning", 50),
    ("Motion Planning", "motion planning", 100),
    ("Arms", "Nothing here", None),
])
def test_score(paper, category, title, abstract, score):
    result = match(replace(paper, title=title, abstract=abstract), category)
    assert (result and result.score) == score


def test_weights_add_up_across_keywords(paper, category):
    c = replace(category, keywords=(Keyword("arm", 1), Keyword("robot", 2)))
    p = replace(paper, title="Arms", abstract="A robot")  # 1x2 + 2x1 = 4 dari 6
    assert match(p, c).score == 67


def test_below_threshold_rejected(paper, category):
    p = replace(paper, title="Arms", abstract="motion planning")
    assert match(p, replace(category, threshold=51)) is None


def test_partial_word_not_matched(paper, category):
    c = replace(category, keywords=(Keyword("RL", 5),))
    assert match(replace(paper, title="World models"), c) is None
    assert match(replace(paper, title="RL for arms"), c).score == 100


def test_excluded_wins(paper, category):
    c = replace(category, excluded=("protein",))
    assert match(replace(paper, abstract="Protein motion"), c) is None


def test_field_is_and_with_keywords(paper, category):
    assert match(replace(paper, categories=("cs.CV",)), category) is None


def test_cross_listed_field_matches(paper, category):
    assert match(replace(paper, categories=("cs.AI", "cs.RO")), category) is not None


def test_no_keywords_accepts_whole_field(paper, category):
    result = match(replace(paper, title="Anything"), replace(category, keywords=()))
    assert (result.score, result.matched) == (100, ())


def test_matched_reasons(paper, category):
    c = replace(category, keywords=(Keyword("motion planning", 3), Keyword("drone", 3)))
    assert match(paper, c).matched == ("motion planning",)


@pytest.mark.parametrize("z,score", [(None, None), (1.0, None), (1.9, None), (2.0, 50), (3.0, 100), (9.0, 100)])
def test_meaning_alone(paper, category, z, score):
    result = match(replace(paper, title="Arms", abstract=""), category, z)
    assert (result and result.score) == score


def test_weak_keyword_and_meaning_reinforce_each_other(paper, category):
    c = replace(category, keywords=(Keyword("robot", 2),))
    p = replace(paper, title="Arms", abstract="robot")  # kata kunci saja: 33
    assert match(p, c) is None
    result = match(p, c, 1.6)  # 1 - (1 - 0,33)(1 - 0,3) = 0,53
    assert (result.score, result.matched, result.similarity) == (53, ("robot",), 0.3)


def test_meaning_respects_exclusion_field_and_switch(paper, category):
    p = replace(paper, title="Arms", abstract="protein")
    assert match(p, replace(category, excluded=("protein",)), 5.0) is None
    assert match(p, replace(category, arxiv_fields=("cs.CV",)), 5.0) is None
    assert match(p, replace(category, semantic=False), 5.0) is None


def test_zero_threshold_still_needs_some_evidence(paper, category):
    p = replace(paper, title="Arms", abstract="")
    assert match(p, replace(category, threshold=0), 0.5) is None


def test_description_only_category_waits_for_meaning(paper, category):
    c = replace(category, keywords=(), description="Robot planning")
    assert match(paper, c) is None
    assert match(paper, c, 2.5).score == 75
