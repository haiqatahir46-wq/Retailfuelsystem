"""The AI sales agent: turns finished pump fills into sales.

A station's device posts each finished fill to the API, which queues it in
Redis (the pump-fills stream). This agent, a separate process, takes the
fills one at a time. For each, Claude looks up the nozzle (finding the
product its tank holds), compares the fill with the nozzle's recent sales,
and either saves it as a sale or flags it with a reason. The sale, its
payment, the stock movement and the decision are saved in PostgreSQL in
one transaction, and only then is the fill taken off the queue.

    python -m agent            run until closed (start_agent.bat does this)
    python -m agent --once     decide the fills waiting now, then stop
    python -m agent --no-ai    test mode without Claude: fixed rules instead
                               (see rules.py)
"""
