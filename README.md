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

- **Built for production:** tracing works out of the box.
  - Each `agent()` call emits an `invoke_agent` span, with an `execute_tool` span inside it for every tool call.
  - Spans follow the OpenTelemetry GenAI conventions, so any OpenTelemetry backend can read them.
  - LLM call spans are left to your provider's auto-instrumentation.
- **Zero abstraction, yet fully type safe:**
  - The loop: call the LLM, run any tool calls, repeat until there are none.
  - Same params as the SDK: `**kwargs` is `Unpack[...]` of the SDK's own params `TypedDict` ([signature](https://github.com/amitejmehta/nkd/blob/main/nkd/anthropic.py#L124-L128)), so `agent()` takes exactly what `messages.create` takes.
  - Tools: plain async functions, run in parallel via `asyncio.gather()`. Pass context or dependencies via `contextvars` (inherited from the caller) or instance attributes (pass bound methods as tools).
  - History: the `messages` list you pass in (`input` for OpenAI), mutated in place. Both appends happen after the tools finish, so an interrupt **never** leaves an orphaned `tool_use`.
  - Follow-up: append your new message to `messages` and call `agent()` again.
- **Easy to use:** tool schemas are built for you.
  - They come from each function's type hints and docstring. `tool_schema(func)` is the same helper, if you want it directly.
  - Supported types: `str`, `int`, `float`, `bool` and `Literal[...]`, which also constrains generation to its choices.
  - Schemas are always `strict` with every param `required`, so defaults raise.
  - This is optional: pass the SDK's own `tools=` to override it.

## The CLI

```bash
curl -fsSL https://raw.githubusercontent.com/amitejmehta/nkd/main/install.sh | bash
```

> Works on Mac and Linux. On Windows, run `wsl --install` once, then run the command above inside the WSL terminal (Windows 11 needed for the browser window).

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

`search` and `browser` need the `[web]` extra (Playwright + Chrome); without it the call returns an error. The browser is shared, so logins persist. It opens on `localhost:9333` (profile in `~/.claude/nkd/chrome`); any local process can control it, and it holds your logins.

### Keys

The CLI has its own input handler, `tty.py`, so it needs no library like `prompt_toolkit`. It is async and works in raw terminal mode. It only writes at the end of the line and never moves the cursor. Every key is bound by the consumer, so shortcuts are fully custom.

| Key | Action |
| --- | --- |
| `enter` | send |
| `ctrl+c` | quit |
| `esc` | clear buffer / interrupt |
| `tab` | cycle model |
| `shift+tab` | cycle mode |

`backspace` / `option+backspace` are unbound on purpose: fixing typos slows me down, and the LLM reads typos fine.

### Config

The system prompt is `~/.claude/CLAUDE.md` + `./CLAUDE.md`.

Every message gets this prefix: `CWD: <cwd> Mode: <mode>. <start phrase> <message>`

- `<mode>`: the current label from `NKD_MODES`. A plain string is enough to change behavior; no code restricts the model's tools.
- `<start phrase>`: `NKD_START_PHRASE`. It is repeated every message, so it steers the model consistently, even over long contexts.

Env vars come from the shell or `~/.claude/nkd/.env` (shell values win).

| Var | Default |
| --- | --- |
| `NKD_PROVIDER` | `anthropic` |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` | |
| `NKD_MODES` | `Act,Plan,Socratic` |
| `NKD_START_PHRASE` | `Be brief and exacting.` |
| `NKD_LOG_LEVEL` | `20` |
| `NKD_CHROME` | `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` |
| `NKD_CDP_PORT` | `9333` |

### Deprecated

Over time I've removed more than I've added. The biggest group is **context management**: four complex features (the first four rows of the table below) that two habits replaced.

1. Kill sessions early and often. The artifact being edited (code, or the doc when writing) already holds most of the state, and short contexts keep the model sharp.
2. A task file for everything else, via one rule in my global `CLAUDE.md`:

   ```text
   Keep ~/Desktop/scratch/tasks/<slug>.md so a fresh session can
   resume without losing anything the code, git, or docs don't already hold:
   decisions and why, rejected options, hard-won facts, next step. Append one
   line at a time with `echo '- ...' >> file`, chained with `&&` onto a bash
   command you're already running. Never make a separate call. Never log what
   the repo already shows.
   ```

   An added benefit: the model can `ls` the task dir and read the short summaries to see what I've been working on. It often does this on its own, so a new session picks up where the last one stopped.

| Removed | Why |
| --- | --- |
| cache warming (re-warmed Anthropic's 5 min cache) | sessions are short, so a cold cache costs little |
| saved history | it lets sessions run far longer than needed, and the repo already holds the state |
| subagents (tool or headless) | one agent can parallelize across repos with a single `bash` command |
| auto-compact (summarize history past a token limit) | if I kill sessions early, it isn't needed, and the task file is the fallback |
| edit approval | clicking "yes" forever isn't oversight |
| `grep` / `glob` tools | `bash` chains `rg`, `find`, `ls`, so one turn replaces several |
| docker sandbox | rarely used, too many OS-level deps |
| thinking toggle | newer Claude models reject `disabled`, and think judiciously anyway |
