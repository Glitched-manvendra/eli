"""
receipt_viewer.py
-----------------
CLI tool to inspect and pretty-print any transaction response
from this project — Hyperliquid fills, EVM receipts, or x402 settlements.

Usage:
    # View a Hyperliquid fill from the JSONL log
    python receipt_viewer.py --log logs/trades.jsonl --type fill --last 5

    # Look up an EVM transaction receipt live from the chain
    python receipt_viewer.py --tx 0xabc123... --network sepolia

    # Look up an x402 settlement tx on Base
    python receipt_viewer.py --tx 0xabc123... --network base-sepolia

    # Show all responses from today's log
    python receipt_viewer.py --log logs/blockchain.jsonl --today
"""

import argparse
import json
import sys
import os
from datetime import datetime, timezone, date
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent))

from responses import (
    FillResponse, TxResponse, TxReceipt,
    X402Verify, X402Settle, AccountState,
    ResponseStatus,
)


# -----------------------------------------------------------------------
# ANSI colours
# -----------------------------------------------------------------------
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

def ok(s):    return f"{GREEN}{s}{RESET}"
def err(s):   return f"{RED}{s}{RESET}"
def warn(s):  return f"{YELLOW}{s}{RESET}"
def info(s):  return f"{CYAN}{s}{RESET}"
def bold(s):  return f"{BOLD}{s}{RESET}"


# -----------------------------------------------------------------------
# Log reader
# -----------------------------------------------------------------------

def read_jsonl(path: str) -> list[dict]:
    """Read all JSON events from a .jsonl log file."""
    p = Path(path)
    if not p.exists():
        print(err(f"Log file not found: {path}"))
        sys.exit(1)
    events = []
    with open(p) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return events


def filter_today(events: list[dict]) -> list[dict]:
    today = date.today().isoformat()
    return [e for e in events if e.get("ts", "").startswith(today)]


def filter_type(events: list[dict], event_type: str) -> list[dict]:
    return [e for e in events if e.get("type", "").upper() == event_type.upper()]


# -----------------------------------------------------------------------
# Formatters
# -----------------------------------------------------------------------

def print_separator(title: str = "") -> None:
    width = 64
    if title:
        pad = (width - len(title) - 2) // 2
        print(bold(f"{'─' * pad} {title} {'─' * pad}"))
    else:
        print(bold("─" * width))


def print_fill_event(event: dict) -> None:
    """Pretty-print a FILL / ORDER event from the log."""
    print_separator("ORDER FILL")
    ts        = event.get("ts", "")
    direction = event.get("direction", "")
    otype     = event.get("order_type", "")
    symbol    = event.get("symbol", "")
    size      = event.get("size", event.get("filled_size", "?"))
    price     = event.get("price", event.get("filled_price", "?"))
    oid       = event.get("order_id", "?")
    success   = event.get("success", True)
    error     = event.get("error")

    status_str = ok("✅ FILLED") if success and not error else err("❌ FAILED")
    print(f"  Time      : {info(ts)}")
    print(f"  Status    : {status_str}")
    print(f"  Type      : {bold(otype)}")
    print(f"  Direction : {bold(direction)}")
    print(f"  Symbol    : {symbol}")
    print(f"  Size      : {size}")
    print(f"  Price     : ${price:,.4f}" if isinstance(price, (int, float)) else f"  Price     : {price}")
    print(f"  Order ID  : {oid}")
    if error:
        print(f"  Error     : {err(error)}")
    print()


def print_tx_event(event: dict, network: str = "sepolia") -> None:
    """Pretty-print a TX_SENT / TX_CONFIRMED event from the log."""
    etype = event.get("type", "")
    print_separator(etype)
    ts       = event.get("ts", "")
    tx_hash  = event.get("tx_hash", "?")
    block    = event.get("block", "pending")
    gas_used = event.get("gas_used", "?")
    status   = event.get("status", "?")

    explorers = {
        "mainnet":      "https://etherscan.io/tx/",
        "sepolia":      "https://sepolia.etherscan.io/tx/",
        "base":         "https://basescan.org/tx/",
        "base-sepolia": "https://sepolia.basescan.org/tx/",
    }
    explorer_base = explorers.get(network, explorers["sepolia"])
    explorer_url  = f"{explorer_base}{tx_hash}"

    status_str = ok("✅ SUCCESS") if status == 1 else (
        err("❌ REVERTED") if status == 0 else warn("⏳ PENDING")
    )
    print(f"  Time      : {info(ts)}")
    print(f"  Status    : {status_str}")
    print(f"  TX Hash   : {bold(tx_hash[:20])}...")
    print(f"  Block     : {block}")
    print(f"  Gas Used  : {gas_used}")
    print(f"  Explorer  : {info(explorer_url)}")
    print()


def print_x402_event(event: dict) -> None:
    """Pretty-print an X402_VERIFY or X402_SETTLE event."""
    etype = event.get("type", "")
    print_separator(etype)
    ts      = event.get("ts", "")
    network = event.get("network", "?")

    print(f"  Time      : {info(ts)}")
    print(f"  Network   : {network}")

    if etype == "X402_VERIFY":
        is_valid = event.get("is_valid", False)
        payer    = event.get("payer", "?")
        reason   = event.get("invalid_reason")
        status_str = ok("✅ VALID") if is_valid else err(f"❌ INVALID — {reason}")
        print(f"  Result    : {status_str}")
        print(f"  Payer     : {payer}")

    elif etype == "X402_SETTLE":
        success  = event.get("success", False)
        tx_hash  = event.get("tx_hash")
        error    = event.get("error")
        status_str = ok("✅ SETTLED") if success else err(f"❌ FAILED — {error}")
        print(f"  Result    : {status_str}")
        if tx_hash:
            if "sepolia" in network:
                url = f"https://sepolia.basescan.org/tx/{tx_hash}"
            else:
                url = f"https://basescan.org/tx/{tx_hash}"
            print(f"  TX Hash   : {bold(tx_hash[:20])}...")
            print(f"  Explorer  : {info(url)}")
    print()


