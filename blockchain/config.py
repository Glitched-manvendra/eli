"""
blockchain/config.py
--------------------
Single source of truth for all environment configuration.
Loads from .env file and validates required fields.

Covers:
- Wallet / private key
- RPC endpoints (Ethereum, Base, Hyperliquid)
- Contract addresses
- x402 facilitator settings
- Gas and transaction defaults
"""

import os
from dataclasses import dataclass, field
from typing import Optional
from dotenv import load_dotenv

load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))


class ConfigError(Exception):
    """Raised when a required config value is missing or invalid."""
    pass


def _get(key: str, default: Optional[str] = None, required: bool = False, cast=str):
    val = os.getenv(key, default)
    if required and not val:
        raise ConfigError(f"Required environment variable '{key}' is not set. Check your .env file.")
    if val is None:
        return None
    try:
        return cast(val)
    except (ValueError, TypeError) as e:
        raise ConfigError(f"Invalid value for {key}='{val}': {e}")


@dataclass
class BlockchainConfig:
    # ----------------------------------------------------------------
    # Wallet
    # ----------------------------------------------------------------
    PRIVATE_KEY: str                  # Raw hex private key (with or without 0x)
    WALLET_ADDRESS: str               # Derived or provided public address

    # ----------------------------------------------------------------
    # RPC Endpoints
    # ----------------------------------------------------------------
    RPC_URL: str                      # Primary RPC (Sepolia, Base, etc.)
    RPC_URL_FALLBACK: Optional[str]   # Fallback RPC if primary fails
    CHAIN_ID: int                     # EIP-155 chain ID

    # ----------------------------------------------------------------
    # Contract Addresses
    # ----------------------------------------------------------------
    CONTRACT_ADDRESS: Optional[str]   # Your deployed ERC-20 contract
    TOKEN_ADDRESS: Optional[str]      # External token contract (USDC, etc.)
    USDC_ADDRESS: Optional[str]       # USDC address on the active network

    # ----------------------------------------------------------------
    # x402 Facilitator (Elsa)
    # ----------------------------------------------------------------
    X402_FACILITATOR_URL: str         # https://facilitator.heyelsa.build
    X402_VERSION: int                 # Protocol version (1 or 2)
    X402_NETWORK: str                 # "base", "base-sepolia", etc.
    X402_SCHEME: str                  # "exact"

    # ----------------------------------------------------------------
    # Gas Settings
    # ----------------------------------------------------------------
    GAS_LIMIT_DEFAULT: int            # Default gas limit for txns
    GAS_PRICE_GWEI: Optional[float]   # Manual gas price (None = auto)
    MAX_FEE_PER_GAS_GWEI: Optional[float]   # EIP-1559 max fee
    MAX_PRIORITY_FEE_GWEI: Optional[float]  # EIP-1559 tip

    # ----------------------------------------------------------------
    # Logging
    # ----------------------------------------------------------------
    LOG_FILE_PATH: str
    LOG_LEVEL: str

    # ----------------------------------------------------------------
    # Behavior
    # ----------------------------------------------------------------
    DRY_RUN: bool                     # If True, build txns but don't broadcast

    @classmethod
    def from_env(cls) -> "BlockchainConfig":
        return cls(
            # Wallet
            PRIVATE_KEY=_get("PRIVATE_KEY", required=True),
            WALLET_ADDRESS=_get("WALLET_ADDRESS", default=""),

            # RPC
            RPC_URL=_get("RPC_URL", required=True),
            RPC_URL_FALLBACK=_get("RPC_URL_FALLBACK"),
            CHAIN_ID=_get("CHAIN_ID", default="11155111", cast=int),  # Sepolia default

            # Contracts
            CONTRACT_ADDRESS=_get("CONTRACT_ADDRESS"),
            TOKEN_ADDRESS=_get("TOKEN_ADDRESS"),
            USDC_ADDRESS=_get("USDC_ADDRESS"),

            # x402
            X402_FACILITATOR_URL=_get("X402_FACILITATOR_URL", default="https://facilitator.heyelsa.build"),
            X402_VERSION=_get("X402_VERSION", default="1", cast=int),
            X402_NETWORK=_get("X402_NETWORK", default="base-sepolia"),
            X402_SCHEME=_get("X402_SCHEME", default="exact"),

            # Gas
            GAS_LIMIT_DEFAULT=_get("GAS_LIMIT_DEFAULT", default="300000", cast=int),
            GAS_PRICE_GWEI=_get("GAS_PRICE_GWEI", cast=float),
            MAX_FEE_PER_GAS_GWEI=_get("MAX_FEE_PER_GAS_GWEI", cast=float),
            MAX_PRIORITY_FEE_GWEI=_get("MAX_PRIORITY_FEE_GWEI", cast=float),

            # Logging
            LOG_FILE_PATH=_get("BLOCKCHAIN_LOG_FILE", default="logs/blockchain.log"),
            LOG_LEVEL=_get("BLOCKCHAIN_LOG_LEVEL", default="INFO"),

            # Behavior
            DRY_RUN=_get("BLOCKCHAIN_DRY_RUN", default="true").lower() in ("true", "1", "yes"),
        )

    def private_key_normalized(self) -> str:
        """Return private key with 0x prefix."""
        pk = self.PRIVATE_KEY.strip()
        return pk if pk.startswith("0x") else f"0x{pk}"

    def summary(self) -> dict:
        """Return a safe (no secrets) config summary for logging."""
        return {
            "wallet": self.WALLET_ADDRESS[:10] + "..." if self.WALLET_ADDRESS else "not set",
            "rpc_url": self.RPC_URL,
            "chain_id": self.CHAIN_ID,
            "contract": self.CONTRACT_ADDRESS,
            "token": self.TOKEN_ADDRESS,
            "x402_network": self.X402_NETWORK,
            "dry_run": self.DRY_RUN,
        }
