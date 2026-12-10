# Spec: nt-bridge-orders

## Why
`sim-execution` needs to place orders and read positions in NinjaTrader. `nt-bridge` only moves data.

## What
- The AddOn and client from `nt-bridge` gain orders: submit, modify and cancel market, limit, stop
  market and stop limit orders.
- The backend receives order updates and fills, and can read open orders and positions.
- The bridge only trades accounts on its own allowlist, which ships with `Sim101` only.
- Working orders stay in NinjaTrader when the backend disconnects, so a stop keeps protecting its
  position.

## Acceptance criteria
- AC1: When an order is submitted for an allowlisted account, the client receives each state change
  and fill, tagged with the order id the client chose.
- AC2: When the same client order id is submitted twice, only one order exists in NinjaTrader, even
  after a reconnect.
- AC3: When a working order is modified or cancelled, the client receives the new state.
- AC4: When an order names an account outside the allowlist, the bridge rejects it with a typed
  error and sends nothing to NinjaTrader.
- AC5: When a client asks for a snapshot, the bridge returns the open orders and positions of the
  allowlisted accounts.
- AC6: When the client disconnects, working orders stay in place.
- AC7: When the client reconnects, it requests a snapshot. Orders are never resent automatically.
- AC8: When the connection drops before an order is confirmed, the client reports its outcome as
  unknown until a snapshot shows whether NinjaTrader has it.
- AC9: When NinjaTrader loses or regains its order connection, the connected client is told, and a
  client that connects later gets the current status.
- AC10: When the check script runs against NinjaTrader with `Sim101`, it submits, modifies and
  cancels an order. The owner runs it.

## Out of scope
- Deciding what to trade, the order journal and reconciliation (`sim-execution`).
- Risk limits and the kill switch (`risk-guard`).
- Brackets/OCO and ATM strategies.
