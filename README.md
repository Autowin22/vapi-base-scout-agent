# Base Scout — autonomous agent paying with vAPI Call (x402)

A standalone Python agent that answers a Base routing question with **live
data it pays for itself**: it buys LI.FI token data through a
[vAPI Network](https://vapinetwork.ai) Call endpoint settled in **Base USDC
over x402**, verifies the payment transaction on Base mainnet, asks an LLM
through **vAPI Router** to synthesise the finding, then applies a
deterministic safety rule and writes a JSON report with the BaseScan proof.

No API keys are handled by this program. The official `vapi` CLI keeps the
agent wallet in its own vault and enforces per-call / per-day spending caps.

## Proof

- **Demo video (68s, live end-to-end):** [`examples/demo.mp4`](examples/demo.mp4)
- **Base mainnet x402 payment tx (USDC run in the demo):**
  https://basescan.org/tx/0x70bca8a80d114365ab1a22e418979444c30ad066f281cb485b2b00f5d55d8e7e
- **Second live run (WETH) tx:**
  https://basescan.org/tx/0x6921458718cd663f225d74af85c8c383932b2cae548eae0089a6b4768ce7f7a5
- **Sample report from the demo run:** [`examples/sample-report.json`](examples/sample-report.json)

## How it works

```
goal ─► plan ─► check agent wallet & caps (vapi status)
     ─► pay LI.FI token endpoint via vAPI Call x402   (~$0.001 USDC, Base)
     ─► verify settlement tx on Base (public RPC receipt)
     ─► synthesise with an LLM via vAPI Router (Dolphin)
     ─► safety rule (stablecoin peg check) ─► report.json + BaseScan link
```

## Reproduce in under 10 minutes

Prerequisites: Python 3.10+, Node.js 22+, and a vAPI agent wallet funded
with a few cents of USDC on Base.

```bash
# 1. Install the vAPI CLI and create/link an agent wallet
npm install -g vapi-network
vapi setup            # creates the agent wallet and links it to your vAPI ID
vapi fund             # fund it with USDC on Base (a few cents is enough)
vapi status           # confirm balance and caps

# 2. Clone and run the agent (stdlib only, nothing to pip install)
git clone https://github.com/Autowin22/vapi-base-scout-agent.git
cd vapi-base-scout-agent
python3 agent.py "Should I route 100 USDC on Base right now?" --token USDC --amount 100
```

Expected output (abridged, from a live run):

```
[goal]    Should I route 100 USDC on Base right now?
[plan]    1) check agent wallet  2) pay LI.FI via vAPI Call (x402) ...
[wallet]  agent 0x4c43...41Da  balance $0.399927 USDC on Base
[pay]     vAPI Call -> LI.FI token data (BAS/USDC), budget $0.01
[pay]     settled in 4.8s
[data]    USDC priceUSD=0.99979... decimals=6 address=0x8335...2913
[proof]   https://basescan.org/tx/0xba66818698df0100e08af40e75b1df4eba6e6d637fe39b88b597ef04990f3e56
[verify]  Base receipt status=0x1 block=75268221
[verdict] ROUTE — stablecoin peg deviation 0.020% (<= 0.5%)
```

The full result, including the Router synthesis and proof, is written to
`report.json`. A real example is in
[`examples/sample-report.json`](examples/sample-report.json).

## Options

| Flag | Default | Meaning |
| --- | --- | --- |
| `--token` | `USDC` | Token symbol to price (LI.FI) |
| `--chain` | `BAS` | LI.FI chain key (`BAS` = Base) |
| `--amount` | `100` | Amount being routed, for valuation |
| `--max-call-usd` | `0.01` | Hard budget cap for the paid Call; the agent refuses caps above $0.10 |
| `--out` | `report.json` | Report path |
| `--dry-run` | off | Print the plan only, spend nothing |

Environment overrides are documented in [`.env.example`](.env.example)
(`VAPI_BIN`, `VAPI_ACCOUNT`, `SCOUT_MAX_CALL_USD`, `SCOUT_TOKEN`,
`SCOUT_CHAIN`).

## Safety

- The paid Call is capped twice: by `--max-call-usd` in this agent and by
  the vAPI wallet's own per-call / per-day caps.
- The agent never sees or prints private keys; signing happens inside the
  `vapi` CLI vault.
- A missing price or a stablecoin depeg beyond 0.5% yields `CAUTION`,
  never a blind `ROUTE`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).
