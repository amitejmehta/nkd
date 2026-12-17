from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nkd import web
from nkd.utils import param_schemas
from nkd.web import (
    WEB_FNS,
    browser_click,
    browser_goto,
    browser_page,
    browser_screenshot,
    browser_snapshot,
    browser_type,
    fetch_url,
    web_search,
)


@pytest.fixture
def mock_cwd(tmp_path):
    with patch("nkd.tools.cwd_ctx") as mock:
        mock.get.return_value = tmp_path
        yield tmp_path


@pytest.fixture
def page():
    page = MagicMock()
    page.goto = AsyncMock()
    page.wait_for_timeout = AsyncMock()
    page.wait_for_selector = AsyncMock()
    page.inner_text = AsyncMock(return_value="Hello World")
    page.eval_on_selector_all = AsyncMock(return_value=[])

    @asynccontextmanager
    async def fake():
        yield page

    with patch("nkd.web.browser_page", fake):
        yield page


@pytest.mark.asyncio
async def test_fetch_url_saves_body_text_to_nested_path(mock_cwd, page):
    result = await fetch_url("https://example.com", "sub/output.txt")

    path = mock_cwd / "sub" / "output.txt"
    assert path.read_text() == "Hello World"
    assert f"Saved 11 chars to {path}" in result
    assert page.goto.await_args.args == ("https://example.com",)
    page.inner_text.assert_awaited_once_with("body")


@pytest.mark.asyncio
async def test_fetch_url_empty_page_writes_nothing(mock_cwd, page):
    page.inner_text.return_value = "  \n"

    result = await fetch_url("https://example.com", "output.txt")

    assert "No content extracted" in result
    assert not (mock_cwd / "output.txt").exists()


@pytest.mark.asyncio
async def test_fetch_url_navigation_error_propagates(mock_cwd, page):
    page.goto.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await fetch_url("https://example.com/404", "output.txt")

    assert not (mock_cwd / "output.txt").exists()


@pytest.mark.asyncio
async def test_web_search_formats_results(page):
    page.eval_on_selector_all.return_value = [
        {"title": "A", "url": "https://a.com", "snippet": "about a"},
        {"title": "B", "url": "https://b.com", "snippet": "about b"},
    ]

    result = await web_search("hello world", 2)

    assert result == (
        "Title: A\nURL: https://a.com\nSnippet: about a\n\n"
        "Title: B\nURL: https://b.com\nSnippet: about b"
    )
    assert "q=hello+world" in page.goto.await_args.args[0]
    assert "slice(0, 2)" in page.eval_on_selector_all.await_args.args[1]


@pytest.mark.asyncio
async def test_web_search_no_results(page):
    assert await web_search("nothing", 5) == "No results found"


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [None, RuntimeError("boom")])
async def test_browser_page_always_closes_browser(error):
    browser = MagicMock()
    browser.close = AsyncMock()
    browser.new_context = AsyncMock()
    playwright = MagicMock()
    playwright.chromium.launch = AsyncMock(return_value=browser)
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=playwright)
    manager.__aexit__ = AsyncMock(return_value=None)

    with patch("nkd.web.async_playwright", return_value=manager):
        try:
            async with browser_page():
                if error:
                    raise error
        except RuntimeError:
            pass

    playwright.chromium.launch.assert_awaited_once_with(headless=True, channel="chrome")
    browser.close.assert_awaited_once()


@pytest.fixture
def live_page():
    page = MagicMock()
    page.url = "https://example.com/next"
    page.title = AsyncMock(return_value="Example")
    page.goto = AsyncMock()
    page.click = AsyncMock()
    page.fill = AsyncMock()
    page.press = AsyncMock()
    page.wait_for_load_state = AsyncMock()
    page.screenshot = AsyncMock(return_value=b"\x89PNG\r\n\x1a\n")
    page.locator.return_value.aria_snapshot = AsyncMock(return_value="- button Save")

    @asynccontextmanager
    async def fake():
        yield page

    with patch("nkd.web.live_page", fake):
        yield page


@pytest.mark.parametrize("fn", WEB_FNS)
def test_tools_have_valid_schemas(fn):
    assert fn.__doc__
    param_schemas(fn)


@pytest.mark.asyncio
async def test_goto_returns_url_and_title(live_page):
    result = await browser_goto("https://example.com")

    assert result == "https://example.com/next | Example"
    assert live_page.goto.await_args.args == ("https://example.com",)


@pytest.mark.asyncio
async def test_snapshot_saves_full_tree(live_page, tmp_path):
    live_page.locator.return_value.aria_snapshot.return_value = "x" * 25000
    out = tmp_path / "snap.yaml"

    result = await browser_snapshot(str(out))

    assert out.read_text() == "x" * 25000
    assert "Saved 25,000 chars" in result
    live_page.locator.assert_called_once_with("body")


@pytest.mark.asyncio
async def test_click_uses_selector(live_page):
    result = await browser_click('role=button[name="Save"]')

    assert live_page.click.await_args.args == ('role=button[name="Save"]',)
    assert "Clicked" in result


@pytest.mark.asyncio
@pytest.mark.parametrize("submit", [True, False])
async def test_type_fills_and_optionally_submits(live_page, submit):
    await browser_type("#q", "hello", submit)

    assert live_page.fill.await_args.args == ("#q", "hello")
    assert live_page.press.await_count == int(submit)


@pytest.mark.asyncio
async def test_screenshot_returns_png_bytes(live_page):
    assert (await browser_screenshot()).startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_connect_launches_chrome_when_unreachable():
    from playwright.async_api import Error

    pw = MagicMock()
    pw.chromium.connect_over_cdp = AsyncMock(side_effect=[Error("refused"), "browser"])
    with (
        patch("nkd.web.launch_chrome") as launch,
        patch("nkd.web.asyncio.sleep", AsyncMock()),
    ):
        assert await web.connect(pw) == "browser"

    launch.assert_called_once()


@pytest.mark.asyncio
async def test_connect_skips_launch_when_reachable():
    pw = MagicMock()
    pw.chromium.connect_over_cdp = AsyncMock(return_value="browser")
    with patch("nkd.web.launch_chrome") as launch:
        assert await web.connect(pw) == "browser"

    launch.assert_not_called()
