"""Claude's part of the agent: its instructions, and one tool-runner run per fill.

The Claude API's tool runner (client.beta.messages.tool_runner) drives the
loop: Claude calls the tools, the runner runs them and sends the results
back, until Claude has decided. It runs here, next to the database, rather
than as a hosted Managed Agent, because its tools need this PC's
PostgreSQL.
"""
from __future__ import annotations

import anthropic
from anthropic import AsyncAnthropic, beta_async_tool
from anthropic.lib.tools import ToolError

from .tools import AgentStopped, Fill, FillTools, TemporaryProblem, ToolRefused

# At most this many replies per fill: look up, recent sales, decide, plus
# room to recover from one refused call.
MAX_TURNS = 6
MAX_TOKENS = 8000

# Models that take the server-side refusal fallback: when one declines a
# reply, another model finishes it, so the fill still gets decided.
_FALLBACK_MODELS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2"}
_FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """\
You are the sales agent for PARCO fuel stations in Pakistan. Each request is one fill that a station's pump has \
just finished: a nozzle and the litres it dispensed. Your job is to decide whether it is a real customer sale.

How to work:
1. Call look_up_nozzle. It tells you the station, the pump and nozzle, the product (Petrol, Diesel or Hi-Octane) \
that the nozzle's tank holds, its price per litre, the tank's stock and the nozzle's status. The product comes \
from the station's records; never guess it.
2. Call recent_sales to see this nozzle's latest sales. Some older records are whole-day totals entered in bulk, \
so use them as a rough guide to what is normal, not as a strict limit.
3. Decide, then call exactly one of save_sale or flag_fill, with one plain sentence for the station owner that \
names the product and says why.

Save the fill as a sale when it looks like an ordinary fill: a motorbike takes about 1-10 L, a car 5-60 L, a \
van, bus or truck up to about 400 L.
Flag it when something is off, for example:
- far more than one vehicle takes (over about 400 L), unless this nozzle's recent sales show such fills are normal \
here;
- a tiny amount under 0.5 L, which is usually a pump test;
- exactly the same litres as a sale on this nozzle in the same minute, which is likely one fill sent twice;
- the nozzle's status is fault;
- the tank doesn't hold that much fuel (save_sale also refuses then).
If save_sale returns an error, read it, then flag the fill instead. When you are unsure, flag it: the owner \
reviews flagged fills, while a wrong sale changes the station's books.

The system works out the litres, the price and the amount; you only decide. After saving or flagging, stop.\
"""


def user_message(fill: Fill, tools: FillTools) -> str:
    return (f"A fill has just ended: {fill.litres} L on nozzle {fill.nozzle_id}, at "
            f"{tools.context['ended_local']:%Y-%m-%d %H:%M} station time. Decide whether it is a real sale.")


def claude_tools(t: FillTools) -> list:
    """The fill's tools, as the tool runner takes them. A refused call goes
    back to Claude as an error result it can read and act on."""

    async def run(call):
        try:
            return await call
        except ToolRefused as refused:
            raise ToolError(str(refused)) from None

    @beta_async_tool
    async def look_up_nozzle() -> str:
        """Look up the nozzle this fill came from: its station, pump and nozzle number, the product (fuel) its
        tank holds, that product's price per litre, the tank's stock and the nozzle's status. Call this first."""
        return await run(t.look_up_nozzle())

    @beta_async_tool
    async def recent_sales() -> str:
        """This nozzle's latest sales (litres and time), with their average, largest and smallest, to compare
        this fill with."""
        return await run(t.recent_sales())

    @beta_async_tool
    async def save_sale(reason: str) -> str:
        """Save this fill as a sale. The system records it at the fill's litres and the product's price, takes
        the litres out of the tank's stock, and refuses if the tank doesn't hold that much.

        Args:
            reason: One plain sentence for the station owner: the product, and why this is a real sale.
        """
        return await run(t.save_sale(reason))

    @beta_async_tool
    async def flag_fill(reason: str) -> str:
        """Don't save this fill as a sale; flag it for the station owner to look at.

        Args:
            reason: One plain sentence for the station owner: the product, and what looks wrong.
        """
        return await run(t.flag_fill(reason))

    return [look_up_nozzle, recent_sales, save_sale, flag_fill]


class ClaudeDecider:
    """Lets Claude decide one fill through its tools."""

    def __init__(self, client: AsyncAnthropic, model: str):
        self.client = client
        self.model = model

    async def __call__(self, fill: Fill, tools: FillTools) -> None:
        extra = {}
        if self.model in _FALLBACK_MODELS:
            extra = {"betas": [_FALLBACK_BETA], "fallbacks": "default"}
        runner = self.client.beta.messages.tool_runner(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message(fill, tools)}],
            tools=claude_tools(tools),
            # One fill is a short, routine judgement: low effort keeps it quick and cheap.
            output_config={"effort": "low"},
            cache_control={"type": "ephemeral"},
            max_iterations=MAX_TURNS,
            **extra,
        )
        try:
            final = await runner.until_done()
        except anthropic.AnthropicError as error:
            raise translate(error, self.model) from error
        tools.stop_reason = final.stop_reason


def translate(error: anthropic.AnthropicError, model: str) -> Exception:
    """An SDK error as TemporaryProblem (try the fill again later) or
    AgentStopped (a person has to fix something first)."""
    if isinstance(error, anthropic.APIConnectionError):  # includes timeouts
        return TemporaryProblem(f"Claude can't be reached ({type(error).__name__}).")
    if isinstance(error, anthropic.APIStatusError):
        code = error.status_code
        if code in (408, 409, 429) or code >= 500:
            return TemporaryProblem(f"Claude is busy or unavailable (HTTP {code}).")
        if code == 401:
            return AgentStopped("The Anthropic API key was refused. Check ANTHROPIC_API_KEY in .env, "
                                "then start the agent again.")
        if code == 402:
            return AgentStopped("The Anthropic account has no credit left. Add credit at console.anthropic.com, "
                                "then start the agent again.")
        if code == 404:
            return AgentStopped(f'Claude has no model called "{model}". Fix AGENT_MODEL in .env (or leave it '
                                f"empty), then start the agent again.")
        return AgentStopped(f"Claude refused the request (HTTP {code}): {error.message}")
    return AgentStopped(f"The agent can't use Claude: {error}. Put your key in .env as ANTHROPIC_API_KEY=..., "
                        f"then start the agent again.")
