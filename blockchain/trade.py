"""
blockchain/trade.py
-------------------
High-level trading operations layer.

Wraps wallet.py and contract.py into clean, intent-driven functions:
- Send native ETH between addresses.
- Send ERC-20 tokens.
- Query ETH and token balances.
- Batch balance queries.
- x402 payment flow: verify → settle via Elsa facilitator.
- Gas estimation helpers.

All functions include error handling, logging, and dry-run support.
"""

import os
import time
import requests
from typing import Optional, Union

from web3 import Web3

from blockchain.config import BlockchainConfig
from blockchain.wallet import Wallet
from blockchain.contract import ContractManager, ERC20_ABI
from blockchain.logging_bc import get_logger

import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from responses import TxResponse, TxReceipt, X402Verify, X402Settle, ResponseStatus


class TradeError(Exception):
    """Raised on trade execution failures."""
    pass


class X402Error(Exception):
    """Raised on x402 payment protocol failures."""
    pass


class TradeEngine:
    """
    High-level interface for all on-chain trading operations.

    Usage:
        config = BlockchainConfig.from_env()
        wallet = Wallet(config)
        engine = TradeEngine(config, wallet)

        # Send ETH
        receipt = engine.send_eth("0xRecipient", 0.01)

        # Send ERC-20
        receipt = engine.send_token("0xRecipient", 50.0)

        # Check balances
        balances = engine.get_all_balances()
    """

    def __init__(self, config: BlockchainConfig, wallet: Wallet):
        self.config = config
        self.wallet = wallet
        self.cm = ContractManager(config, wallet)
        self._log = get_logger(config.LOG_FILE_PATH, config.LOG_LEVEL)
        self._session = requests.Session()
        self._session.headers.update({"Content-Type": "application/json"})

    # ------------------------------------------------------------------
    # ETH Transfers
    # ------------------------------------------------------------------

    def send_eth(
        self,
        to: str,
        amount_eth: float,
        wait: bool = True,
    ) -> Union[TxResponse, TxReceipt]:
        """
        Send native ETH to an address.

        Returns:
            TxReceipt if wait=True  → mined confirmation with block, gas, status.
            TxResponse if wait=False → pending tx hash in mempool.

        Access the response:
            receipt = engine.send_eth("0x...", 0.01)
            print(receipt.summary())
            print(receipt.explorer_url("sepolia"))
            print(f"Gas cost: {receipt.gas_cost_eth():.8f} ETH")
        """
        to_checksum = Web3.to_checksum_address(to)
        value_wei = Web3.to_wei(amount_eth, "ether")

        balance_eth = self.wallet.get_eth_balance()
        if balance_eth < amount_eth:
            raise TradeError(
                f"Insufficient ETH balance: have {balance_eth:.6f} ETH, "
                f"need {amount_eth:.6f} ETH."
            )

        tx = self.wallet.build_transaction(to=to_checksum, value_wei=value_wei)
        tx_resp = self.wallet.send_transaction(tx)

        if wait:
            return self.wallet.wait_for_receipt(tx_resp)
        return tx_resp

    # ------------------------------------------------------------------
    # ERC-20 Token Transfers
    # ------------------------------------------------------------------

    def send_token(
        self,
        to: str,
        amount: float,
        token_address: Optional[str] = None,
        wait: bool = True,
    ) -> Union[str, dict]:
        """
        Send ERC-20 tokens to an address.

        Args:
            to:             Recipient address.
            amount:         Amount in human units (e.g. 100.0 USDC).
            token_address:  Token contract address. Defaults to TOKEN_ADDRESS in config.
            wait:           If True, block until mined.

        Returns:
            tx_hash or receipt.
        """
        addr = token_address or self.config.TOKEN_ADDRESS
        if not addr:
            raise TradeError("No token address provided. Set TOKEN_ADDRESS in .env or pass token_address.")

        contract = self.cm.load_erc20(addr)

        # Check token balance
        _, human_balance = self.cm.erc20_balance(contract, self.wallet.address)
        if human_balance < amount:
            raise TradeError(
                f"Insufficient token balance: have {human_balance:.6f}, need {amount:.6f}."
            )

        return self.cm.erc20_transfer(contract, to, amount, wait=wait)

    # ------------------------------------------------------------------
    # Balance Queries
    # ------------------------------------------------------------------

    def get_eth_balance(self, address: Optional[str] = None) -> float:
        """Return ETH balance for address (defaults to wallet address)."""
        addr = address or self.wallet.address
        wei = self.wallet.w3.eth.get_balance(Web3.to_checksum_address(addr))
        eth = float(Web3.from_wei(wei, "ether"))
        self._log.balance_query(addr, "ETH", str(eth), "ETH")
        return eth

    def get_token_balance(
        self,
        address: Optional[str] = None,
        token_address: Optional[str] = None,
    ) -> tuple[int, float]:
        """
        Return (raw, human) ERC-20 token balance.

        Args:
            address:       Address to query. Defaults to wallet address.
            token_address: Token contract. Defaults to TOKEN_ADDRESS in config.
        """
        addr = address or self.wallet.address
        tok_addr = token_address or self.config.TOKEN_ADDRESS
        if not tok_addr:
            raise TradeError("No token address configured.")

        contract = self.cm.load_erc20(tok_addr)
        return self.cm.erc20_balance(contract, addr)

    def get_all_balances(self, address: Optional[str] = None) -> dict:
        """
        Return a dict of all relevant balances for an address.
        Includes ETH + any configured token addresses.
        """
        addr = address or self.wallet.address
        result = {"address": addr, "eth": self.get_eth_balance(addr)}

        for label, tok_addr in [
            ("token", self.config.TOKEN_ADDRESS),
            ("contract_token", self.config.CONTRACT_ADDRESS),
            ("usdc", self.config.USDC_ADDRESS),
        ]:
            if tok_addr:
                try:
                    _, human = self.get_token_balance(addr, tok_addr)
                    result[label] = human
                except Exception as e:
                    result[label] = f"error: {e}"

        self._log.system("ALL_BALANCES", result)
        return result

    # ------------------------------------------------------------------
    # Gas Estimation
    # ------------------------------------------------------------------

    def estimate_eth_transfer_gas(self, to: str, amount_eth: float) -> int:
        """Estimate gas for a plain ETH transfer."""
        tx = {
            "from": self.wallet.address,
            "to": Web3.to_checksum_address(to),
            "value": Web3.to_wei(amount_eth, "ether"),
        }
        return self.wallet.estimate_gas(tx)

    def estimate_token_transfer_gas(
        self, to: str, amount: float, token_address: Optional[str] = None
    ) -> int:
        """Estimate gas for an ERC-20 transfer."""
        addr = token_address or self.config.TOKEN_ADDRESS
        if not addr:
            raise TradeError("No token address configured.")
        contract = self.cm.load_erc20(addr)
        try:
            decimals = self.cm.call(contract, "decimals")
        except Exception:
            decimals = 18
        amount_raw = int(amount * (10 ** decimals))
        fn = contract.functions.transfer(Web3.to_checksum_address(to), amount_raw)
        tx = fn.build_transaction({
            "from": self.wallet.address,
            "nonce": 0,
            "chainId": self.config.CHAIN_ID,
        })
        return self.wallet.estimate_gas(tx)

    # ------------------------------------------------------------------
    # x402 Payment Protocol (Elsa Facilitator)
    # ------------------------------------------------------------------

    def x402_verify(self, payment_payload: dict, payment_requirements: dict) -> X402Verify:
        """
        Verify a payment authorization via the Elsa x402 facilitator.
        POST https://facilitator.heyelsa.build/verify

        Returns:
            X402Verify response object.
            - result.is_valid → True if signature is valid.
            - result.payer    → payer wallet address.
            - result.summary() → human-readable one-liner.

        Example:
            result = engine.x402_verify(payload, requirements)
            if result.is_valid:
                print(f"Valid payment from {result.payer}")
            else:
                print(f"Invalid: {result.invalid_reason}")
        """
        url = f"{self.config.X402_FACILITATOR_URL}/verify"
        body = {
            "x402Version": self.config.X402_VERSION,
            "paymentPayload": payment_payload,
            "paymentRequirements": payment_requirements,
        }
        try:
            resp = self._session.post(url, json=body, timeout=10)
            resp.raise_for_status()
            result = X402Verify.from_response(resp.json())
            self._log.x402_verify(
                network=result.network,
                is_valid=result.is_valid,
                payer=result.payer,
                reason=result.invalid_reason,
            )
            return result
        except requests.RequestException as e:
            self._log.error("x402_verify", e)
            raise X402Error(f"x402 verify failed: {e}") from e

    def x402_settle(self, payment_payload: dict, payment_requirements: dict) -> X402Settle:
        """
        Settle a verified payment via the Elsa x402 facilitator.
        POST https://facilitator.heyelsa.build/settle

        Returns:
            X402Settle response object.
            - result.success     → True if settled on-chain.
            - result.tx_hash     → on-chain transaction hash.
            - result.explorer_url() → Base explorer link.
            - result.summary()   → human-readable one-liner.

        Example:
            result = engine.x402_settle(payload, requirements)
            if result.success:
                print(f"Settled: {result.tx_hash}")
                print(f"View: {result.explorer_url()}")
            else:
                print(f"Failed: {result.error_reason}")
        """
        url = f"{self.config.X402_FACILITATOR_URL}/settle"
        body = {
            "x402Version": self.config.X402_VERSION,
            "paymentPayload": payment_payload,
            "paymentRequirements": payment_requirements,
        }
        try:
            resp = self._session.post(url, json=body, timeout=30)
            resp.raise_for_status()
            result = X402Settle.from_response(resp.json())
            self._log.x402_settle(
                network=result.network,
                success=result.success,
                tx_hash=result.tx_hash,
                error=result.error_reason,
            )
            return result
        except requests.RequestException as e:
            self._log.error("x402_settle", e)
            raise X402Error(f"x402 settle failed: {e}") from e

    def x402_get_supported(self) -> list[dict]:
        """
        Query supported x402 versions, schemes, and networks from the facilitator.

        Returns:
            List of supported kind dicts: [{x402Version, scheme, network}, ...]
        """
        url = f"{self.config.X402_FACILITATOR_URL}/supported"
        try:
            resp = self._session.get(url, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            kinds = data.get("kinds", [])
            self._log.system("X402_SUPPORTED", {"kinds": kinds})
            return kinds
        except requests.RequestException as e:
            self._log.error("x402_get_supported", e)
            raise X402Error(f"x402 /supported failed: {e}") from e

    def x402_pay(
        self,
        to: str,
        amount_usdc: float,
        valid_for_seconds: int = 300,
    ) -> dict:
        """
        Full x402 payment flow: sign → verify → settle.

        This is the high-level convenience method that:
        1. Builds an EIP-3009 authorization signed by this wallet.
        2. Verifies it with the Elsa facilitator.
        3. Settles it on-chain via the facilitator.

        Args:
            to:               Recipient address.
            amount_usdc:      Amount in USDC (human units, e.g. 1.50).
            valid_for_seconds: How long the authorization is valid.

        Returns:
            Settlement response dict with transaction hash.
        """
        import os

        usdc_addr = self.config.USDC_ADDRESS
        if not usdc_addr:
            raise X402Error("USDC_ADDRESS not configured. Set it in .env.")

        # USDC has 6 decimals
        amount_raw = int(amount_usdc * 1_000_000)
        now = int(time.time())
        valid_after = now - 60       # Allow 1 min clock skew
        valid_before = now + valid_for_seconds
        nonce_bytes = os.urandom(32)

        # Sign EIP-3009 authorization
        signature = self.wallet.sign_eip3009_authorization(
            token_address=usdc_addr,
            token_name="USD Coin",
            token_version="2",
            to=to,
            value=amount_raw,
            valid_after=valid_after,
            valid_before=valid_before,
            nonce_bytes32=nonce_bytes,
        )

        payment_payload = {
            "scheme": self.config.X402_SCHEME,
            "network": self.config.X402_NETWORK,
            "payload": {
                "authorization": {
                    "from":        self.wallet.address,
                    "to":          Web3.to_checksum_address(to),
                    "value":       str(amount_raw),
                    "validAfter":  str(valid_after),
                    "validBefore": str(valid_before),
                    "nonce":       "0x" + nonce_bytes.hex(),
                },
                "signature": signature,
            },
        }

        payment_requirements = {
            "scheme": self.config.X402_SCHEME,
            "network": self.config.X402_NETWORK,
            "maxAmountRequired": str(amount_raw),
            "resource": to,
            "description": "x402 payment",
            "mimeType": "application/json",
            "payTo": Web3.to_checksum_address(to),
            "maxTimeoutSeconds": valid_for_seconds,
            "asset": Web3.to_checksum_address(usdc_addr),
            "extra": {"name": "USD Coin", "version": "2"},
        }

        # Step 1: Verify
        verify_result = self.x402_verify(payment_payload, payment_requirements)
        if not verify_result.is_valid:
            reason = verify_result.invalid_reason or "unknown"
            raise X402Error(f"x402 payment verification failed: {reason}")

        # Step 2: Settle
        settle_result = self.x402_settle(payment_payload, payment_requirements)
        if not settle_result.success:
            reason = settle_result.error_reason or "unknown"
            raise X402Error(f"x402 payment settlement failed: {reason}")

        return settle_result
