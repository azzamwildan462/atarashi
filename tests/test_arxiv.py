import re
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from atarashi.arxiv import ArxivClient, SourceError, parse_feed
from atarashi.models import Keyword
from atarashi.queries import build_queries

FIX = Path(__file__).parent / "fixtures"
PAGE = (FIX / "arxiv_page.xml").read_bytes()
EMPTY_BUG = (FIX / "arxiv_empty_bug.xml").read_bytes()
ERROR = (FIX / "arxiv_error.xml").read_bytes()
SINCE, UNTIL = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 12, 21, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now, self.sleeps = 100.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def feed(total, ids):
    entries = "".join(
        f"<entry><id>http://arxiv.org/abs/{i}v2</id><title>T {i}</title><summary>S</summary>"
        "<published>2026-12-10T00:00:00Z</published><updated>2026-12-10T00:00:00Z</updated>"
        "<author><name>A</name></author><category term='cs.RO'/></entry>" for i in ids
    )
    return (
        "<feed xmlns='http://www.w3.org/2005/Atom'"
        " xmlns:opensearch='http://a9.com/-/spec/opensearch/1.1/'>"
        f"<opensearch:totalResults>{total}</opensearch:totalResults>{entries}</feed>"
    ).encode()


def make_client(responses):
    clock, requests = Clock(), []
    queue = list(responses)

    def handler(request):
        requests.append(request)
        r = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(r, Exception):
            raise r
        return r if isinstance(r, httpx.Response) else httpx.Response(200, content=r)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ArxivClient(http, sleep=clock.sleep, clock=clock), clock, requests


def three_pages():
    ids = [f"2612.{i:05d}" for i in range(250)]
    return [feed(250, ids[:100]), feed(250, ids[100:200]), feed(250, ids[200:])]


def test_parse_strips_version_and_whitespace():
    total, papers = parse_feed(PAGE)
    assert total > 0 and papers
    assert all(re.fullmatch(r"\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7}", p.arxiv_id) for p in papers)
    assert all("\n" not in p.title and "  " not in p.title for p in papers)
    assert all(p.authors and p.abstract and "cs.RO" in p.categories for p in papers)
    assert papers[0].url == f"https://arxiv.org/abs/{papers[0].arxiv_id}"


def test_empty_result_is_not_an_error():
    assert parse_feed(feed(0, [])) == (0, [])


@pytest.mark.parametrize("body", [EMPTY_BUG, ERROR, b"<html>", b"<html></html>", b""])
def test_bad_feed_raises(body):
    with pytest.raises(SourceError):
        parse_feed(body)


def test_shared_field_queried_once(category):
    other = replace(category, name="Lain", arxiv_fields=("cs.RO", "cs.AI"))
    assert build_queries([category, other]) == ["cat:cs.AI", "cat:cs.RO"]


def test_category_without_field_queries_keywords(category):
    c = replace(category, arxiv_fields=(), keywords=(Keyword('robot "arm"', 1), Keyword("RL", 1)))
    assert build_queries([c]) == ['ti:"RL" OR abs:"RL" OR ti:"robot arm" OR abs:"robot arm"']


def test_fetch_pages_until_total():
    client, _, requests = make_client(three_pages())
    pages = list(client.fetch("cat:cs.RO", SINCE, UNTIL))
    assert [len(p) for p in pages] == [100, 100, 50]
    assert [r.url.params["start"] for r in requests] == ["0", "100", "200"]
    params = requests[0].url.params
    assert params["search_query"] == "(cat:cs.RO) AND submittedDate:[202612010000 TO 202612210000]"
    assert (params["sortBy"], params["sortOrder"]) == ("submittedDate", "descending")


def test_requests_spaced_three_seconds():
    client, clock, _ = make_client(three_pages())
    list(client.fetch("cat:cs.RO", SINCE, UNTIL))
    assert len(clock.sleeps) == 2 and min(clock.sleeps) >= 3


def test_retry_after_honoured():
    busy = httpx.Response(429, headers={"Retry-After": "20"})
    client, clock, _ = make_client([busy, feed(1, ["2612.00001"])])
    assert len(list(client.fetch("cat:cs.RO", SINCE, UNTIL))) == 1
    assert 20 in clock.sleeps


def test_empty_bug_page_is_retried():
    client, _, requests = make_client([EMPTY_BUG, feed(1, ["2612.00001"])])
    assert len(list(client.fetch("cat:cs.RO", SINCE, UNTIL))) == 1
    assert len(requests) == 2


@pytest.mark.parametrize("bad", [httpx.Response(503), httpx.ConnectError("putus")])
def test_gives_up_after_three_attempts(bad):
    client, _, requests = make_client([bad])
    with pytest.raises(SourceError):
        list(client.fetch("cat:cs.RO", SINCE, UNTIL))
    assert len(requests) == 3


def test_total_dropping_to_zero_midway_is_an_error():
    ids = [f"2612.{i:05d}" for i in range(100)]
    client, _, _ = make_client([feed(250, ids), feed(0, [])])
    with pytest.raises(SourceError):
        list(client.fetch("cat:cs.RO", SINCE, UNTIL))
