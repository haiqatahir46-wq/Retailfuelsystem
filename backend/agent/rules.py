"""The test mode without AI (python -m agent --no-ai).

It runs the same tools as Claude, with fixed rules instead of judgement:
a nozzle in fault and a pump test under 0.5 L are flagged, and anything
else is saved if its tank holds enough fuel. It lets the whole path
(pump -> queue -> sale) be tried without an API key; its decisions say
"rules (no AI)".
"""
from __future__ import annotations

from decimal import Decimal

from .tools import Fill, FillTools, ToolRefused

MODEL = "rules (no AI)"
PUMP_TEST_LITRES = Decimal("0.5")


async def decide_by_rules(fill: Fill, tools: FillTools) -> None:
    product = tools.context["product"]
    if tools.context["nozzle_status"] == "fault":
        await tools.flag_fill(f"{product}: the nozzle reported a fault (test mode, no AI).")
        return
    if fill.litres < PUMP_TEST_LITRES:
        await tools.flag_fill(f"{product}: {fill.litres} L is a pump test, not a sale (test mode, no AI).")
        return
    try:
        await tools.save_sale(f"{product}: saved by the test mode without AI.")
    except ToolRefused as refused:
        if tools.problem is None and tools.decision is None:
            await tools.flag_fill(f"{product}: not saved by the test mode without AI. {refused}")
