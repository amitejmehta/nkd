# nkd ("naked agents")

When you strip them down, AI agents are just LLMs running in loops with tools.

`nkd` is two things:

1. **A zero-abstraction async Python agent framework** for Anthropic and OpenAI. Full type safety and direct control of SDK primitives, zero overhead.
2. **A Python terminal coding assistant** built on it. I build production agents daily but used Claude Code as a black box. Building my own made me a producer, not a consumer: every interaction is a first-principles lesson in how agents work. It's now my primary workflow, fully shaped to how I think, and owning it lets me drop outdated habits like approving every edit.

## The framework

```bash
pip install nkd
```

- thin wrapper: `agent()` is just the basic loop: call the LLM; tool calls? run them, add results, repeat; none? return the text.
- full type safety: `agent(**kwargs)` is typed as `Unpack[...]` of the provider SDK's own params `TypedDict` (e.g. Anthropic's `MessageCreateParamsNonStreaming`).
- concurrency: tools in a turn run in parallel via `asyncio.gather()`. Tool context / deps just work via `contextvars`.
- tool schemas: `tool_schema(func)` builds them from type hints and the docstring. Supports `str`, `int`, `float`, `bool`, `Literal[...]` (which also constrains generation to its choices).
  - schemas are always `strict`, every param `required`, so defaults raise. Need more? Pass the SDK's own `tools=`.
- history: `messages` / `input` is mutated in place, atomically, after each full turn, so an interrupt never leaves an orphaned `tool_use`.
- tracing: two OTel spans per GenAI semconv, `invoke_agent` and `execute_tool`. LLM calls are left to provider auto-instrumentation.

## The CLI

```bash
curl -fsSL https://raw.githubusercontent.com/amitejmehta/nkd/main/install.sh | bash
```

Over time I've removed more than I've added. What remains:

- autonomy: full by default.
- tools:
  - `bash`
  - `read_file` (text, images, PDF)
  - `enable_tools(group)`: groups are off by default to keep every request small. The model calls it to add one (breaks the prompt cache once).
    - `edit`: `write_file` · `edit_file` (for occasional colored diff)
    - `search`: `web_search` (DuckDuckGo) · `web_fetch` (saves page text to a path)
    - `browser`: `browser_tabs` (lists tab IDs, titles, and URLs)
      `browser_goto` · `browser_click` · `browser_type` (shared browser; logins persist)
      `browser_snapshot` (saves an accessibility tree to a path) · `browser_screenshot` (returns a PNG)
    - `search` and `browser` need the `[web]` extra (Playwright + Chrome); without it the call returns an error.
- input: `tty.py`, an async, tail-only raw-terminal handler (no cursor movement); every key is bound by the consumer.
- keys: `enter` send · `ctrl+c` quit · `esc` clear buffer / interrupt · `tab` cycle model · `shift+tab` cycle mode
  - `backspace` / `option+backspace` unbound on purpose: I type faster, and the LLM reads typos fine.
- prefix: every message is sent as `CWD: <cwd> Mode: <mode>. <start phrase> <message>`.
  - mode: a label from `NKD_MODES` (default `Act,Plan,Socratic`); enough to shift behavior.
  - start phrase: `NKD_START_PHRASE` (default `Be brief and exacting.`); steers reliably over long contexts.
- system prompt: `~/.claude/CLAUDE.md` + `./CLAUDE.md`.
- config: env vars from the shell or `~/.claude/nkd/.env` (shell values win)
  - provider: `NKD_PROVIDER` (`anthropic` or `openai`, default `anthropic`) and its key (`ANTHROPIC_API_KEY` or `OPENAI_API_KEY`)
  - other: `NKD_LOG_LEVEL` (default `20`), `NKD_MODES`, `NKD_START_PHRASE`
  - browser: `NKD_CHROME` (Chrome executable; default `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`) · `NKD_CDP_PORT` (debug port; default `9333`). Profile: `~/.claude/nkd/chrome`.

What I've deprecated, and why:

- edit approval: clicking "yes" forever isn't oversight.
- `grep`/`glob` tools: `bash` chains `rg`, `find`, `ls`, so one turn replaces several.
- docker sandbox: rarely used, too many OS-level deps.
- thinking toggle: newer Claude models reject `disabled`, and think judiciously anyway.
- context management, all replaced by short sessions (below):
  - cache warming (re-warmed Anthropic's 5 min cache each turn)
  - saved history
  - subagents (tool or headless)
  - auto-compact (Haiku summarized history past a token limit)

What replaced them: kill sessions early and often. The artifact being edited (code, or the doc when writing) already holds most of the state. Anything else worth keeping (research, decisions) gets written down outside the session. Contexts stay small, so cache misses are cheap and the model stays sharp.
