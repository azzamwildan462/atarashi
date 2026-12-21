import pytest

from atarashi.queries import label




@pytest.mark.parametrize("query,text", [
    ("cat:cs.RO", "arXiv cs.RO"),
    ('ti:"path planning" OR abs:"path planning" OR ti:"robot" OR abs:"robot"', "arXiv: path planning, robot"),
    ("openalex:search:path planning|robot", "Di luar arXiv: path planning, robot"),
    ("openalex:I1", "ETH"), ("openalex:I2", "openalex:I2"),
])
def test_queries_have_readable_names(query, text):
    assert label(query, {"openalex:I1": "ETH"}) == text
