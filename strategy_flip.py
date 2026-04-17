"""
strategy_flip.py
----------------
Implements the Momentum Flip strategy using RSI + MACD.

Signal Logic:
- LONG  signal: RSI crosses UP through oversold threshold (30) AND MACD histogram flips positive.
- SHORT signal: RSI crosses DOWN through overbought threshold (70) AND MACD histogram flips negative.
- Multi-level confirmation: 1h trend filter must agree with 15m signal direction.
- Entry trigger: 5m candle confirms the flip after 15m signal fires.

Outputs a SignalResult dataclass with direction, confidence, and metadata.
"""

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

import pandas as pd
import pandas_ta as ta
import numpy as np

from config import Config

logger = logging.getLogger(__name__)


class Direction(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    HOLD = "HOLD"


@dataclass
class SignalResult:
    direction: Direction
    entry_price: float
    stop_loss_price: float
    take_profit_price: float
    confidence: float          # 0.0 – 1.0
    timeframe: int             # primary timeframe that fired
    rsi_value: float
    macd_histogram: float
    macd_prev_histogram: float
    trend_aligned: bool
    timestamp: Optional[pd.Timestamp] = None
    notes: str = ""

    def is_actionable(self) -> bool:
        return self.direction != Direction.HOLD and self.trend_aligned and self.confidence >= 0.6


@dataclass
class IndicatorSnapshot:
    rsi: float
    rsi_prev: float          # RSI value of the previous candle (for crossover detection)
    macd_line: float
    macd_signal: float
    macd_histogram: float
    macd_prev_histogram: float
    close: float
    timestamp: Optional[pd.Timestamp] = None


class MomentumFlipStrategy:
    """
    Detects momentum flip signals using RSI + MACD across multiple timeframes.

    Timeframe hierarchy:
    - Filter TF  (e.g. 1h)  → determines overall trend bias.
    - Primary TF (e.g. 15m) → fires the momentum flip signal.
    - Entry TF   (e.g. 5m)  → confirms entry timing.
    """

    def __init__(self, config: Config):
        self.config = config
        self._last_signal: Optional[SignalResult] = None
        self._primary_signal_pending = False  # True when 15m fired, waiting for 5m confirm

    # ------------------------------------------------------------------
    # Indicator Computation
    # ------------------------------------------------------------------

    def _compute_indicators(self, df: pd.DataFrame) -> Optional[IndicatorSnapshot]:
        """
        Compute RSI and MACD on a candle DataFrame.
        Returns None if not enough data.
        """
        min_required = max(self.config.MACD_SLOW + self.config.MACD_SIGNAL,
                           self.config.RSI_PERIOD) + 5

        if df is None or df.empty or len(df) < min_required:
            logger.debug(f"[Strategy] Not enough candles ({len(df) if df is not None else 0} < {min_required})")
            return None

        close = df["close"].astype(float)

        # RSI
        rsi_series = ta.rsi(close, length=self.config.RSI_PERIOD)
        if rsi_series is None or rsi_series.dropna().empty:
            return None

        # MACD
        macd_df = ta.macd(
            close,
            fast=self.config.MACD_FAST,
            slow=self.config.MACD_SLOW,
            signal=self.config.MACD_SIGNAL
        )
        if macd_df is None or macd_df.empty:
            return None

        hist_col = [c for c in macd_df.columns if "h" in c.lower()]
        line_col = [c for c in macd_df.columns if "macd" in c.lower() and "h" not in c.lower() and "s" not in c.lower()]
        sig_col  = [c for c in macd_df.columns if "signal" in c.lower() or (len(c) > 4 and c.endswith("s"))]

        if not hist_col or not line_col:
            return None

        hist = macd_df[hist_col[0]].dropna()
        line = macd_df[line_col[0]].dropna()
        sig  = macd_df[sig_col[0]].dropna() if sig_col else pd.Series(dtype=float)

        rsi_clean = rsi_series.dropna()
        if len(hist) < 2 or len(rsi_clean) < 2:
            return None

        return IndicatorSnapshot(
            rsi=float(rsi_clean.iloc[-1]),
            rsi_prev=float(rsi_clean.iloc[-2]),
            macd_line=float(line.iloc[-1]),
            macd_signal=float(sig.iloc[-1]) if not sig.empty else 0.0,
            macd_histogram=float(hist.iloc[-1]),
            macd_prev_histogram=float(hist.iloc[-2]),
            close=float(close.iloc[-1]),
            timestamp=df.index[-1] if not df.empty else None,
        )

    # ------------------------------------------------------------------
    # Flip Detection
    # ------------------------------------------------------------------

    def _detect_flip(self, snap: IndicatorSnapshot) -> Direction:
        """
        Core flip logic:
        - LONG:  RSI crosses UP through the oversold threshold (prev < 30, now >= 30)
                 AND MACD histogram flips from negative to positive.
        - SHORT: RSI crosses DOWN through the overbought threshold (prev > 70, now <= 70)
                 AND MACD histogram flips from positive to negative.
        """
        # True crossover: previous candle was on one side, current is on the other
        rsi_cross_up   = snap.rsi_prev < self.config.RSI_OVERSOLD  and snap.rsi >= self.config.RSI_OVERSOLD
        rsi_cross_down = snap.rsi_prev > self.config.RSI_OVERBOUGHT and snap.rsi <= self.config.RSI_OVERBOUGHT
        macd_flip_up   = snap.macd_prev_histogram < 0 and snap.macd_histogram >= 0
        macd_flip_down = snap.macd_prev_histogram > 0 and snap.macd_histogram <= 0

        if rsi_cross_up and macd_flip_up:
            return Direction.LONG
        if rsi_cross_down and macd_flip_down:
            return Direction.SHORT
        return Direction.HOLD

    def _get_trend_bias(self, filter_df: pd.DataFrame) -> Direction:
        """
        Determine the higher-timeframe trend bias from the filter TF.
        Uses MACD histogram sign as a simple trend proxy.
        """
        snap = self._compute_indicators(filter_df)
        if snap is None:
            return Direction.HOLD
        if snap.macd_histogram > 0:
            return Direction.LONG
        if snap.macd_histogram < 0:
            return Direction.SHORT
        return Direction.HOLD

    def _compute_confidence(self, snap: IndicatorSnapshot, direction: Direction) -> float:
        """
        Score signal confidence 0.0–1.0 based on indicator strength.
        """
        score = 0.5  # base

        if direction == Direction.LONG:
            # Stronger oversold = higher confidence
            rsi_score = max(0.0, (self.config.RSI_OVERSOLD - snap.rsi) / self.config.RSI_OVERSOLD)
            # Larger histogram flip = higher confidence
            hist_score = min(1.0, abs(snap.macd_histogram) / 0.01) if snap.macd_histogram != 0 else 0.0
            score = 0.5 + (rsi_score * 0.3) + (hist_score * 0.2)

        elif direction == Direction.SHORT:
            rsi_score = max(0.0, (snap.rsi - self.config.RSI_OVERBOUGHT) / (100 - self.config.RSI_OVERBOUGHT))
            hist_score = min(1.0, abs(snap.macd_histogram) / 0.01) if snap.macd_histogram != 0 else 0.0
            score = 0.5 + (rsi_score * 0.3) + (hist_score * 0.2)

        return round(min(1.0, max(0.0, score)), 3)

    def _build_signal(
        self,
        direction: Direction,
        snap: IndicatorSnapshot,
        trend_aligned: bool,
    ) -> SignalResult:
        """Construct a SignalResult with TP/SL levels."""
        sl_pct = self.config.STOP_LOSS_PCT / 100
        tp_pct = self.config.TAKE_PROFIT_PCT / 100
        price = snap.close

        if direction == Direction.LONG:
            sl = round(price * (1 - sl_pct), 6)
            tp = round(price * (1 + tp_pct), 6)
        else:
            sl = round(price * (1 + sl_pct), 6)
            tp = round(price * (1 - tp_pct), 6)

        confidence = self._compute_confidence(snap, direction)

        return SignalResult(
            direction=direction,
            entry_price=price,
            stop_loss_price=sl,
            take_profit_price=tp,
            confidence=confidence,
            timeframe=self.config.PRIMARY_TF,
            rsi_value=snap.rsi,
            macd_histogram=snap.macd_histogram,
            macd_prev_histogram=snap.macd_prev_histogram,
            trend_aligned=trend_aligned,
            timestamp=snap.timestamp,
            notes=f"RSI={snap.rsi:.2f} MACD_H={snap.macd_histogram:.6f} prev={snap.macd_prev_histogram:.6f}",
        )

    # ------------------------------------------------------------------
    # Public Interface
    # ------------------------------------------------------------------

    def evaluate(
        self,
        primary_df: pd.DataFrame,
        filter_df: pd.DataFrame,
        entry_df: pd.DataFrame,
    ) -> SignalResult:
        """
        Full multi-level signal evaluation.

        Args:
            primary_df: Candles for PRIMARY_TF (e.g. 15m) — signal source.
            filter_df:  Candles for FILTER_TF  (e.g. 1h)  — trend filter.
            entry_df:   Candles for ENTRY_TF   (e.g. 5m)  — entry confirmation.

        Returns:
            SignalResult with direction LONG, SHORT, or HOLD.
        """
        # Step 1: Compute indicators on primary TF
        primary_snap = self._compute_indicators(primary_df)
        if primary_snap is None:
            logger.debug("[Strategy] Primary TF indicators unavailable.")
            return self._hold_signal()

        # Step 2: Detect flip on primary TF
        primary_direction = self._detect_flip(primary_snap)
        if primary_direction == Direction.HOLD:
            self._primary_signal_pending = False
            return self._hold_signal()

        logger.info(
            f"[Strategy] Primary TF flip detected: {primary_direction.value} | "
            f"RSI={primary_snap.rsi:.2f} (prev={primary_snap.rsi_prev:.2f}) "
            f"MACD_H={primary_snap.macd_histogram:.6f} (prev={primary_snap.macd_prev_histogram:.6f})"
        )

        # Step 3: Check trend alignment on filter TF
        trend_bias = self._get_trend_bias(filter_df)
        trend_aligned = (trend_bias == primary_direction or trend_bias == Direction.HOLD)

        if not trend_aligned:
            logger.info(f"[Strategy] Signal {primary_direction.value} rejected — trend filter says {trend_bias.value}")
            return self._hold_signal()

        # Step 4: Confirm on entry TF
        entry_snap = self._compute_indicators(entry_df)
        if entry_snap is None:
            logger.debug("[Strategy] Entry TF indicators unavailable — skipping entry confirmation.")
            # Proceed without entry TF confirmation if data is missing
            signal = self._build_signal(primary_direction, primary_snap, trend_aligned)
            signal.notes += " [no entry TF confirm]"
            self._last_signal = signal
            return signal

        entry_direction = self._detect_flip(entry_snap)
        if entry_direction != primary_direction:
            logger.debug(f"[Strategy] Entry TF not confirming {primary_direction.value} — HOLD.")
            return self._hold_signal()

        # All levels aligned — build final signal
        signal = self._build_signal(primary_direction, primary_snap, trend_aligned)
        self._last_signal = signal

        logger.info(
            f"[Strategy] ✅ SIGNAL: {signal.direction.value} | "
            f"Entry={signal.entry_price} SL={signal.stop_loss_price} TP={signal.take_profit_price} | "
            f"Confidence={signal.confidence} | Trend={trend_bias.value}"
        )
        return signal

    def get_last_signal(self) -> Optional[SignalResult]:
        return self._last_signal

    @staticmethod
    def _hold_signal() -> SignalResult:
        return SignalResult(
            direction=Direction.HOLD,
            entry_price=0.0,
            stop_loss_price=0.0,
            take_profit_price=0.0,
            confidence=0.0,
            timeframe=0,
            rsi_value=0.0,
            macd_histogram=0.0,
            macd_prev_histogram=0.0,
            trend_aligned=False,
            notes="No flip detected.",
        )
