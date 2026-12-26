#!/usr/bin/env python3
"""
Base Scout — a standalone autonomous agent on Base mainnet.

Given a routing question, the agent:
  1. plans which live data it needs,
  2. pays for that data through a vAPI Call x402 endpoint
     (LI.FI token data, hosted by vAPI, settled in Base USDC),
  3. verifies the payment transaction on Base mainnet,
  4. asks an LLM through vAPI Router to synthesise the finding, and
  5. applies a deterministic safety rule and writes a JSON report.

No API keys are handled by this program. Payments and Router access go
through the official `vapi` CLI (npm package `vapi-network`), which keeps
the agent wallet in its own vault and enforces per-call / per-day caps.

Example:
    python3 agent.py "Should I route 100 USDC on Base right now?" \
        --token USDC --amount 100
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone

BASE_RPCS = (
    "https://mainnet.base.org",
    "https://base-rpc.publicnode.com",
    "https://base.drpc.org",
)
BASESCAN_TX = "https://basescan.org/tx/{tx}"
STABLECOINS = {"USDC", "USDT", "DAI", "USDBC"}
TX_RE = re.compile(r"0x[0-9a-fA-F]{64}")


def log(step: str, message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[{stamp} UTC] {step:<9} {message}", flush=True)


@dataclass
class Scout:
    vapi_bin: str = field(default_factory=lambda: os.environ.get("VAPI_BIN", "vapi"))
    account: str | None = field(default_factory=lambda: os.environ.get("VAPI_ACCOUNT"))
    max_call_usd: float = 0.01
    router_model: str = "dolphin/deepseek-v4.1-flash"

    # -- low level -----------------------------------------------------
    def run_vapi(self, args: list[str], timeout: int = 180) -> dict:
        """Run the vapi CLI and return its last JSON object."""
        cmd = [self.vapi_bin, *args]
        if self.account:
            cmd += ["--account", self.account]
        cmd += ["--json"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        for line in reversed(proc.stdout.strip().splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    return json.loads(line)
                except json.JSONDecodeError:
                    continue
        raise RuntimeError(
            f"vapi {' '.join(args[:2])} returned no JSON "
            f"(exit {proc.returncode}): {proc.stderr.strip()[-300:]}"
        )

    # -- agent steps ---------------------------------------------------
    def check_wallet(self) -> dict:
        status = self.run_vapi(["status"])
        accounts = status.get("accounts") or []
        if not accounts:
            raise RuntimeError("no vAPI agent account found; run `vapi setup` first")
        acct = accounts[0]
        log("wallet", f"agent {acct.get('address')}  balance ${acct.get('usdc')} USDC on Base")
        caps = acct.get("caps") or {}
        log("wallet", f"caps: ${caps.get('perCallUsd')}/call, ${caps.get('perDayUsd')}/day")
        return acct

    def pay_for_token_data(self, chain: str, token: str) -> dict:
        """Pay the LI.FI token endpoint through vAPI Call (x402, Base USDC)."""
        body = json.dumps({"chain": chain, "token": token})
        log("pay", f"vAPI Call -> LI.FI token data ({chain}/{token}), budget ${self.max_call_usd}")
        started = time.time()
        result = self.run_vapi(
            [
                "pay", "lifi",
                "--endpoint", "token",
                "--method", "POST",
                "--content-type", "application/json",
                "--body", body,
                "--max", str(self.max_call_usd),
                "--timeout", "120",
            ]
        )
        log("pay", f"settled in {time.time() - started:.1f}s")
        return result

    def synthesise(self, question: str, facts: dict) -> str:
        prompt = (
            "You are Base Scout, an autonomous agent. Answer in at most 90 words. "
            f"Question: {question}\nLive facts paid for via vAPI Call: "
            f"{json.dumps(facts)}\nGive a clear recommendation and the main risk."
        )
        log("router", f"asking {self.router_model} via vAPI Router to synthesise")
        result = self.run_vapi(
            # Dolphin is a reasoning model: below ~800 max tokens the
            # budget is spent thinking and content comes back null.
            ["router", "chat", "--model", self.router_model,
             "--max-tokens", "900", prompt]
        )
        content = find_first(result, ("content", "text", "message"))
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError(f"Router returned no content: {json.dumps(result)[:300]}")
        return content.strip()

    def run(self, question: str, chain: str, token: str, amount: float) -> dict:
        log("goal", question)
        log("plan", "1) check agent wallet  2) pay LI.FI via vAPI Call (x402)  "
                    "3) verify tx on Base  4) Router synthesis  5) safety rule")
        acct = self.check_wallet()

        paid = self.pay_for_token_data(chain, token)
        token_data = extract_token_data(paid)
        tx_hash = find_tx_hash(paid)
        if not tx_hash:
            raise RuntimeError(f"no settlement tx hash in payment result: {json.dumps(paid)[:400]}")
        log("data", f"{token_data.get('symbol', token)} priceUSD={token_data.get('priceUSD')} "
                    f"decimals={token_data.get('decimals')} address={token_data.get('address')}")
        if token_data.get("volumeUSD24H"):
            log("data", f"24h volume ${float(token_data['volumeUSD24H']):,.0f}  "
                        f"market cap ${float(token_data.get('marketCapUSD') or 0):,.0f}")
        log("proof", f"payment tx {tx_hash}")
        log("proof", BASESCAN_TX.format(tx=tx_hash))

        receipt = verify_on_base(tx_hash)
        log("verify", f"Base receipt status={receipt.get('status')} "
                      f"block={int(receipt['blockNumber'], 16) if receipt.get('blockNumber') else '?'}")

        price = float(token_data.get("priceUSD") or 0)
        facts = {
            "token": token, "chain": chain, "amount": amount,
            "priceUSD": price, "valueUSD": round(amount * price, 4),
            "tokenAddress": token_data.get("address"),
            "paymentTx": tx_hash,
        }
        synthesis = self.synthesise(question, facts)
        verdict, reason = safety_rule(token, price)
        log("verdict", f"{verdict} — {reason}")
        print("\n--- agent synthesis (vAPI Router) ---")
        print(synthesis)
        print("------------------------------------\n")

        return {
            "agent": "base-scout",
            "question": question,
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "wallet": acct.get("address"),
            "facts": facts,
            "verdict": verdict,
            "verdictReason": reason,
            "synthesis": synthesis,
            "proof": {
                "paymentTx": tx_hash,
                "basescan": BASESCAN_TX.format(tx=tx_hash),
                "network": "eip155:8453 (Base mainnet)",
                "paidEndpoint": "LI.FI token data via vAPI Call (x402)",
            },
        }


# -- parsing helpers (tolerant of CLI envelope shapes) -----------------

def find_first(obj, keys):
    if isinstance(obj, dict):
        for key in keys:
            if key in obj and obj[key] not in (None, ""):
                return obj[key]
        for value in obj.values():
            found = find_first(value, keys)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = find_first(value, keys)
            if found is not None:
                return found
    return None


def find_tx_hash(obj) -> str | None:
    """Prefer an explicit settlement/explorer field; fall back to any hash
    that is not a bare nonce-looking value inside an authorization block."""
    for key in ("explorerUrl", "transaction", "txHash", "transactionHash", "hash"):
        value = find_first(obj, (key,))
        if isinstance(value, str):
            match = TX_RE.search(value)
            if match:
                return match.group(0)
    return None


def extract_token_data(paid: dict) -> dict:
    """LI.FI token payload may sit under data/result/body/response."""
    candidates = [paid]
    for key in ("data", "result", "body", "response", "output"):
        value = paid.get(key) if isinstance(paid, dict) else None
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = None
        if isinstance(value, dict):
            candidates.append(value)
            inner = value.get("data")
            if isinstance(inner, dict):
                candidates.append(inner)
    for cand in candidates:
        if "priceUSD" in cand or "symbol" in cand:
            return cand
    raise RuntimeError(f"token data not found in payment result: {json.dumps(paid)[:400]}")


def verify_on_base(tx_hash: str, rpcs=BASE_RPCS) -> dict:
    payload = json.dumps({
        "jsonrpc": "2.0", "id": 1,
        "method": "eth_getTransactionReceipt", "params": [tx_hash],
    }).encode()
    last_error: Exception | None = None
    for rpc in rpcs:
        req = urllib.request.Request(
            rpc, data=payload,
            headers={"Content-Type": "application/json",
                     "User-Agent": "base-scout-agent/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                result = json.load(resp).get("result")
        except Exception as exc:  # try the next public RPC
            last_error = exc
            continue
        if result:
            return result
    raise RuntimeError(f"tx {tx_hash} not verified on Base: {last_error}")


def safety_rule(token: str, price_usd: float) -> tuple[str, str]:
    if price_usd <= 0:
        return "CAUTION", "no live price returned; do not route blind"
    if token.upper() in STABLECOINS:
        deviation = abs(price_usd - 1.0) * 100
        if deviation <= 0.5:
            return "ROUTE", f"stablecoin peg deviation {deviation:.3f}% (<= 0.5%)"
        return "CAUTION", f"stablecoin peg deviation {deviation:.3f}% (> 0.5%)"
    return "ROUTE", f"live price ${price_usd} confirmed by paid data"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Base Scout autonomous agent")
    parser.add_argument("question", nargs="?",
                        default="Should I route 100 USDC on Base right now?")
    parser.add_argument("--token", default=os.environ.get("SCOUT_TOKEN", "USDC"))
    parser.add_argument("--chain", default=os.environ.get("SCOUT_CHAIN", "BAS"),
                        help="LI.FI chain key, BAS = Base")
    parser.add_argument("--amount", type=float, default=100.0)
    parser.add_argument("--max-call-usd", type=float,
                        default=float(os.environ.get("SCOUT_MAX_CALL_USD", "0.01")),
                        help="hard budget cap for the paid Call (default $0.01)")
    parser.add_argument("--out", default="report.json")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the plan only; spend nothing")
    args = parser.parse_args(argv)

    if args.max_call_usd > 0.10:
        parser.error("--max-call-usd above $0.10 refused by agent budget guard")

    scout = Scout(max_call_usd=args.max_call_usd)
    if args.dry_run:
        log("goal", args.question)
        log("plan", "dry run: would pay LI.FI via vAPI Call (x402, Base USDC), "
                    "verify the tx, then synthesise via vAPI Router. Nothing spent.")
        return 0

    report = scout.run(args.question, args.chain, args.token, args.amount)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    log("report", f"written to {args.out}")
    log("done", f"verdict={report['verdict']}  proof={report['proof']['basescan']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
