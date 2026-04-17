"""
blockchain/logging_bc.py
------------------------
Structured logging for all blockchain operations.

Logs the following event types as JSON lines to a .jsonl file,
plus human-readable output to console and a plain text log file.

Event types:
  TX_SENT       → transaction broadcast to mempool.
  TX_CONFIRMED  → transaction mined and confirmed.
  TX_FAILED     → transaction reverted or dropped.
  CONTRACT_CALL → read/write call to a smart contract.
  BALANCE       → balance query result.
  X402_VERIFY   → x402 payment verification result.
  X402_SETTLE   → x402 payment settlement result.
  WALLET        → wallet load / address derivation events.
  ERROR         → caught exceptions with context.
  SYSTEM        → module start/stop, config load.
"""

import json
import sys
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Any

from loguru import logger as _loguru


class BlockchainLogger:
    """
    Dual-output logger:
    - Console: colored human-readable output via loguru.
    - File (.log): plain rotating text log.
    - File (.jsonl): structured JSON lines for audit and analysis.
    """

    def __init__(self, log_file_path: str = "logs/blockchain.log", log_level: str = "INFO"):
        self._log_path = Path(log_file_path)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        self._jsonl_path = self._log_path.with_suffix(".jsonl")
        self._level = log_level
        self._setup()

    def _setup(self) -> None:
        _loguru.remove()

        # Console — colored
        _loguru.add(
            sys.stdout,
            level=self._level,
            colorize=True,
            format=(
                "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
                "<level>{level: <8}</level> | "
                "<cyan>{extra[module]}</cyan> — "
                "<level>{message}</level>"
            ),
        )

        # Rotating text file
        _loguru.add(
            str(self._log_path),
            level=self._level,
            rotation="10 MB",
            retention=5,
            compression="zip",
            format="{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {extra[module]} — {message}",
        )

    def _bound(self, module: str):
        return _loguru.bind(module=module)

    def _write_json(self, event_type: str, data: dict) -> None:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "type": event_type,
            **data,
        }
        try:
            with open(self._jsonl_path, "a") as f:
                f.write(json.dumps(record) + "\n")
        except OSError as e:
            _loguru.bind(module="logger").error(f"Failed to write JSON log: {e}")

    # ------------------------------------------------------------------
    # Transaction Events
    # ------------------------------------------------------------------

    def tx_sent(self, tx_hash: str, from_addr: str, to_addr: str,
                value_eth: float, gas_limit: int, nonce: int) -> None:
        msg = (f"TX SENT | hash={tx_hash[:18]}... | "
               f"from={from_addr[:10]}... to={to_addr[:10]}... | "
               f"value={value_eth} ETH | gas={gas_limit} | nonce={nonce}")
        self._bound("tx").info(msg)
        self._write_json("TX_SENT", {
            "tx_hash": tx_hash, "from": from_addr, "to": to_addr,
            "value_eth": value_eth, "gas_limit": gas_limit, "nonce": nonce,
        })

    def tx_confirmed(self, tx_hash: str, block: int, gas_used: int, status: int) -> None:
        ok = "✅" if status == 1 else "❌"
        msg = f"TX CONFIRMED {ok} | hash={tx_hash[:18]}... | block={block} | gas_used={gas_used} | status={status}"
        self._bound("tx").success(msg)
        self._write_json("TX_CONFIRMED", {
            "tx_hash": tx_hash, "block": block, "gas_used": gas_used, "status": status,
        })

    def tx_failed(self, tx_hash: Optional[str], reason: str) -> None:
        msg = f"TX FAILED | hash={tx_hash} | reason={reason}"
        self._bound("tx").error(msg)
        self._write_json("TX_FAILED", {"tx_hash": tx_hash, "reason": reason})

    # ------------------------------------------------------------------
    # Contract Events
    # ------------------------------------------------------------------

    def contract_call(self, contract: str, function: str, args: Any,
                      result: Any, is_write: bool) -> None:
        call_type = "WRITE" if is_write else "READ"
        msg = (f"CONTRACT {call_type} | {contract[:10]}...{function}({args}) "
               f"→ {str(result)[:80]}")
        self._bound("contract").info(msg)
        self._write_json("CONTRACT_CALL", {
            "contract": contract, "function": function,
            "args": str(args), "result": str(result), "is_write": is_write,
        })

    # ------------------------------------------------------------------
    # Balance Events
    # ------------------------------------------------------------------

    def balance_query(self, address: str, token: str, balance: str, unit: str) -> None:
        msg = f"BALANCE | {address[:10]}... | {token} = {balance} {unit}"
        self._bound("trade").info(msg)
        self._write_json("BALANCE", {
            "address": address, "token": token, "balance": balance, "unit": unit,
        })

    # ------------------------------------------------------------------
    # x402 Events
    # ------------------------------------------------------------------

    def x402_verify(self, network: str, is_valid: bool, payer: Optional[str],
                    reason: Optional[str] = None) -> None:
        status = "✅ VALID" if is_valid else f"❌ INVALID ({reason})"
        msg = f"X402 VERIFY | network={network} | {status} | payer={payer}"
        self._bound("x402").info(msg)
        self._write_json("X402_VERIFY", {
            "network": network, "is_valid": is_valid,
            "payer": payer, "invalid_reason": reason,
        })

    def x402_settle(self, network: str, success: bool, tx_hash: Optional[str],
                    error: Optional[str] = None) -> None:
        status = f"✅ tx={tx_hash[:18]}..." if success and tx_hash else f"❌ {error}"
        msg = f"X402 SETTLE | network={network} | {status}"
        self._bound("x402").info(msg)
        self._write_json("X402_SETTLE", {
            "network": network, "success": success,
            "tx_hash": tx_hash, "error": error,
        })

    # ------------------------------------------------------------------
    # Wallet Events
    # ------------------------------------------------------------------

    def wallet_loaded(self, address: str, chain_id: int) -> None:
        msg = f"WALLET LOADED | address={address} | chain_id={chain_id}"
        self._bound("wallet").info(msg)
        self._write_json("WALLET", {"event": "loaded", "address": address, "chain_id": chain_id})

    # ------------------------------------------------------------------
    # System / Error
    # ------------------------------------------------------------------

    def system(self, event: str, details: Optional[dict] = None) -> None:
        self._bound("system").info(f"SYSTEM | {event} | {details or {}}")
        self._write_json("SYSTEM", {"event": event, "details": details or {}})

    def error(self, context: str, exc: Exception) -> None:
        self._bound("error").exception(f"ERROR | {context}: {exc}")
        self._write_json("ERROR", {
            "context": context,
            "error_type": type(exc).__name__,
            "error_msg": str(exc),
        })


# Module-level singleton — import and use directly
_instance: Optional[BlockchainLogger] = None


def get_logger(log_file: str = "logs/blockchain.log", level: str = "INFO") -> BlockchainLogger:
    global _instance
    if _instance is None:
        _instance = BlockchainLogger(log_file, level)
    return _instance
