"""Campaign sound sync reads the campaigns database through its data sources.

Notion refuses a database query under 2022-06-28 once a database has more than
one data source. Only sources with a `TikTok Sound Link` url column are
queried; any failed read raises. httpx is stubbed; Notion is never hit.
"""

import httpx
import pytest

import services.notion as notion


def _page(pid, url="https://tiktok.com/music/x-1"):
    return {
        "id": pid,
        "properties": {
            "TikTok Sound Link": {"url": url},
            "Artist Name": {"title": [{"plain_text": "Artist"}]},
            "Song Name": {"rich_text": [{"plain_text": pid}]},
        },
    }


class FakeClient:
    def __init__(self, sources, pages=None, fail_query=()):
        # sources: {id: properties dict}
        self.sources = sources
        self.pages = pages or {}
        self.fail_query = set(fail_query)
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _resp(self, method, url, status, payload):
        return httpx.Response(status, json=payload, request=httpx.Request(method, url))

    async def get(self, url, headers=None):
        assert headers["Notion-Version"] == notion.NOTION_VERSION_DATA_SOURCES
        self.calls.append(("GET", url))
        if "/databases/" in url:
            return self._resp("GET", url, 200, {
                "data_sources": [{"id": sid} for sid in self.sources]})
        sid = url.rsplit("/data_sources/", 1)[1]
        return self._resp("GET", url, 200, {"properties": self.sources[sid]})

    async def post(self, url, headers=None, json=None):
        assert headers["Notion-Version"] == notion.NOTION_VERSION_DATA_SOURCES
        self.calls.append(("POST", url, dict(json)))
        sid = url.rsplit("/data_sources/", 1)[1].split("/")[0]
        if sid in self.fail_query:
            return self._resp("POST", url, 500, {"message": "boom"})
        assert "TikTok Sound Link" in self.sources[sid], "queried a source lacking the column"
        pages = self.pages[sid]
        start = int(json["start_cursor"].split("-")[1]) if json.get("start_cursor") else 0
        has_more = start + 2 < len(pages)
        return self._resp("POST", url, 200, {
            "results": pages[start:start + 2],
            "has_more": has_more,
            "next_cursor": f"c-{start + 2}" if has_more else None,
        })


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(notion, "NOTION_API_KEY", "key")
    monkeypatch.setattr(notion, "NOTION_CAMPAIGNS_DB", "db")


def _install(monkeypatch, fake):
    monkeypatch.setattr(notion.httpx, "AsyncClient", lambda *a, **k: fake)


URL_COL = {"TikTok Sound Link": {"type": "url"}, "Artist Name": {"type": "title"}}


@pytest.mark.asyncio
async def test_two_sources_one_lacks_the_column(monkeypatch):
    fake = FakeClient(
        {"real": URL_COL, "stub": {"Name": {"type": "title"}}},
        {"real": [_page("a"), _page("b")]},
    )
    _install(monkeypatch, fake)
    rows = await notion.fetch_campaigns_with_sounds()
    assert [r["song"] for r in rows] == ["a", "b"]
    posts = [c for c in fake.calls if c[0] == "POST"]
    assert len(posts) == 1 and "/data_sources/real/query" in posts[0][1]
    assert posts[0][2]["filter"]["and"][0]["property"] == "TikTok Sound Link"


@pytest.mark.asyncio
async def test_single_source(monkeypatch):
    fake = FakeClient({"only": URL_COL}, {"only": [_page("a")]})
    _install(monkeypatch, fake)
    assert [r["song"] for r in await notion.fetch_campaigns_with_sounds()] == ["a"]


@pytest.mark.asyncio
async def test_pagination(monkeypatch):
    fake = FakeClient({"s": URL_COL}, {"s": [_page("a"), _page("b"), _page("c")]})
    _install(monkeypatch, fake)
    rows = await notion.fetch_campaigns_with_sounds()
    assert [r["song"] for r in rows] == ["a", "b", "c"]
    assert sum(1 for c in fake.calls if c[0] == "POST") == 2


@pytest.mark.asyncio
async def test_failed_read_raises(monkeypatch):
    fake = FakeClient(
        {"good": URL_COL, "bad": URL_COL},
        {"good": [_page("a")], "bad": []},
        fail_query={"bad"},
    )
    _install(monkeypatch, fake)
    with pytest.raises(httpx.HTTPStatusError):
        await notion.fetch_campaigns_with_sounds()


@pytest.mark.asyncio
async def test_no_source_has_the_column_raises(monkeypatch):
    fake = FakeClient({"a": {"Name": {"type": "title"}}})
    _install(monkeypatch, fake)
    with pytest.raises(RuntimeError):
        await notion.fetch_campaigns_with_sounds()
