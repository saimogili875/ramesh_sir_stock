"""Trading execution hooks (design only — NO real order placement in Phase 1).

Future trading integration must enforce all of the following safeguards before
any order is ever sent to a broker API:

1. Paper Mode:
   - When TRADING_ENABLED is false (default) or paper_mode is active, all order
     intents are simulated locally against live LTPs and recorded only in SQLite.

2. Order Confirmation:
   - Every live order requires an explicit two-step user confirmation in the UI
     with contract, side, quantity, limit/market price, and estimated margin shown.

3. Per-Order and Per-Day Limits:
   - Hard caps on maximum lots/rupees per single order and maximum cumulative
     capital/loss per trading day, rejecting any intent that exceeds them.

4. Kill Switch:
   - A global kill switch flag in AppSetting / .env that immediately blocks all
     new order intents and cancels pending automated actions.

5. Audit Log:
   - Append-only audit trail recording timestamp (IST), user action, contract,
     risk check results, and broker response for every order attempt.
"""
