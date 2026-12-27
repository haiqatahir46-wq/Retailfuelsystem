# End-to-end test of the AI sales agent in n8n

Written by `n8n/test_n8n_agent.py` on 26 Nov 2026 08:21 (PC clock): n8n 2.49.7, the real backend, PostgreSQL and Redis, and a stand-in Claude.

- **13 of 13 checks passed.**
- 12 requests reached the stand-in Claude.

| Check | Result | Detail |
|---|---|---|
| n8n run | **PASS** | exit code 0, 2 requests to the stand-in Claude |
| decision saved | **PASS** | pump_fills: {'fill_id': 6, 'stream_id': '1795710209516-0', 'station_id': 34, 'nozzle_id': 179, 'liters': Decimal('25.40'), 'ended_at': datetime.datetime(2026, 11, 26, 21, 23, 28, 284803), 'product': 'Petrol', 'decision': 'saved', 'reason': "Petrol: an ordinary car fill, in line with this nozzle's sales.", 'sale_id': 65704, 'model': 'n8n claude-opus-5-5', 'decided_at': datetime.datetime(2026, 11, 26, 21, 24, 14, 43548)} |
| the sale | **PASS** | 25.40 L x Rs 50.00 = Rs 1270.00 |
| payment, ledger, tank | **PASS** | paid 1270.00, ledger -25.40, tank 6902.48 -> 6877.08 |
| queue acknowledged | **PASS** | left pending: 0 |
| flagged, no sale | **PASS** | exit 0; pump_fills: {'fill_id': 7, 'stream_id': '1795710256660-0', 'station_id': 34, 'nozzle_id': 179, 'liters': Decimal('0.30'), 'ended_at': datetime.datetime(2026, 11, 26, 21, 24, 15, 430416), 'product': 'Petrol', 'decision': 'flagged', 'reason': 'Petrol: 0.30 L is a pump test, not a sale.', 'sale_id': None, 'model': 'n8n claude-opus-5-5', 'decided_at': datetime.datetime(2026, 11, 26, 21, 24, 59, 311278)} |
| Finish fill flags it | **PASS** | exit 0; pump_fills: {'fill_id': 8, 'stream_id': '1795710302012-0', 'station_id': 34, 'nozzle_id': 179, 'liters': Decimal('12.00'), 'ended_at': datetime.datetime(2026, 11, 26, 21, 25, 0, 782525), 'product': 'Petrol', 'decision': 'flagged', 'reason': 'The AI agent ended without deciding; please check this fill.', 'sale_id': None, 'model': 'n8n claude-opus-5-5', 'decided_at': datetime.datetime(2026, 11, 26, 21, 25, 41, 259203)} |
| the fill stays queued | **PASS** | exit 1 after 7 tries; decided: False; still pending: 1 |
| cleanup | **PASS** | the test's last fill flagged by finish |
| requests suit claude-opus-5-5 | **PASS** | model claude-opus-5-5, thinking {'type': 'adaptive'}, output_config {'effort': 'low'}, sampling parameters sent: none, max_tokens 8000, stream False |
| tools and prompt | **PASS** | tools ['flag_fill', 'save_sale']; the fill's litres and the station's records are in the prompt; tool_choice not sent |
| save_sale asks Claude only for a reason | **PASS** | input schema properties: ['reason'] |
| flag_fill asks Claude only for a reason | **PASS** | input schema properties: ['reason'] |