def print_signal_event(event: dict) -> None:
    """Pretty-print a SIGNAL event."""
    print_separator("SIGNAL")
    direction = event.get("direction", "HOLD")
    colour = ok if direction == "LONG" else (err if direction == "SHORT" else warn)
    print(f"  Time       : {info(event.get('ts', ''))}")
    print(f"  Direction  : {colour(bold(direction))}")
    print(f"  Entry      : ${event.get('entry_price', 0):,.4f}")
    print(f"  Stop Loss  : ${event.get('stop_loss', 0):,.4f}")
    print(f"  Take Profit: ${event.get('take_profit', 0):,.4f}")
    print(f"  Confidence : {event.get('confidence', 0):.1%}")
    print(f"  RSI        : {event.get('rsi', 0):.2f}")
    print(f"  MACD Hist  : {event.get('macd_histogram', 0):.6f}")
    print(f"  Trend OK   : {ok('yes') if event.get('trend_aligned') else err('no')}")
    print(f"  Notes      : {event.get('notes', '')}")
    print()


# -----------------------------------------------------------------------
# Live chain lookup
# -----------------------------------------------------------------------

def lookup_tx_live(tx_hash: str, network: str) -> None:
    """Fetch a live transaction receipt from the chain and display it."""
    rpc_map = {
        "mainnet":      "https://eth.llamarpc.com",
        "sepolia":      "https://rpc.sepolia.org",
        "base":         "https://mainnet.base.org",
        "base-sepolia": "https://sepolia.base.org",
    }
    rpc = rpc_map.get(network)
    if not rpc:
        print(err(f"Unknown network: {network}. Choose from: {list(rpc_map.keys())}"))
        sys.exit(1)

    try:
        from web3 import Web3
        w3 = Web3(Web3.HTTPProvider(rpc))
        if not w3.is_connected():
            print(err(f"Could not connect to RPC: {rpc}"))
            sys.exit(1)

        raw = w3.eth.get_transaction_receipt(tx_hash)
        if raw is None:
            print(warn(f"Transaction {tx_hash[:20]}... not found or still pending."))
            return

        receipt = TxReceipt.from_web3_receipt(dict(raw))
        print_separator("LIVE TX RECEIPT")
        print(f"  Network   : {network}")
        print(f"  Status    : {ok(receipt.status.value)}")
        print(f"  TX Hash   : {bold(receipt.tx_hash[:20])}...")
        print(f"  Block     : {receipt.block_number}")
        print(f"  Gas Used  : {receipt.gas_used:,}")
        print(f"  Gas Cost  : {receipt.gas_cost_eth():.8f} ETH")
        print(f"  From      : {receipt.from_address}")
        print(f"  To        : {receipt.to_address}")
        if receipt.contract_address:
            print(f"  Deployed  : {ok(receipt.contract_address)}")
        print(f"  Logs      : {len(receipt.logs)} event(s)")
        print(f"  Explorer  : {info(receipt.explorer_url(network))}")
        print()

    except ImportError:
        print(err("web3 not installed. Run: pip install web3"))
        sys.exit(1)
    except Exception as e:
        print(err(f"Failed to fetch receipt: {e}"))
        sys.exit(1)


# -----------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Receipt Viewer — inspect transaction responses from this project.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--log",     help="Path to .jsonl log file to read from.")
    parser.add_argument("--tx",      help="Transaction hash to look up live from the chain.")
    parser.add_argument("--network", default="sepolia",
                        choices=["mainnet", "sepolia", "base", "base-sepolia"],
                        help="Network for explorer URLs and live lookups.")
    parser.add_argument("--type",    help="Filter log by event type (SIGNAL, ORDER, TX_CONFIRMED, X402_SETTLE, etc.)")
    parser.add_argument("--last",    type=int, default=20, help="Show last N events (default: 20).")
    parser.add_argument("--today",   action="store_true", help="Show only today's events.")
    parser.add_argument("--json",    action="store_true", help="Output raw JSON instead of formatted view.")

    args = parser.parse_args()

    # Live chain lookup
    if args.tx:
        lookup_tx_live(args.tx, args.network)
        return

    # Log file viewer
    if args.log:
        events = read_jsonl(args.log)

        if args.today:
            events = filter_today(events)
        if args.type:
            events = filter_type(events, args.type)

        events = events[-args.last:]

        if not events:
            print(warn("No matching events found."))
            return

        print(bold(f"\n  Showing {len(events)} event(s) from {args.log}\n"))

        for event in events:
            if args.json:
                print(json.dumps(event, indent=2))
                continue

            etype = event.get("type", "")
            if etype in ("ORDER", "TRADE_OPEN", "TRADE_CLOSE"):
                print_fill_event(event)
            elif etype in ("TX_SENT", "TX_CONFIRMED", "TX_FAILED"):
                print_tx_event(event, args.network)
            elif etype in ("X402_VERIFY", "X402_SETTLE"):
                print_x402_event(event)
            elif etype == "SIGNAL":
                print_signal_event(event)
            else:
                # Generic fallback
                print_separator(etype)
                print(f"  {json.dumps(event, indent=2)}")
                print()
        return

    parser.print_help()


if __name__ == "__main__":
    main()
