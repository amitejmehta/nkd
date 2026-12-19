import asyncio
import logging
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from urllib.parse import quote_plus

from playwright.async_api import (
    Browser,
    Page,
    Playwright,
    async_playwright,
)
from playwright.async_api import (
    Error as PlaywrightError,
)

from . import ctx
from .tools import resolve

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


@asynccontextmanager
async def browser_page():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, channel="chrome")
        try:
            context = await browser.new_context(user_agent=USER_AGENT)
            yield await context.new_page()
        finally:
            await browser.close()


async def web_search(query: str, max_results: int) -> str:
    """Search the web and return results.

    Args:
        query: Search query string
        max_results: Maximum number of results to return (use 5 unless more are needed)

    Returns:
        Formatted string with titles, URLs, and snippets
    """
    logger.info(f"? {query}")
    async with browser_page() as page:
        await page.goto(f"https://duckduckgo.com/?q={quote_plus(query)}&ia=web")
        await page.wait_for_selector("article", timeout=10000)
        results = await page.eval_on_selector_all(
            "article",
            """els => els.slice(0, %d).map(el => {
                const a = el.querySelector('a[data-testid="result-title-a"]');
                const snippet = el.querySelector('div[data-result="snippet"]');
                return {
                    title: a?.innerText || '',
                    url: a?.href || '',
                    snippet: snippet?.innerText || ''
                };
            }).filter(r => r.url)"""
            % max_results,
        )

    if not results:
        return "No results found"

    output = "\n\n".join(
        f"Title: {r['title']}\nURL: {r['url']}\nSnippet: {r['snippet']}"
        for r in results
    )
    logger.info("\n".join(f"  {r['title']}\n  {r['url']}" for r in results))
    return output


def save_text(text: str, save_path: str) -> str:
    file_path = resolve(save_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(text, encoding="utf-8")
    logger.info(f"  Saved {len(text):,} chars to {file_path}")
    return f"Saved {len(text):,} chars to {file_path}. For long files (>25k), search for keywords."


async def web_fetch(url: str, save_path: str) -> str:
    """Fetch a webpage and save its visible text.

    Args:
        url: The URL to fetch
        save_path: Path where the page text should be saved.
            Required (not optional) to avoid loading potentially huge page content
            directly into the LLM context window.

    Returns:
        Success message with character count and path, or error message.
    """
    logger.info(f"↓ {url}")
    async with browser_page() as page:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(1500)
        text = await page.inner_text("body")

    if not text.strip():
        return f"Error fetching '{url}': No content extracted"

    return save_text(text, save_path)


TIMEOUT_MS = 10000


def launch_chrome() -> None:
    profile, executable, port = ctx.browser.get()
    subprocess.Popen(
        [
            executable,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


async def connect(pw: Playwright) -> Browser:
    cdp_url = f"http://localhost:{ctx.browser.get().port}"
    try:
        return await pw.chromium.connect_over_cdp(cdp_url)
    except PlaywrightError:
        launch_chrome()
    for _ in range(19):
        await asyncio.sleep(0.5)
        with suppress(PlaywrightError):
            return await pw.chromium.connect_over_cdp(cdp_url)
    return await pw.chromium.connect_over_cdp(cdp_url)


@asynccontextmanager
async def live_page() -> AsyncIterator[Page]:
    async with async_playwright() as pw:
        context = (await connect(pw)).contexts[0]
        yield context.pages[-1] if context.pages else await context.new_page()


async def browser_tabs() -> str:
    """List open browser tabs with stable Chrome IDs, titles, and URLs.
    Call one at a time, never in parallel with other browser tools."""
    async with async_playwright() as pw:
        browser = await connect(pw)
        session = await browser.new_browser_cdp_session()
        targets = await session.send("Target.getTargets")
    return (
        "\n\n".join(
            f"ID: {tab['targetId']}\nTitle: {tab['title']}\nURL: {tab['url']}"
            for tab in targets["targetInfos"]
            if tab["type"] == "page"
        )
        or "No open tabs"
    )


async def browser_goto(url: str) -> str:
    """Open a URL in the shared browser. Logins persist between sessions.
    Returns the final URL and page title.
    Call one at a time, never in parallel with other browser tools."""
    logger.info(f"→ {url}")
    async with live_page() as page:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        return f"{page.url} | {await page.title()}"


async def browser_snapshot(save_path: str) -> str:
    """Save the current page as an accessibility tree (roles and names, YAML).
    Use it to find selectors such as role=button[name="Save"] before clicking.
    Call one at a time, never in parallel with other browser tools.

    Args:
        save_path: Path where the tree should be saved. Required to avoid loading
            potentially huge trees directly into the LLM context window.

    Returns:
        Success message with character count and path.
    """
    async with live_page() as page:
        logger.info(f"◎ {page.url}")
        tree = await page.locator("body").aria_snapshot()
    return save_text(tree, save_path)


async def browser_click(selector: str) -> str:
    """Click an element using a Playwright selector, e.g. role=button[name="Save"],
    text=Sign in, or a CSS selector. Returns the page URL after the click.
    Call one at a time, never in parallel with other browser tools."""
    logger.info(f"click {selector}")
    async with live_page() as page:
        await page.click(selector, timeout=TIMEOUT_MS)
        await page.wait_for_load_state("domcontentloaded")
        return f"Clicked {selector}. Now at {page.url}"


async def browser_type(selector: str, text: str, submit: bool) -> str:
    """Fill an input found by a Playwright selector with text, replacing its contents.
    If submit is true, press Enter afterwards.
    Call one at a time, never in parallel with other browser tools."""
    logger.info(f"type {selector}")
    async with live_page() as page:
        await page.fill(selector, text, timeout=TIMEOUT_MS)
        if submit:
            await page.press(selector, "Enter", timeout=TIMEOUT_MS)
            await page.wait_for_load_state("domcontentloaded")
        return f"Typed into {selector}. Now at {page.url}"


async def browser_screenshot() -> bytes:
    """Take a PNG screenshot of the current page viewport. Prefer browser_snapshot
    unless layout or images matter.
    Call one at a time, never in parallel with other browser tools."""
    async with live_page() as page:
        logger.info(f"▣ {page.url}")
        return await page.screenshot(type="png")


SEARCH_FNS = (web_search, web_fetch)
BROWSER_FNS = (
    browser_tabs,
    browser_goto,
    browser_snapshot,
    browser_click,
    browser_type,
    browser_screenshot,
)
