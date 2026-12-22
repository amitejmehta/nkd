# nkd ("naked agents")

When you strip them down, AI agents are just LLMs running in loops with tools.

`nkd` is two things:

1. **A zero-abstraction async agent framework** for Anthropic and OpenAI. Direct control of SDK primitives, zero overhead.
2. **A terminal coding assistant** built on it. I build production agents daily but used Claude Code as a black box. Building my own made me a producer, not a consumer: every interaction is a first-principles lesson in how agents work. It's now my primary workflow, fully shaped to how I think, and owning it lets me drop outdated habits like approving every edit.

## The Framework

```bash
pip install nkd
```

```python
from anthropic import AsyncAnthropic

from nkd.anthropic import agent


async def read_file(path: str) -> str:
    """Read a text file."""
    with open(path) as f:
        return f.read()


text = await agent(
    AsyncAnthropic(),
    [read_file],  # tools: plain async functions
    model="claude-sonnet-4-5",  # SDK params from here on
    max_tokens=1024,
    messages=[{"role": "user", "content": "Summarize README.md"}],
)
```

You can read the real thing, the whole loop is only 30 lines: [`nkd/anthropic.py`](https://github.com/amitejmehta/nkd/blob/main/nkd/anthropic.py#L124-L153). Otherwise, here are some highlights:

- **Built for production:** each `agent()` call emits an `invoke_agent` span, with an `execute_tool` span inside it for every tool call (OTel GenAI semconv). LLM calls are left to your provider's auto-instrumentation.
- **Zero abstraction, yet fully type safe:**
  - It's just the basic loop: call the LLM, run any tool calls, repeat until there are none.
  - `**kwargs` is `Unpack[...]` of the SDK's own params `TypedDict` ([signature](https://github.com/amitejmehta/nkd/blob/main/nkd/anthropic.py#L124-L128)), so `agent()` takes exactly what `messages.create` takes.
  - Tools are plain async functions, run in parallel via `asyncio.gather()`. Deps just work, via `contextvars` (inherited from the caller's context) or instance attributes (pass bound methods as tools).
  - History is just the `messages` list you pass in (`input` for OpenAI), mutated in place. Both appends happen after the tools finish, so updates are atomic: an interrupt never leaves an orphaned `tool_use`, and a follow-up is `messages.append(...)` and another `agent()` call.
- **Easy to use:** tool schemas are built for you from each function's type hints and docstring (`tool_schema(func)` is the same helper, if you want it directly). It supports `str`, `int`, `float`, `bool` and `Literal[...]`, which also constrains generation to its choices. Schemas are always `strict` with every param `required`, so defaults raise. This is optional: pass the SDK's own `tools=` to override it.

## The CLI

```bash
curl -fsSL https://raw.githubusercontent.com/amitejmehta/nkd/main/install.sh | bash
```

### Tools

Groups are off by default to keep every request small. The model calls `enable_tools(group)` to add one (breaks the prompt cache once).

| Group | Tools |
| --- | --- |
| always on | `bash` · `read_file` (text, images, PDF) · `enable_tools` |
| `edit` | `write_file` · `edit_file` (for occasional colored diff) |
| `search` | `web_search` (DuckDuckGo) · `web_fetch` (saves page text to a path) |
| `browser` | `browser_tabs` (tab IDs, titles, URLs) |
| | `browser_goto` · `browser_click` · `browser_type` |
| | `browser_snapshot` (saves accessibility tree to a path) |
| | `browser_screenshot` (returns a PNG) |

`search` and `browser` need the `[web]` extra (Playwright + Chrome); without it the call returns an error. The browser is shared, so logins persist.

### Keys

The CLI ships its own native input handler, `tty.py`: async, tail-only raw terminal (no cursor movement), with custom shortcuts, so no third-party library like `prompt_toolkit`. Every key is bound by the consumer.

| Key | Action |
| --- | --- |
| `enter` | send |
| `ctrl+c` | quit |
| `esc` | clear buffer / interrupt |
| `tab` | cycle model |
| `shift+tab` | cycle mode |
| `backspace` / `option+backspace` | unbound on purpose: I type faster, and the LLM reads typos fine |

### Config

The system prompt is `~/.claude/CLAUDE.md` + `./CLAUDE.md`.

Every message gets this prefix: `CWD: <cwd> Mode: <mode>. <start phrase> <message>`

- `<mode>`: the current label from `NKD_MODES`. A plain string is enough to change behavior; no code restricts the model's tools.
- `<start phrase>`: `NKD_START_PHRASE`. It is repeated every message, so it steers the model consistently, even over long contexts.

Env vars come from the shell or `~/.claude/nkd/.env` (shell values win).

| Var | Default | Purpose |
| --- | --- | --- |
| `NKD_PROVIDER` | `anthropic` | `anthropic` or `openai` |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | | key for the provider |
| `NKD_MODES` | `Act,Plan,Socratic` | mode labels |
| `NKD_START_PHRASE` | `Be brief and exacting.` | prefix phrase |
| `NKD_LOG_LEVEL` | `20` | log level |
| `NKD_CHROME` | `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` | Chrome executable |
| `NKD_CDP_PORT` | `9333` | Chrome debug port (profile: `~/.claude/nkd/chrome`) |

### Deprecated

Over time I've removed more than I've added.

| Removed | Why |
| --- | --- |
| edit approval | clicking "yes" forever isn't oversight |
| `grep` / `glob` tools | `bash` chains `rg`, `find`, `ls`, so one turn replaces several |
| docker sandbox | rarely used, too many OS-level deps |
| thinking toggle | newer Claude models reject `disabled`, and think judiciously anyway |
| cache warming (re-warmed Anthropic's 5 min cache each turn) | short sessions (below) |
| saved history | short sessions (below) |
| subagents (tool or headless) | short sessions (below) |
| auto-compact (Haiku summarized history past a token limit) | short sessions (below) |

What replaced context management:

1. Kill sessions early and often. The artifact being edited (code, or the doc when writing) already holds most of the state.
2. A task file for everything else, via one rule in my global `CLAUDE.md`:

```text
Keep /Users/amitej/Desktop/scratch/tasks/<slug>.md so a fresh session can
resume without losing anything the code, git, or docs don't already hold:
decisions and why, rejected options, hard-won facts, next step. Append one
line at a time with `echo '- ...' >> file`, chained with `&&` onto a bash
command you're already running. Never make a separate call. Never log what
the repo already shows.
```

Contexts stay small, so cache misses are cheap and the model stays sharp.
