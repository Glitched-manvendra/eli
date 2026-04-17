"""
responses.py
------------
Centralised response models for ALL transaction responses in this project.

This is the single place where every response — from Hyperliquid order fills,
blockchain receipts, and x402 settlements — is normalised into a consistent
structure and surfaced to the caller.

Response Sources:
┌─────────────────────────────────────────────────────────────────────┐
│  SOURCE                    │  RAW RESPONSE          │  MODEL HERE   │
├────────────────────────────┼────────────────────────┼───────────────┤
│  Hyperliquid market order  │  exchange.market_open()│  FillResponse │
│  Hyperliquid SL/TP order   │  exchange.order()      │  FillResponse │
│  Hyperliquid cancel        │  exchange.bulk_cancel()│  CancelResponse│
│  Hyperliquid account state │  info.user_state()     │  AccountState │
│  EVM tx broadcast          │  w3.eth.send_raw_tx()  │  TxResponse   │
│  EVM tx receipt (mined)    │  wait_for_receipt()    │  TxReceipt    │
│  x402 /verify              │  POST /verify          │  X402Verify   │
│  x402 /settle              │  POST /settle          │  X402Settle   │
└─────────────────────────────────────────────────────────────────────┘

Usage:
    from responses import FillResponse, TxReceipt, X402Settle

    # Parse a raw Hyperliquid response
    fill = FillResponse.from_hl_response(raw_dict)
    print(fill.summary())

    # Parse a Web3 receipt
    receipt = TxReceipt.from_web3_receipt(raw_receipt)
    print(receipt.explorer_url("sepolia"))
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Optional, Any


# ======================================================================
# Enums
# ======================================================================

class ResponseStatus(str, Enum):
    SUCCESS  = "success"
    FAILED   = "failed"
    PENDING  = "pending"
    DRY_RUN  = "dry_run"
    REVERTED = "reverted"


# ======================================================================
# Base
# ======================================================================

@dataclass
class BaseResponse:
    status: ResponseStatus
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    raw: Optional[dict] = field(default=None, repr=False)

    def is_ok(self) -> bool:
        return self.status == ResponseStatus.SUCCESS

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("raw", None)   # never serialise raw in output
        return d

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)

    def summary(self) -> str:
        raise NotImplementedError


# ======================================================================
# Hyperliquid — Order Fill
# ======================================================================

@dataclass
class FillResponse(BaseResponse):
    """
    Response from a Hyperliquid market_open() or order() call.

    Where it comes from:
        result = exchange.market_open(symbol, is_buy, size, slippage=0.001)
        fill   = FillResponse.from_hl_response(result)

    Raw shape (Hyperliquid SDK):
        {
          "status": "ok",
          "response": {
            "type": "order",
            "data": {
              "statuses": [
                {
                  "filled": { "totalSz": "0.001", "avgPx": "65000.0", "oid": 12345 }
                  OR
                  "resting": { "oid": 12345 }
                  OR
                  "error": "some error string"
                }
              ]
            }
          }
        }
    """
    order_id:     Optional[str]   = None
    filled_size:  Optional[float] = None
    filled_price: Optional[float] = None
    order_type:   str             = ""    # "market_entry", "stop_loss", "take_profit"
    direction:    str             = ""    # "LONG" or "SHORT"
    symbol:       str             = ""
    error:        Optional[str]   = None

    @classmethod
    def from_hl_response(
        cls,
        raw: dict,
        order_type: str = "",
        direction: str = "",
        symbol: str = "",
    ) -> "FillResponse":
        """Parse a raw Hyperliquid SDK response into a FillResponse."""
        if raw.get("status") != "ok":
            return cls(
                status=ResponseStatus.FAILED,
                order_type=order_type,
                direction=direction,
                symbol=symbol,
                error=str(raw),
                raw=raw,
            )

        statuses = (
            raw.get("response", {})
               .get("data", {})
               .get("statuses", [{}])
        )
        first = statuses[0] if statuses else {}

        # Error inside statuses
        if "error" in first:
            return cls(
                status=ResponseStatus.FAILED,
                order_type=order_type,
                direction=direction,
                symbol=symbol,
                error=first["error"],
                raw=raw,
            )

        filled = first.get("filled", {})
        resting = first.get("resting", {})

        filled_size  = float(filled.get("totalSz", 0)) if filled else None
        filled_price = float(filled.get("avgPx", 0))   if filled else None
        order_id     = str(
            filled.get("oid") or resting.get("oid") or ""
        )

        return cls(
            status=ResponseStatus.SUCCESS,
            order_id=order_id,
            filled_size=filled_size,
            filled_price=filled_price,
            order_type=order_type,
            direction=direction,
            symbol=symbol,
            raw=raw,
        )

    @classmethod
    def dry_run(cls, order_type: str, direction: str, symbol: str,
                mock_price: float, size: float) -> "FillResponse":
        """Create a dry-run fill response with mock values."""
        import time
        return cls(
            status=ResponseStatus.DRY_RUN,
            order_id=f"dry-{int(time.time())}",
            filled_size=size,
            filled_price=mock_price,
            order_type=order_type,
            direction=direction,
            symbol=symbol,
        )

    def summary(self) -> str:
        if self.status == ResponseStatus.DRY_RUN:
            return (
                f"[DRY RUN] {self.order_type} {self.direction} {self.symbol} | "
                f"size={self.filled_size} @ ${self.filled_price:,.2f}"
            )
        if not self.is_ok():
            return f"[FAILED] {self.order_type} {self.direction} — {self.error}"
        return (
            f"[FILLED] {self.order_type} {self.direction} {self.symbol} | "
            f"OID={self.order_id} | "
            f"size={self.filled_size} @ ${self.filled_price:,.2f}"
        )


# ======================================================================
# Hyperliquid — Cancel
# ======================================================================

@dataclass
class CancelResponse(BaseResponse):
    """
    Response from exchange.bulk_cancel().

    Where it comes from:
        result = exchange.bulk_cancel([{"coin": "BTC", "oid": 123}])
        cancel = CancelResponse.from_hl_response(result)
    """
    cancelled_count: int          = 0
    failed_count:    int          = 0
    error:           Optional[str] = None

    @classmethod
    def from_hl_response(cls, raw: Any) -> "CancelResponse":
        if isinstance(raw, dict) and raw.get("status") == "ok":
            return cls(status=ResponseStatus.SUCCESS, cancelled_count=1, raw=raw)
        return cls(
            status=ResponseStatus.FAILED,
            error=str(raw),
            raw=raw if isinstance(raw, dict) else None,
        )

    def summary(self) -> str:
        if self.is_ok():
            return f"[CANCELLED] {self.cancelled_count} order(s) cancelled."
        return f"[CANCEL FAILED] {self.error}"


# ======================================================================
# Hyperliquid — Account State
# ======================================================================

@dataclass
class AccountState(BaseResponse):
    """
    Parsed account state from info.user_state().

    Where it comes from:
        raw   = info.user_state(wallet_address)
        state = AccountState.from_hl_response(raw)
    """
    wallet_address:   str   = ""
    account_value:    float = 0.0   # total equity in USD
    margin_used:      float = 0.0
    free_collateral:  float = 0.0
    unrealized_pnl:   float = 0.0
    open_position_count: int = 0

    @classmethod
    def from_hl_response(cls, raw: dict, wallet_address: str = "") -> "AccountState":
        try:
            ms = raw.get("marginSummary", {})
            positions = [
                p for p in raw.get("assetPositions", [])
                if float(p.get("position", {}).get("szi", 0)) != 0
            ]
            return cls(
                status=ResponseStatus.SUCCESS,
                wallet_address=wallet_address,
                account_value=float(ms.get("accountValue", 0)),
                margin_used=float(ms.get("totalMarginUsed", 0)),
                free_collateral=float(ms.get("withdrawable", 0)),
                unrealized_pnl=float(ms.get("totalUnrealizedPnl", 0)),
                open_position_count=len(positions),
                raw=raw,
            )
        except Exception as e:
            return cls(status=ResponseStatus.FAILED, error=str(e))  # type: ignore

    def summary(self) -> str:
        return (
            f"[ACCOUNT] {self.wallet_address[:10]}... | "
            f"Equity=${self.account_value:,.2f} | "
            f"Free=${self.free_collateral:,.2f} | "
            f"uPnL=${self.unrealized_pnl:,.2f} | "
            f"Positions={self.open_position_count}"
        )


# ======================================================================
# EVM — Transaction Broadcast
# ======================================================================

@dataclass
class TxResponse(BaseResponse):
    """
    Response immediately after broadcasting an EVM transaction.
    At this point the tx is in the mempool but NOT yet mined.

    Where it comes from:
        tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        resp    = TxResponse.from_hash(tx_hash.hex(), chain_id=11155111)
    """
    tx_hash:  str = ""
    chain_id: int = 0
    error:    Optional[str] = None

    @classmethod
    def from_hash(cls, tx_hash: str, chain_id: int = 0) -> "TxResponse":
        return cls(
            status=ResponseStatus.PENDING,
            tx_hash=tx_hash,
            chain_id=chain_id,
        )

    @classmethod
    def failed(cls, error: str) -> "TxResponse":
        return cls(status=ResponseStatus.FAILED, error=error)

    @classmethod
    def dry_run(cls, chain_id: int = 0) -> "TxResponse":
        return cls(
            status=ResponseStatus.DRY_RUN,
            tx_hash="0x" + "0" * 64,
            chain_id=chain_id,
        )

    def explorer_url(self, network: str = "sepolia") -> str:
        """Return a block explorer URL for this transaction."""
        explorers = {
            "mainnet":      "https://etherscan.io/tx/",
            "sepolia":      "https://sepolia.etherscan.io/tx/",
            "base":         "https://basescan.org/tx/",
            "base-sepolia": "https://sepolia.basescan.org/tx/",
        }
        base = explorers.get(network, "https://sepolia.etherscan.io/tx/")
        return f"{base}{self.tx_hash}"

    def summary(self) -> str:
        if self.status == ResponseStatus.DRY_RUN:
            return f"[DRY RUN] TX not broadcast (dry_run=true)"
        if not self.is_ok() and self.status != ResponseStatus.PENDING:
            return f"[TX FAILED] {self.error}"
        return f"[TX PENDING] hash={self.tx_hash[:20]}... | chain={self.chain_id}"


# ======================================================================
# EVM — Transaction Receipt (mined)
# ======================================================================

@dataclass
class TxReceipt(BaseResponse):
    """
    Full transaction receipt after a tx is mined on-chain.

    Where it comes from:
        raw_receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
        receipt     = TxReceipt.from_web3_receipt(raw_receipt)

    The receipt is the FINAL confirmation that a transaction succeeded or
    was reverted. status=1 means success, status=0 means reverted.
    """
    tx_hash:          str   = ""
    block_number:     int   = 0
    block_hash:       str   = ""
    gas_used:         int   = 0
    effective_gas_price: int = 0
    from_address:     str   = ""
    to_address:       str   = ""
    contract_address: Optional[str] = None   # set if this was a deployment
    on_chain_status:  int   = 0              # 1 = success, 0 = reverted
    logs:             list  = field(default_factory=list)
    error:            Optional[str] = None

    @classmethod
    def from_web3_receipt(cls, raw: dict) -> "TxReceipt":
        """Parse a Web3.py transaction receipt dict."""
        try:
            on_chain_status = int(raw.get("status", 0))
            resp_status = (
                ResponseStatus.SUCCESS if on_chain_status == 1
                else ResponseStatus.REVERTED
            )
            tx_hash = raw.get("transactionHash", b"")
            if isinstance(tx_hash, bytes):
                tx_hash = "0x" + tx_hash.hex()

            block_hash = raw.get("blockHash", b"")
            if isinstance(block_hash, bytes):
                block_hash = "0x" + block_hash.hex()

            return cls(
                status=resp_status,
                tx_hash=tx_hash,
                block_number=int(raw.get("blockNumber", 0)),
                block_hash=block_hash,
                gas_used=int(raw.get("gasUsed", 0)),
                effective_gas_price=int(raw.get("effectiveGasPrice", 0)),
                from_address=raw.get("from", ""),
                to_address=raw.get("to", "") or "",
                contract_address=raw.get("contractAddress"),
                on_chain_status=on_chain_status,
                logs=raw.get("logs", []),
                raw=raw,
            )
        except Exception as e:
            return cls(status=ResponseStatus.FAILED, error=str(e))

    def gas_cost_eth(self) -> float:
        """Return the gas cost of this transaction in ETH."""
        return (self.gas_used * self.effective_gas_price) / 1e18

    def explorer_url(self, network: str = "sepolia") -> str:
        explorers = {
            "mainnet":      "https://etherscan.io/tx/",
            "sepolia":      "https://sepolia.etherscan.io/tx/",
            "base":         "https://basescan.org/tx/",
            "base-sepolia": "https://sepolia.basescan.org/tx/",
        }
        base = explorers.get(network, "https://sepolia.etherscan.io/tx/")
        return f"{base}{self.tx_hash}"

    def summary(self) -> str:
        if self.status == ResponseStatus.REVERTED:
            return (
                f"[REVERTED] hash={self.tx_hash[:20]}... | "
                f"block={self.block_number} | gas_used={self.gas_used}"
            )
        if not self.is_ok():
            return f"[RECEIPT ERROR] {self.error}"
        deployed = f" | deployed={self.contract_address}" if self.contract_address else ""
        return (
            f"[CONFIRMED] hash={self.tx_hash[:20]}... | "
            f"block={self.block_number} | "
            f"gas={self.gas_used} | "
            f"cost={self.gas_cost_eth():.8f} ETH"
            f"{deployed}"
        )


# ======================================================================
# x402 — Verify
# ======================================================================

@dataclass
class X402Verify(BaseResponse):
    """
    Response from POST https://facilitator.heyelsa.build/verify

    Where it comes from:
        resp   = requests.post(f"{X402_URL}/verify", json=body)
        verify = X402Verify.from_response(resp.json())

    Raw shape:
        {
          "scheme":  "exact",
          "network": "base-sepolia",
          "isValid": true,
          "payer":   "0x..."
        }
        OR on failure:
        {
          "isValid":       false,
          "invalidReason": "invalid_authorization_signature"
        }
    """
    scheme:         str            = ""
    network:        str            = ""
    is_valid:       bool           = False
    payer:          Optional[str]  = None
    invalid_reason: Optional[str]  = None

    @classmethod
    def from_response(cls, raw: dict) -> "X402Verify":
        is_valid = raw.get("isValid", False)
        return cls(
            status=ResponseStatus.SUCCESS if is_valid else ResponseStatus.FAILED,
            scheme=raw.get("scheme", ""),
            network=raw.get("network", ""),
            is_valid=is_valid,
            payer=raw.get("payer"),
            invalid_reason=raw.get("invalidReason"),
            raw=raw,
        )

    def summary(self) -> str:
        if self.is_valid:
            return (
                f"[X402 VERIFIED] ✅ network={self.network} | "
                f"payer={self.payer}"
            )
        return (
            f"[X402 INVALID] ❌ network={self.network} | "
            f"reason={self.invalid_reason}"
        )


# ======================================================================
# x402 — Settle
# ======================================================================

@dataclass
class X402Settle(BaseResponse):
    """
    Response from POST https://facilitator.heyelsa.build/settle

    Where it comes from:
        resp   = requests.post(f"{X402_URL}/settle", json=body)
        settle = X402Settle.from_response(resp.json())

    Raw shape:
        {
          "scheme":      "exact",
          "network":     "base-sepolia",
          "success":     true,
          "transaction": "0x..."
        }
        OR on failure:
        {
          "success":     false,
          "errorReason": "invalid_authorization_signature"
        }
    """
    scheme:       str            = ""
    network:      str            = ""
    success:      bool           = False
    tx_hash:      Optional[str]  = None
    error_reason: Optional[str]  = None

    @classmethod
    def from_response(cls, raw: dict) -> "X402Settle":
        success = raw.get("success", False)
        return cls(
            status=ResponseStatus.SUCCESS if success else ResponseStatus.FAILED,
            scheme=raw.get("scheme", ""),
            network=raw.get("network", ""),
            success=success,
            tx_hash=raw.get("transaction"),
            error_reason=raw.get("errorReason"),
            raw=raw,
        )

    def explorer_url(self) -> Optional[str]:
        """Return Base explorer URL for the settlement transaction."""
        if not self.tx_hash:
            return None
        if "sepolia" in self.network:
            return f"https://sepolia.basescan.org/tx/{self.tx_hash}"
        return f"https://basescan.org/tx/{self.tx_hash}"

    def summary(self) -> str:
        if self.success and self.tx_hash:
            return (
                f"[X402 SETTLED] ✅ network={self.network} | "
                f"tx={self.tx_hash[:20]}... | "
                f"explorer={self.explorer_url()}"
            )
        return (
            f"[X402 SETTLE FAILED] ❌ network={self.network} | "
            f"reason={self.error_reason}"
        )


# ======================================================================
# Composite — Full Trade Response
# ======================================================================

@dataclass
class TradeResponse:
    """
    Composite response for a complete Hyperliquid trade lifecycle:
    entry fill + stop-loss placement + take-profit placement.

    Returned by controller._execute_trade() so callers have one object
    with the full picture.
    """
    trade_id:   str
    entry:      FillResponse
    stop_loss:  FillResponse
    take_profit: FillResponse

    @property
    def all_ok(self) -> bool:
        return (
            self.entry.is_ok() or self.entry.status == ResponseStatus.DRY_RUN
        )

    def summary(self) -> str:
        lines = [
            f"Trade ID : {self.trade_id}",
            f"Entry    : {self.entry.summary()}",
            f"SL       : {self.stop_loss.summary()}",
            f"TP       : {self.take_profit.summary()}",
        ]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "trade_id":   self.trade_id,
            "entry":      self.entry.to_dict(),
            "stop_loss":  self.stop_loss.to_dict(),
            "take_profit": self.take_profit.to_dict(),
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)
