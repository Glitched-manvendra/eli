"""
execution.py
------------
Handles all order execution against the Hyperliquid REST API.

Responsibilities:
- Place market orders (entry).
- Place limit orders (TP/SL as reduce-only orders).
- Cancel open orders.
- Query open positions and account equity.
- Wrap Hyperliquid SDK calls with error handling and logging.
"""

import logging
import time
from dataclasses import dataclass
from typing import Optional

from config import Config
from strategy_flip import Direction

logger = logging.getLogger(__name__)

# Hyperliquid Python SDK imports
try:
    from hyperliquid.exchange import Exchange
    from hyperliquid.info import Info
    from hyperliquid.utils import constants
    import eth_account
    HL_SDK_AVAILABLE = True
except ImportError:
    logger.warning("[Execution] hyperliquid-python-sdk not installed. Running in mock mode.")
    HL_SDK_AVAILABLE = False


@dataclass
class OrderResult:
    success: bool
    order_id: Optional[str]
    filled_price: Optional[float]
    filled_size: Optional[float]
    error: Optional[str] = None
    raw_response: Optional[dict] = None


@dataclass
class Position:
    symbol: str
    direction: Direction
    size: float
    entry_price: float
    unrealized_pnl: float
    leverage: float


class ExecutionEngine:
    """
    Wraps Hyperliquid SDK for order placement and account queries.
    Falls back to mock/dry-run mode if SDK is unavailable or DRY_RUN=true.
    """

    def __init__(self, config: Config, data_feed=None):
        self.config = config
        self.dry_run = config.DRY_RUN
        self._exchange: Optional[object] = None
        self._info: Optional[object] = None
        self._wallet_address = config.HL_WALLET_ADDRESS
        self._data_feed = data_feed  # used for live price in dry-run mode

        if not self.dry_run and HL_SDK_AVAILABLE:
            self._init_sdk()
        else:
            mode = "DRY RUN" if self.dry_run else "MOCK (SDK missing)"
            logger.warning(f"[Execution] Running in {mode} mode — no real orders will be placed.")

    # ------------------------------------------------------------------
    # SDK Initialization
    # ------------------------------------------------------------------

    def _init_sdk(self) -> None:
        """Initialize Hyperliquid SDK with wallet credentials."""
        try:
            account = eth_account.Account.from_key(self.config.HL_API_SECRET)
            self._info = Info(self.config.HL_REST_URL, skip_ws=True)
            self._exchange = Exchange(
                account,
                self.config.HL_REST_URL,
                account_address=self.config.HL_WALLET_ADDRESS,
            )
            logger.info(f"[Execution] Hyperliquid SDK initialized. Wallet: {self.config.HL_WALLET_ADDRESS[:8]}...")
        except Exception as e:
            logger.error(f"[Execution] SDK initialization failed: {e}")
            self._exchange = None
            self._info = None

    # ------------------------------------------------------------------
    # Account Queries
    # ------------------------------------------------------------------

    def get_account_equity(self) -> float:
        """Return current account equity in USD."""
        if self.dry_run or not self._info:
            logger.debug("[Execution] Mock equity: $10,000.00")
            return 10_000.0

        try:
            state = self._info.user_state(self._wallet_address)
            equity = float(state.get("marginSummary", {}).get("accountValue", 0))
            logger.debug(f"[Execution] Account equity: ${equity:.2f}")
            return equity
        except Exception as e:
            logger.error(f"[Execution] Failed to fetch account equity: {e}")
            return 0.0

    def get_open_positions(self) -> list[Position]:
        """Return list of currently open positions."""
        if self.dry_run or not self._info:
            return []

        try:
            state = self._info.user_state(self._wallet_address)
            positions = []
            for pos in state.get("assetPositions", []):
                p = pos.get("position", {})
                size = float(p.get("szi", 0))
                if size == 0:
                    continue
                direction = Direction.LONG if size > 0 else Direction.SHORT
                positions.append(Position(
                    symbol=p.get("coin", ""),
                    direction=direction,
                    size=abs(size),
                    entry_price=float(p.get("entryPx", 0)),
                    unrealized_pnl=float(p.get("unrealizedPnl", 0)),
                    leverage=float(p.get("leverage", {}).get("value", 1)),
                ))
            return positions
        except Exception as e:
            logger.error(f"[Execution] Failed to fetch positions: {e}")
            return []

    def get_open_position_count(self) -> int:
        return len(self.get_open_positions())

    # ------------------------------------------------------------------
    # Order Placement
    # ------------------------------------------------------------------

    def set_leverage(self, leverage: int) -> bool:
        """Set leverage for the trading symbol."""
        if self.dry_run or not self._exchange:
            logger.info(f"[Execution] [DRY RUN] Set leverage {leverage}x for {self.config.SYMBOL}")
            return True
        try:
            result = self._exchange.update_leverage(leverage, self.config.SYMBOL, is_cross=True)
            logger.info(f"[Execution] Leverage set to {leverage}x for {self.config.SYMBOL}")
            return True
        except Exception as e:
            logger.error(f"[Execution] Failed to set leverage: {e}")
            return False

    def place_market_order(
        self,
        direction: Direction,
        size_contracts: float,
    ) -> OrderResult:
        """
        Place a market order.

        Args:
            direction: LONG or SHORT.
            size_contracts: Number of contracts to trade.

        Returns:
            OrderResult with fill details.
        """
        is_buy = direction == Direction.LONG
        action_str = "BUY" if is_buy else "SELL"

        if self.dry_run or not self._exchange:
            # Use live price from data feed if available, else fall back to last REST candle close
            mock_price = 0.0
            if self._data_feed is not None:
                mock_price = self._data_feed.get_latest_price() or 0.0
            if mock_price <= 0:
                logger.warning("[Execution] [DRY RUN] Could not get live price — using 0.0 as fill price.")
            logger.info(
                f"[Execution] [DRY RUN] MARKET {action_str} {size_contracts:.6f} {self.config.SYMBOL} "
                f"@ ~${mock_price:,.2f}"
            )
            return OrderResult(
                success=True,
                order_id=f"dry-run-{int(time.time())}",
                filled_price=mock_price,
                filled_size=size_contracts,
            )

        try:
            result = self._exchange.market_open(
                self.config.SYMBOL,
                is_buy,
                size_contracts,
                slippage=0.001,  # 0.1% max slippage
            )
            logger.info(f"[Execution] Market order response: {result}")

            if result.get("status") == "ok":
                statuses = result.get("response", {}).get("data", {}).get("statuses", [{}])
                fill = statuses[0] if statuses else {}
                filled_price = float(fill.get("filled", {}).get("avgPx", 0))
                filled_size = float(fill.get("filled", {}).get("totalSz", 0))
                order_id = str(fill.get("resting", {}).get("oid", fill.get("filled", {}).get("oid", "")))

                logger.info(
                    f"[Execution] ✅ Market {action_str} filled: "
                    f"{filled_size:.6f} @ ${filled_price:,.2f} | OID={order_id}"
                )
                return OrderResult(
                    success=True,
                    order_id=order_id,
                    filled_price=filled_price,
                    filled_size=filled_size,
                    raw_response=result,
                )
            else:
                error = str(result)
                logger.error(f"[Execution] Market order failed: {error}")
                return OrderResult(success=False, order_id=None, filled_price=None,
                                   filled_size=None, error=error)

        except Exception as e:
            logger.error(f"[Execution] Market order exception: {e}")
            return OrderResult(success=False, order_id=None, filled_price=None,
                               filled_size=None, error=str(e))

    def place_stop_loss(
        self,
        direction: Direction,
        size_contracts: float,
        stop_price: float,
    ) -> OrderResult:
        """
        Place a stop-loss order (reduce-only).
        For a LONG position, SL is a SELL stop.
        For a SHORT position, SL is a BUY stop.
        """
        is_buy = direction == Direction.SHORT  # close long = sell, close short = buy
        action_str = "SL-SELL" if direction == Direction.LONG else "SL-BUY"

        if self.dry_run or not self._exchange:
            logger.info(
                f"[Execution] [DRY RUN] {action_str} stop @ ${stop_price:,.2f} "
                f"size={size_contracts:.6f}"
            )
            return OrderResult(
                success=True,
                order_id=f"dry-sl-{int(time.time())}",
                filled_price=None,
                filled_size=size_contracts,
            )

        try:
            order_type = {
                "trigger": {
                    "triggerPx": stop_price,
                    "isMarket": True,
                    "tpsl": "sl",
                }
            }
            result = self._exchange.order(
                self.config.SYMBOL,
                is_buy,
                size_contracts,
                stop_price,
                order_type,
                reduce_only=True,
            )
            logger.info(f"[Execution] Stop-loss placed @ ${stop_price:,.2f}: {result}")
            return OrderResult(
                success=result.get("status") == "ok",
                order_id=str(result),
                filled_price=None,
                filled_size=size_contracts,
                raw_response=result,
            )
        except Exception as e:
            logger.error(f"[Execution] Stop-loss placement failed: {e}")
            return OrderResult(success=False, order_id=None, filled_price=None,
                               filled_size=None, error=str(e))

    def place_take_profit(
        self,
        direction: Direction,
        size_contracts: float,
        tp_price: float,
    ) -> OrderResult:
        """
        Place a take-profit limit order (reduce-only).
        """
        is_buy = direction == Direction.SHORT  # close long = sell, close short = buy
        action_str = "TP-SELL" if direction == Direction.LONG else "TP-BUY"

        if self.dry_run or not self._exchange:
            logger.info(
                f"[Execution] [DRY RUN] {action_str} limit @ ${tp_price:,.2f} "
                f"size={size_contracts:.6f}"
            )
            return OrderResult(
                success=True,
                order_id=f"dry-tp-{int(time.time())}",
                filled_price=None,
                filled_size=size_contracts,
            )

        try:
            order_type = {
                "trigger": {
                    "triggerPx": tp_price,
                    "isMarket": False,
                    "tpsl": "tp",
                }
            }
            result = self._exchange.order(
                self.config.SYMBOL,
                is_buy,
                size_contracts,
                tp_price,
                order_type,
                reduce_only=True,
            )
            logger.info(f"[Execution] Take-profit placed @ ${tp_price:,.2f}: {result}")
            return OrderResult(
                success=result.get("status") == "ok",
                order_id=str(result),
                filled_price=None,
                filled_size=size_contracts,
                raw_response=result,
            )
        except Exception as e:
            logger.error(f"[Execution] Take-profit placement failed: {e}")
            return OrderResult(success=False, order_id=None, filled_price=None,
                               filled_size=None, error=str(e))

    def cancel_all_orders(self) -> bool:
        """Cancel all open orders for the trading symbol."""
        if self.dry_run or not self._exchange:
            logger.info(f"[Execution] [DRY RUN] Cancel all orders for {self.config.SYMBOL}")
            return True

        try:
            open_orders = self._info.open_orders(self._wallet_address)
            symbol_orders = [o for o in open_orders if o.get("coin") == self.config.SYMBOL]

            if not symbol_orders:
                logger.debug("[Execution] No open orders to cancel.")
                return True

            cancels = [{"coin": o["coin"], "oid": o["oid"]} for o in symbol_orders]
            result = self._exchange.bulk_cancel(cancels)
            logger.info(f"[Execution] Cancelled {len(cancels)} orders: {result}")
            return True
        except Exception as e:
            logger.error(f"[Execution] Cancel all orders failed: {e}")
            return False

    def close_position(self, direction: Direction, size_contracts: float) -> OrderResult:
        """Close an existing position with a market order."""
        close_direction = Direction.SHORT if direction == Direction.LONG else Direction.LONG
        logger.info(f"[Execution] Closing {direction.value} position: {size_contracts:.6f} contracts")
        return self.place_market_order(close_direction, size_contracts)
