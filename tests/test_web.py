import asyncio
from contextlib import asynccontextmanager
from contextvars import Context
from dataclasses import FrozenInstanceError
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nkd import ctx, web
from nkd.utils import param_schemas
from nkd.web import (
    WEB_FNS,
    browser_click,
    browser_goto,
    browser_page,
    browser_screenshot,
    browser_snapshot,
    browser_tabs,
    browser_type,
    web_fetch,
    web_search,
)


@pytest.fixture
def browser_config(tmp_path):
    config = ctx.BrowserConfig(tmp_path / "chrome", "/custom/chrome", 9444)
    token = ctx.browser.set(config)
    yield config
    ctx.browser.reset(token)


@pytest.fixture
def mock_cwd(tmp_path):
    with patch("nkd.ctx.cwd") as mock:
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
async def test_web_fetch_saves_body_text_to_nested_path(mock_cwd, page):
    result = await web_fetch("https://example.com", "sub/output.txt")

    path = mock_cwd / "sub" / "output.txt"
    assert path.read_text() == "Hello World"
    assert f"Saved 11 chars to {path}" in result
    assert page.goto.await_args.args == ("https://example.com",)
    page.inner_text.assert_awaited_once_with("body")


@pytest.mark.asyncio
async def test_web_fetch_empty_page_writes_nothing(mock_cwd, page):
    page.inner_text.return_value = "  \n"

    result = await web_fetch("https://example.com", "output.txt")

    assert "No content extracted" in result
    assert not (mock_cwd / "output.txt").exists()


@pytest.mark.asyncio
async def test_web_fetch_navigation_error_propagates(mock_cwd, page):
    page.goto.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await web_fetch("https://example.com/404", "output.txt")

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
    async def fake(tab_id):
        yield page

    with (
        patch("nkd.web.live_page", fake),
        patch("nkd.web.target_id", AsyncMock(return_value="tab-a")),
    ):
        yield page


@pytest.mark.parametrize("fn", WEB_FNS)
def test_tools_have_valid_schemas(fn):
    assert fn.__doc__
    param_schemas(fn)


@pytest.mark.asyncio
async def test_goto_returns_url_and_title(live_page):
    result = await browser_goto("tab-a", "https://example.com")

    assert result == "tab-a | https://example.com/next | Example"
    assert live_page.goto.await_args.args == ("https://example.com",)


@pytest.mark.asyncio
async def test_snapshot_saves_full_tree(live_page, tmp_path):
    live_page.locator.return_value.aria_snapshot.return_value = "x" * 25000
    out = tmp_path / "snap.yaml"

    result = await browser_snapshot("tab-a", str(out))

    assert out.read_text() == "x" * 25000
    assert "Saved 25,000 chars" in result
    live_page.locator.assert_called_once_with("body")


@pytest.mark.asyncio
async def test_click_uses_selector(live_page):
    result = await browser_click("tab-a", 'role=button[name="Save"]')

    assert live_page.click.await_args.args == ('role=button[name="Save"]',)
    assert "Clicked" in result


@pytest.mark.asyncio
@pytest.mark.parametrize("submit", [True, False])
async def test_type_fills_and_optionally_submits(live_page, submit):
    await browser_type("tab-a", "#q", "hello", submit)

    assert live_page.fill.await_args.args == ("#q", "hello")
    assert live_page.press.await_count == int(submit)


@pytest.mark.asyncio
async def test_screenshot_returns_png_bytes(live_page):
    assert (await browser_screenshot("tab-a")).startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_connect_launches_chrome_when_unreachable(browser_config):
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
async def test_connect_skips_launch_when_reachable(browser_config):
    pw = MagicMock()
    pw.chromium.connect_over_cdp = AsyncMock(return_value="browser")
    with patch("nkd.web.launch_chrome") as launch:
        assert await web.connect(pw) == "browser"

    launch.assert_not_called()

    pw.chromium.connect_over_cdp.assert_awaited_once_with("http://localhost:9444")


def test_launch_uses_context_settings(browser_config):
    with patch("nkd.web.subprocess.Popen") as launch:
        web.launch_chrome()
    assert launch.call_args.args[0] == [
        browser_config.executable,
        "--remote-debugging-port=9444",
        f"--user-data-dir={browser_config.profile}",
        "--no-first-run",
    ]


def test_browser_config_is_frozen(browser_config):
    with pytest.raises(FrozenInstanceError):
        browser_config.port = 9555


def test_browser_context_has_no_default():
    with pytest.raises(LookupError):
        Context().run(ctx.browser.get)


