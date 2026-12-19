import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nkd import cli as cli_module
from nkd import ctx
from nkd.cli import PROVIDERS, AgentCLI
from nkd.tools import bash, edit_file, read_file, write_file
from nkd.tty import TUI

ESC = "\x1b"

FNS = [read_file, bash]
MODELS = PROVIDERS["anthropic"]["models"]


@contextmanager
def fake_llm(provider="anthropic", **kwargs):
    mock = AsyncMock(**kwargs)
    with patch.object(cli_module.PROVIDERS[provider]["module"], "agent", mock):
        yield mock


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    for name in ("NKD_MODES", "NKD_START_PHRASE", "NKD_PROVIDER"):
        monkeypatch.delenv(name, raising=False)


async def forever(*args) -> None:
    await asyncio.Event().wait()


@pytest.fixture
def cli() -> AgentCLI:
    cli = AgentCLI()
    cli.tui.draw = MagicMock()
    cli.tui.write = MagicMock()
    cli.tui.input_loop = AsyncMock(side_effect=forever)
    return cli


@pytest.fixture
def tui(cli: AgentCLI) -> TUI:
    return cli.tui


async def run_until_idle(cli: AgentCLI, delay: float = 0.05) -> None:
    task = asyncio.create_task(cli.run())
    await asyncio.sleep(delay)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


class TestInit:
    def test_defaults(self, cli: AgentCLI):
        assert cli.kwargs["model"] == MODELS[0]
        assert cli.kwargs["thinking"] == {
            "type": "adaptive",
            "display": "summarized",
        }
        assert cli.kwargs["max_tokens"] == 20000
        assert cli.msgs == []
        assert cli.turn is None

    def test_browser_settings(self, cli, tmp_path, monkeypatch):
        assert ctx.browser.get().profile == tmp_path / ".claude" / "nkd" / "chrome"
        monkeypatch.setenv("NKD_CHROME", "/custom/chrome")
        monkeypatch.setenv("NKD_CDP_PORT", "9555")
        AgentCLI()
        assert ctx.browser.get().executable == "/custom/chrome"
        assert ctx.browser.get().port == 9555

    def test_env_overrides(self, tui, monkeypatch):
        monkeypatch.setenv("NKD_MODES", "A,B")
        monkeypatch.setenv("NKD_START_PHRASE", "hey")
        c = AgentCLI()
        assert (c.modes, c.mode, c.start_phrase) == (
            ["A", "B"],
            "A",
            "hey",
        )

    def test_no_system_without_claude_md(self, cli: AgentCLI):
        assert "system" not in cli.kwargs

    def test_system_from_claude_md(self, tui, tmp_path):
        (tmp_path / "CLAUDE.md").write_text("system prompt")
        assert "system prompt" in AgentCLI().kwargs["system"]


class TestOpenAI:
    @pytest.fixture
    def oa(self, tui, monkeypatch) -> AgentCLI:
        monkeypatch.setenv("NKD_PROVIDER", "openai")
        return AgentCLI()

    def test_defaults(self, oa: AgentCLI):
        models = PROVIDERS["openai"]["models"]
        assert oa.kwargs["model"] == models[0]
        assert oa.kwargs["input"] is oa.msgs
        assert oa.kwargs["max_output_tokens"] == 20000
        assert oa.kwargs["reasoning"] == {"summary": "auto"}
        assert "messages" not in oa.kwargs

    def test_system_is_instructions(self, tui, tmp_path, monkeypatch):
        monkeypatch.setenv("NKD_PROVIDER", "openai")
        (tmp_path / "CLAUDE.md").write_text("system prompt")
        c = AgentCLI()
        assert "system prompt" in c.kwargs["instructions"]
        assert "system" not in c.kwargs

    def test_tab_cycles_openai_models(self, oa: AgentCLI):
        models = PROVIDERS["openai"]["models"]
        oa.on_key("\t")
        assert oa.kwargs["model"] == models[1]

    def test_label(self, oa: AgentCLI):
        assert oa.label() == "act|sol|0 "
        oa.on_key("\t")
        assert oa.label() == "act|astra|0 "

    async def test_runs_openai_agent(self, oa: AgentCLI):
        oa.tui.draw = MagicMock()
        oa.tui.write = MagicMock()
        oa.tui.input_loop = AsyncMock(side_effect=forever)
        with fake_llm("openai") as llm:
            oa.q.put_nowait("hi")
            await run_until_idle(oa)
        assert llm.call_args.kwargs["input"] is oa.msgs
        assert oa.msgs[0]["content"].endswith("hi")


