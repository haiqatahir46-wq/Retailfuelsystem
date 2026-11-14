# Mutation test of the audit

Written by `python -m audit.mutation_test`. Each row is a deliberate bug planted in a copy of the backend; the full audit was run against that broken copy. CAUGHT means the check meant for that bug failed.

- Control run (no bug): 57 checks, none failed.
- **21 of 21 planted bugs caught.**
- 12 cached sales reports cleared from Redis afterwards.

| Bug planted | Meant to be caught by | Result | Every check that failed |
|---|---|---|---|
| A new tank's threshold is 20% of its capacity, not 25% | C4 | **CAUGHT** | C4, C7 |
| Average cost ignores how many litres each delivery brought | B10 | **CAUGHT** | B10 |
| Margin is profit / cost (a mark-up) instead of profit / revenue | B10 | **CAUGHT** | B10 |
| Reorder room ignores the litres already on order | C5 | **CAUGHT** | C5, C6 |
| Orders sent at the same moment are not taken one at a time (no row lock) | C6 | **CAUGHT** | C6 |
| The monthly report's weeks start a day early | B3 | **CAUGHT** | B3 |
| Hi-Octane revenue adds up Petrol's sales | B3 | **CAUGHT** | B3 |
| Litres on order also count orders already delivered | B6 | **CAUGHT** | B6 |
| A nozzle shows its first sale instead of its latest | B7 | **CAUGHT** | B7 |
| Any signed-in owner can read any station | C10 | **CAUGHT** | C10 |
| A threshold is checked and logged unrounded (8,000.565, saved as 8,000.57) | C7 | **CAUGHT** | C7 |
| Sessions last 1 day instead of 7 | C3 | **CAUGHT** | C3 |
| Sales reports are cached for 10 minutes instead of 1 | B12 | **CAUGHT** | B12, C12 |
| The lockout allows a 6th password guess | C14 | **CAUGHT** | C14, C18 |
| Live pump readings are kept for 10 minutes instead of 5 | C11 | **CAUGHT** | C11 |
| A station's device can report any nozzle, not only its own station's | C19 | **CAUGHT** | C19 |
| A station device's token also opens the owner's pages | C19 | **CAUGHT** | C19 |
| Changing a station's password leaves its devices signed in | C20 | **CAUGHT** | C20 |
| The server opens a new Redis connection for every request at once (no limit) | C21 | **CAUGHT** | C21, C22 |
| Logout leaves the session in Redis | C22 | **CAUGHT** | C22 |
| An id too big for the database reaches PostgreSQL (and fails with a 500) | C15 | **CAUGHT** | C15 |