async def test_browser_context_isolated_between_tasks(tmp_path):
    configs = [
        ctx.BrowserConfig(tmp_path / "one", "/chrome/one", 9444),
        ctx.BrowserConfig(tmp_path / "two", "/chrome/two", 9555),
    ]

    async def connect_with(config):
        token = ctx.browser.set(config)
        try:
            await asyncio.sleep(0)
            pw = MagicMock()
            pw.chromium.connect_over_cdp = AsyncMock()
            await web.connect(pw)
            pw.chromium.connect_over_cdp.assert_awaited_once_with(
                f"http://localhost:{config.port}"
            )
        finally:
            ctx.browser.reset(token)

    await asyncio.gather(*(connect_with(config) for config in configs))


@pytest.fixture
def tabs_connection():
    session = MagicMock()
    session.send = AsyncMock()
    session.detach = AsyncMock()
    browser = MagicMock()
    browser.new_browser_cdp_session = AsyncMock(return_value=session)
    browser.close = AsyncMock()
    pw = MagicMock()
    manager = MagicMock()
    manager.__aenter__ = AsyncMock(return_value=pw)
    manager.__aexit__ = AsyncMock(return_value=None)
    with (
        patch("nkd.web.async_playwright", return_value=manager),
        patch("nkd.web.connect", AsyncMock(return_value=browser)) as connect,
    ):
        yield pw, browser, session, connect, manager


async def test_browser_tabs_lists_stable_ids_titles_and_urls(tabs_connection):
    pw, browser, session, connect, manager = tabs_connection
    session.send.return_value = {
        "targetInfos": [
            {
                "targetId": "tab-a",
                "type": "page",
                "title": "First",
                "url": "https://example.com/first",
            },
            {
                "targetId": "worker-a",
                "type": "service_worker",
                "title": "Worker",
                "url": "https://example.com/worker.js",
            },
            {
                "targetId": "tab-b",
                "type": "page",
                "title": "Second",
                "url": "https://example.com/second",
            },
        ]
    }

    assert await browser_tabs() == (
        "ID: tab-a\nTitle: First\nURL: https://example.com/first\n\n"
        "ID: tab-b\nTitle: Second\nURL: https://example.com/second"
    )
    connect.assert_awaited_once_with(pw)
    session.send.assert_awaited_once_with("Target.getTargets")
    browser.close.assert_not_awaited()
    manager.__aexit__.assert_awaited_once()


async def test_browser_tabs_reports_no_tabs(tabs_connection):
    pw, browser, session, connect, manager = tabs_connection
    session.send.return_value = {"targetInfos": []}
    assert await browser_tabs() == "No open tabs"


async def test_browser_tabs_keeps_distinct_ids_for_matching_urls(tabs_connection):
    pw, browser, session, connect, manager = tabs_connection
    session.send.return_value = {
        "targetInfos": [
            {"targetId": target_id, "type": "page", "title": "", "url": "about:blank"}
            for target_id in ("tab-a", "tab-b")
        ]
    }
    result = await browser_tabs()
    assert "ID: tab-a" in result
    assert "ID: tab-b" in result
    assert result.count("URL: about:blank") == 2


async def test_browser_tabs_disconnects_on_error(tabs_connection):
    pw, browser, session, connect, manager = tabs_connection
    session.send.side_effect = RuntimeError("closed")
    with pytest.raises(RuntimeError, match="closed"):
        await browser_tabs()
    manager.__aexit__.assert_awaited_once()
    browser.close.assert_not_awaited()


@pytest.fixture
def live_context(tabs_connection):
    pw, browser, *_ = tabs_connection
    pages = [MagicMock(), MagicMock()]
    context = MagicMock()
    context.pages = pages
    context.new_page = AsyncMock(return_value="new-page")
    browser.contexts = [context]
    ids = {id(pages[0]): "tab-a", id(pages[1]): "tab-b"}
    with patch(
        "nkd.web.target_id", AsyncMock(side_effect=lambda _, page: ids[id(page)])
    ):
        yield pages


@pytest.mark.asyncio
async def test_live_page_selects_tab_by_id(live_context):
    async with web.live_page("tab-b") as page:
        assert page is live_context[1]


@pytest.mark.asyncio
async def test_live_page_opens_new_tab_when_id_empty(live_context):
    async with web.live_page("") as page:
        assert page == "new-page"


@pytest.mark.asyncio
async def test_live_page_rejects_unknown_tab(live_context):
    with pytest.raises(ValueError, match="browser_tabs"):
        async with web.live_page("nope"):
            pass


async def test_browser_tabs_detaches_session(tabs_connection):
    pw, browser, session, connect, manager = tabs_connection
    session.send.return_value = {"targetInfos": []}
    await browser_tabs()
    session.detach.assert_awaited_once()


async def test_browser_tabs_detaches_session_on_error(tabs_connection):
    pw, browser, session, connect, manager = tabs_connection
    session.send.side_effect = RuntimeError("closed")
    with pytest.raises(RuntimeError):
        await browser_tabs()
    session.detach.assert_awaited_once()