class TestSystemPrompt:
    def test_global_then_local(self, tui, tmp_path):
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "CLAUDE.md").write_text("global")
        (tmp_path / "CLAUDE.md").write_text("local")
        assert AgentCLI().kwargs["system"] == "global\n\nlocal"

    def test_empty_files_give_none(self, tui, tmp_path):
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "CLAUDE.md").write_text("")
        (tmp_path / "CLAUDE.md").write_text("  \n")
        assert "system" not in AgentCLI().kwargs


class TestRun:
    async def test_prepends_cwd_mode_and_phrase(self, cli: AgentCLI, tmp_path):
        cli.on_key(ESC + "[Z")
        with fake_llm() as llm:
            cli.q.put_nowait("hello")
            await run_until_idle(cli)
        assert cli.msgs == [
            {
                "role": "user",
                "content": f"CWD: {tmp_path} Mode: Plan. {cli.start_phrase} hello",
            }
        ]
        kwargs = llm.call_args.kwargs
        assert llm.call_args.args == (cli.client,)
        assert kwargs["messages"] is cli.msgs
        assert kwargs["fns"] == cli.fns
        assert kwargs["model"] == MODELS[0]

    async def test_batches_queued_submissions(self, cli: AgentCLI):
        with fake_llm() as llm:
            cli.q.put_nowait("a")
            cli.q.put_nowait("b")
            await run_until_idle(cli)
        llm.assert_called_once()
        assert cli.msgs[0]["content"].endswith("a\nb")
        cli.tui.write.assert_called_once()
        assert "a\nb" in cli.tui.write.call_args.args[0]

    async def test_survives_cancelled_turn(self, cli: AgentCLI):
        calls = 0

        async def fake(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise asyncio.CancelledError

        with fake_llm(side_effect=fake):
            cli.q.put_nowait("first")
            task = asyncio.create_task(cli.run())
            await asyncio.sleep(0.02)
            cli.q.put_nowait("second")
            await asyncio.sleep(0.02)
            task.cancel()
        assert calls == 2

    async def test_quit_during_busy_turn_exits(self, cli: AgentCLI, tui: TUI):
        async def slow(*args, **kwargs):
            await asyncio.sleep(10)

        async def quit_soon(on_key):
            await asyncio.sleep(0.02)
            raise EOFError

        tui.input_loop = quit_soon
        cli.q.put_nowait("go")
        with fake_llm(side_effect=slow):
            with pytest.raises(ExceptionGroup) as e:
                await asyncio.wait_for(cli.run(), 1)
        assert e.group_contains(EOFError)

    async def test_logs_error_and_continues(self, cli: AgentCLI, caplog):
        with fake_llm(side_effect=[RuntimeError("boom"), None]) as fake:
            cli.q.put_nowait("first")
            task = asyncio.create_task(cli.run())
            await asyncio.sleep(0.02)
            cli.q.put_nowait("second")
            await asyncio.sleep(0.02)
            task.cancel()
        assert fake.call_count == 2
        assert "boom" in caplog.text

    async def test_turn_during_run_and_redraws(self, cli: AgentCLI, tui: TUI):
        seen: list[bool] = []

        async def fake(*args, **kwargs):
            seen.append(cli.turn is not None)

        with fake_llm(side_effect=fake):
            cli.q.put_nowait("x")
            await run_until_idle(cli)
        assert seen == [True]
        assert cli.turn is None
        assert tui.draw.call_count == 2


class TestCLI:
    def test_binds_ui_label(self, cli: AgentCLI):
        assert cli.tui.label() == cli.label()

    def test_switch_model_cycles_and_wraps(self, cli: AgentCLI):
        seen = []
        for _ in range(len(MODELS) + 1):
            cli.on_key("\t")
            seen.append(cli.kwargs["model"])
        assert seen == [*MODELS[1:], MODELS[0], MODELS[1]]

    def test_cycle_mode_wraps(self, cli: AgentCLI):
        seen = []
        for _ in range(len(cli.modes)):
            cli.on_key(ESC + "[Z")
            seen.append(cli.mode)
        assert seen == [*cli.modes[1:], cli.modes[0]]

    def test_label_idle(self, cli: AgentCLI):
        assert cli.label() == "act|sonnet|0 "

    def test_label_busy(self, cli: AgentCLI):
        cli.turn = MagicMock()
        assert cli.label() == "act|sonnet|1 "

    def test_label_tracks_model_and_mode(self, cli: AgentCLI):
        cli.on_key("\t")
        cli.on_key(ESC + "[Z")
        assert cli.label() == "plan|opus|0 "

    def test_label_counts_queued_plus_busy(self, cli: AgentCLI):
        cli.q.put_nowait("a")
        cli.q.put_nowait("b")
        cli.turn = MagicMock()
        assert cli.label() == "act|sonnet|3 "

    def test_enter_queues_and_clears(self, cli: AgentCLI):
        cli.tui.buf = "  hello \n"
        cli.on_key("\r")
        assert cli.q.get_nowait() == "hello"
        assert cli.tui.buf == ""

    def test_enter_blank_does_nothing(self, cli: AgentCLI):
        cli.tui.buf = "   "
        cli.on_key("\r")
        assert cli.q.empty()
        assert cli.tui.buf == ""

    def test_escape_clears_buffer_first(self, cli: AgentCLI):
        cli.turn = MagicMock()
        cli.tui.buf = "typed"
        cli.on_key(ESC)
        assert cli.tui.buf == ""
        cli.turn.cancel.assert_not_called()

    def test_escape_without_task_is_noop(self, cli: AgentCLI):
        cli.on_key(ESC)

    def test_escape_interrupts_when_buffer_empty(self, cli: AgentCLI):
        cli.turn = MagicMock()
        cli.on_key(ESC)
        cli.turn.cancel.assert_called_once()


class TestRunWiring:
    async def test_starts_input_loop_with_on_key(self, cli: AgentCLI, tui: TUI):
        await run_until_idle(cli)
        tui.input_loop.assert_awaited_once_with(cli.on_key)

    async def test_quit_ends_run(self, cli: AgentCLI, tui: TUI):
        tui.input_loop = AsyncMock(side_effect=EOFError)
        with pytest.raises(ExceptionGroup) as e:
            await cli.run()
        assert e.group_contains(EOFError)


class TestMain:
    @pytest.mark.parametrize("exc", [EOFError, KeyboardInterrupt])
    def test_exits_cleanly(self, exc, capsys):
        with patch.object(AgentCLI, "run", side_effect=exc):
            cli_module.main()
        assert "Exiting" in capsys.readouterr().out


class TestFns:
    def test_groups_hidden_behind_enable_tools(self):
        cli = AgentCLI()
        assert cli.fns == FNS + [cli.enable_tools]

    async def test_enable_tools_search(self):
        from nkd.web import SEARCH_FNS

        cli = AgentCLI()
        result = await cli.enable_tools("search")
        assert cli.fns == FNS + [cli.enable_tools] + list(SEARCH_FNS)
        assert "web_search" in result
        assert "browser_goto" not in result

    async def test_enable_tools_browser_and_edit_once(self):
        from nkd.web import BROWSER_FNS

        cli = AgentCLI()
        await cli.enable_tools("browser")
        await cli.enable_tools("browser")
        result = await cli.enable_tools("edit")
        assert cli.fns == (
            FNS + [cli.enable_tools] + list(BROWSER_FNS) + [write_file, edit_file]
        )
        assert "edit_file" in result

    async def test_enable_tools_keeps_tool_schemas_in_sync(self):
        cli = AgentCLI()
        await cli.enable_tools("edit")
        await cli.enable_tools("edit")
        names = [t["name"] for t in cli.kwargs["tools"]]
        assert names == [fn.__name__ for fn in cli.fns]

    async def test_enable_tools_errors_without_web_extra(self):
        cli = AgentCLI()
        with patch.dict("sys.modules", {"nkd.web": None}):
            with pytest.raises(ImportError):
                await cli.enable_tools("browser")
        assert cli.fns == FNS + [cli.enable_tools]
