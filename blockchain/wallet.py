"""
blockchain/wallet.py
--------------------
Wallet management — private key loading, address derivation,
signing transactions and messages, and nonce management.

Supports:
- Raw private key (from .env or passed directly).
- MetaMask-compatible key format (hex with/without 0x prefix).
- EIP-155 signed transactions.
- EIP-712 structured data signing (used by x402 / EIP-3009).
- Thread-safe nonce tracking to prevent nonce collisions.
"""

import threading
from typing import Optional, Union

from eth_account import Account
from eth_account.messages import encode_defunct, encode_typed_data
from eth_account.signers.local import LocalAccount
from web3 import Web3
from web3.types import TxParams

from blockchain.config import BlockchainConfig
from blockchain.logging_bc import get_logger


class WalletError(Exception):
    """Raised on wallet initialization or signing failures."""
    pass


class Wallet:
    """
    Manages a single Ethereum wallet derived from a private key.

    Usage:
        config = BlockchainConfig.from_env()
        wallet = Wallet(config)
        print(wallet.address)
        signed_tx = wallet.sign_transaction(tx_dict)
    """

    def __init__(self, config: BlockchainConfig):
        self.config = config
        self._log = get_logger(config.LOG_FILE_PATH, config.LOG_LEVEL)
        self._account: Optional[LocalAccount] = None
        self._w3: Optional[Web3] = None
        self._nonce_lock = threading.Lock()
        self._local_nonce: Optional[int] = None

        self._load()

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------

    def _load(self) -> None:
        """Load account from private key and connect to RPC."""
        try:
            pk = self.config.private_key_normalized()
            self._account = Account.from_key(pk)
        except Exception as e:
            raise WalletError(f"Failed to load private key: {e}") from e

        # Connect Web3
        self._w3 = self._connect_rpc()

        # Override address if explicitly set in config, else use derived
        if self.config.WALLET_ADDRESS:
            configured = Web3.to_checksum_address(self.config.WALLET_ADDRESS)
            derived = self._account.address
            if configured.lower() != derived.lower():
                raise WalletError(
                    f"WALLET_ADDRESS in config ({configured}) does not match "
                    f"address derived from PRIVATE_KEY ({derived}). Check your .env."
                )

        self._log.wallet_loaded(self._account.address, self.config.CHAIN_ID)

    def _connect_rpc(self) -> Web3:
        """Connect to the primary RPC, fall back to secondary if needed."""
        for url in filter(None, [self.config.RPC_URL, self.config.RPC_URL_FALLBACK]):
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 10}))
            if w3.is_connected():
                self._log.system("RPC_CONNECTED", {"url": url})
                return w3
            self._log.system("RPC_FAILED", {"url": url})

        raise WalletError(
            f"Could not connect to any RPC endpoint. "
            f"Tried: {self.config.RPC_URL}, {self.config.RPC_URL_FALLBACK}"
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def address(self) -> str:
        """Checksummed wallet address."""
        return self._account.address

    @property
    def w3(self) -> Web3:
        """Web3 instance connected to the configured RPC."""
        return self._w3

    # ------------------------------------------------------------------
    # Balance
    # ------------------------------------------------------------------

    def get_eth_balance(self) -> float:
        """Return native ETH balance in ether (float)."""
        try:
            wei = self._w3.eth.get_balance(self.address)
            eth = float(Web3.from_wei(wei, "ether"))
            self._log.balance_query(self.address, "ETH", str(eth), "ETH")
            return eth
        except Exception as e:
            self._log.error("get_eth_balance", e)
            raise

    # ------------------------------------------------------------------
    # Nonce Management
    # ------------------------------------------------------------------

    def get_nonce(self) -> int:
        """
        Return the next nonce for this wallet.
        Uses a local counter after the first fetch to handle rapid-fire txns.
        Thread-safe.
        """
        with self._nonce_lock:
            chain_nonce = self._w3.eth.get_transaction_count(self.address, "pending")
            if self._local_nonce is None or chain_nonce > self._local_nonce:
                self._local_nonce = chain_nonce
            nonce = self._local_nonce
            self._local_nonce += 1
            return nonce

    def reset_nonce(self) -> None:
        """Force-reset local nonce from chain (use after a failed txn)."""
        with self._nonce_lock:
            self._local_nonce = None

    # ------------------------------------------------------------------
    # Gas Estimation
    # ------------------------------------------------------------------

    def estimate_gas(self, tx: TxParams) -> int:
        """Estimate gas for a transaction, with a 20% safety buffer."""
        try:
            estimated = self._w3.eth.estimate_gas(tx)
            buffered = int(estimated * 1.2)
            return buffered
        except Exception as e:
            self._log.error("estimate_gas", e)
            return self.config.GAS_LIMIT_DEFAULT

    def get_gas_params(self) -> dict:
        """
        Return EIP-1559 gas parameters if supported, else legacy gas price.
        Respects manual overrides from config.
        """
        try:
            latest = self._w3.eth.get_block("latest")
            if "baseFeePerGas" in latest:
                # EIP-1559
                base_fee = latest["baseFeePerGas"]
                priority = Web3.to_wei(
                    self.config.MAX_PRIORITY_FEE_GWEI or 1.5, "gwei"
                )
                max_fee = Web3.to_wei(
                    self.config.MAX_FEE_PER_GAS_GWEI, "gwei"
                ) if self.config.MAX_FEE_PER_GAS_GWEI else (base_fee * 2 + priority)

                return {
                    "maxFeePerGas": max_fee,
                    "maxPriorityFeePerGas": priority,
                }
            else:
                # Legacy
                gas_price = (
                    Web3.to_wei(self.config.GAS_PRICE_GWEI, "gwei")
                    if self.config.GAS_PRICE_GWEI
                    else self._w3.eth.gas_price
                )
                return {"gasPrice": gas_price}
        except Exception as e:
            self._log.error("get_gas_params", e)
            return {"gasPrice": self._w3.eth.gas_price}

    # ------------------------------------------------------------------
    # Transaction Signing & Broadcasting
    # ------------------------------------------------------------------

    def build_transaction(self, to: str, value_wei: int = 0,
                          data: bytes = b"", gas: Optional[int] = None) -> TxParams:
        """Build a raw transaction dict ready for signing."""
        tx: TxParams = {
            "from": self.address,
            "to": Web3.to_checksum_address(to),
            "value": value_wei,
            "nonce": self.get_nonce(),
            "chainId": self.config.CHAIN_ID,
            "data": data,
        }
        tx.update(self.get_gas_params())
        tx["gas"] = gas or self.estimate_gas(tx)
        return tx

    def sign_transaction(self, tx: TxParams) -> object:
        """Sign a transaction dict. Returns a SignedTransaction object."""
        try:
            signed = self._account.sign_transaction(tx)
            return signed
        except Exception as e:
            self._log.error("sign_transaction", e)
            raise

    def send_transaction(self, tx: TxParams) -> str:
        """
        Sign and broadcast a transaction.
        Returns the transaction hash as a hex string.
        Respects DRY_RUN mode.
        """
        signed = self.sign_transaction(tx)

        if self.config.DRY_RUN:
            self._log.system("DRY_RUN_TX", {"tx": dict(tx)})
            return "0x" + "0" * 64  # Fake hash

        try:
            tx_hash = self._w3.eth.send_raw_transaction(signed.raw_transaction)
            hex_hash = tx_hash.hex()
            self._log.tx_sent(
                tx_hash=hex_hash,
                from_addr=tx.get("from", self.address),
                to_addr=str(tx.get("to", "")),
                value_eth=float(Web3.from_wei(tx.get("value", 0), "ether")),
                gas_limit=tx.get("gas", 0),
                nonce=tx.get("nonce", 0),
            )
            return hex_hash
        except Exception as e:
            self.reset_nonce()
            self._log.tx_failed(None, str(e))
            raise

    def wait_for_receipt(self, tx_hash: str, timeout: int = 120) -> dict:
        """
        Wait for a transaction to be mined and return its receipt.
        Logs confirmation or failure.
        """
        try:
            receipt = self._w3.eth.wait_for_transaction_receipt(
                tx_hash, timeout=timeout
            )
            self._log.tx_confirmed(
                tx_hash=tx_hash,
                block=receipt["blockNumber"],
                gas_used=receipt["gasUsed"],
                status=receipt["status"],
            )
            if receipt["status"] == 0:
                self._log.tx_failed(tx_hash, "Transaction reverted on-chain.")
            return dict(receipt)
        except Exception as e:
            self._log.tx_failed(tx_hash, str(e))
            raise

    # ------------------------------------------------------------------
    # Message Signing (EIP-191 + EIP-712)
    # ------------------------------------------------------------------

    def sign_message(self, message: str) -> str:
        """Sign a plain text message (EIP-191). Returns hex signature."""
        msg = encode_defunct(text=message)
        signed = self._account.sign_message(msg)
        return signed.signature.hex()

    def sign_typed_data(self, domain: dict, types: dict, value: dict) -> str:
        """
        Sign EIP-712 structured data.
        Used by x402 / EIP-3009 payment authorizations.
        Returns hex signature.
        """
        try:
            structured = encode_typed_data(
                domain_data=domain,
                message_types=types,
                message_data=value,
            )
            signed = self._account.sign_message(structured)
            return signed.signature.hex()
        except Exception as e:
            self._log.error("sign_typed_data", e)
            raise

    # ------------------------------------------------------------------
    # EIP-3009 Authorization (used by x402)
    # ------------------------------------------------------------------

    def sign_eip3009_authorization(
        self,
        token_address: str,
        token_name: str,
        token_version: str,
        to: str,
        value: int,
        valid_after: int,
        valid_before: int,
        nonce_bytes32: bytes,
    ) -> str:
        """
        Sign an EIP-3009 TransferWithAuthorization message.
        This is the off-chain signature used by x402 for gasless payments.

        Args:
            token_address:  USDC contract address.
            token_name:     Token name (e.g. "USD Coin").
            token_version:  Token version string (e.g. "2").
            to:             Recipient address.
            value:          Amount in token base units (e.g. USDC has 6 decimals).
            valid_after:    Unix timestamp — signature not valid before this.
            valid_before:   Unix timestamp — signature expires after this.
            nonce_bytes32:  Random 32-byte nonce (use os.urandom(32)).

        Returns:
            Hex-encoded signature string.
        """
        domain = {
            "name": token_name,
            "version": token_version,
            "chainId": self.config.CHAIN_ID,
            "verifyingContract": Web3.to_checksum_address(token_address),
        }
        types = {
            "TransferWithAuthorization": [
                {"name": "from",        "type": "address"},
                {"name": "to",          "type": "address"},
                {"name": "value",       "type": "uint256"},
                {"name": "validAfter",  "type": "uint256"},
                {"name": "validBefore", "type": "uint256"},
                {"name": "nonce",       "type": "bytes32"},
            ]
        }
        message = {
            "from":        self.address,
            "to":          Web3.to_checksum_address(to),
            "value":       value,
            "validAfter":  valid_after,
            "validBefore": valid_before,
            "nonce":       nonce_bytes32,
        }
        return self.sign_typed_data(domain, types, message)
