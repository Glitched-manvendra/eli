"""
blockchain/contract.py
----------------------
Smart contract interaction layer.

Supports:
- Loading a deployed contract by address + ABI.
- Deploying a new contract from bytecode + ABI.
- Read calls (eth_call — free, no gas).
- Write calls (send transaction — costs gas).
- Gas estimation for write calls.
- ERC-20 standard interface helpers (balanceOf, transfer, approve, allowance).
- Event log decoding.
"""

import json
import os
from pathlib import Path
from typing import Any, Optional, Union

from web3 import Web3
from web3.contract import Contract
from web3.types import TxParams

from blockchain.config import BlockchainConfig
from blockchain.wallet import Wallet
from blockchain.logging_bc import get_logger


class ContractError(Exception):
    """Raised on contract interaction failures."""
    pass


# Standard minimal ERC-20 ABI — covers the functions we need
ERC20_ABI = [
    {"inputs": [{"name": "account", "type": "address"}],
     "name": "balanceOf", "outputs": [{"name": "", "type": "uint256"}],
     "stateMutability": "view", "type": "function"},
    {"inputs": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "name": "transfer", "outputs": [{"name": "", "type": "bool"}],
     "stateMutability": "nonpayable", "type": "function"},
    {"inputs": [{"name": "spender", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "name": "approve", "outputs": [{"name": "", "type": "bool"}],
     "stateMutability": "nonpayable", "type": "function"},
    {"inputs": [{"name": "owner", "type": "address"}, {"name": "spender", "type": "address"}],
     "name": "allowance", "outputs": [{"name": "", "type": "uint256"}],
     "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "totalSupply",
     "outputs": [{"name": "", "type": "uint256"}],
     "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "decimals",
     "outputs": [{"name": "", "type": "uint8"}],
     "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "symbol",
     "outputs": [{"name": "", "type": "string"}],
     "stateMutability": "view", "type": "function"},
    {"inputs": [], "name": "name",
     "outputs": [{"name": "", "type": "string"}],
     "stateMutability": "view", "type": "function"},
    # Mint — only present on our custom contract
    {"inputs": [{"name": "to", "type": "address"}, {"name": "amount", "type": "uint256"}],
     "name": "mint", "outputs": [],
     "stateMutability": "nonpayable", "type": "function"},
    # Events
    {"anonymous": False,
     "inputs": [{"indexed": True, "name": "from", "type": "address"},
                {"indexed": True, "name": "to", "type": "address"},
                {"indexed": False, "name": "value", "type": "uint256"}],
     "name": "Transfer", "type": "event"},
    {"anonymous": False,
     "inputs": [{"indexed": True, "name": "owner", "type": "address"},
                {"indexed": True, "name": "spender", "type": "address"},
                {"indexed": False, "name": "value", "type": "uint256"}],
     "name": "Approval", "type": "event"},
]


class ContractManager:
    """
    Manages smart contract deployment and interaction.

    Usage:
        cm = ContractManager(config, wallet)

        # Load existing contract
        erc20 = cm.load(address="0x...", abi=ERC20_ABI)

        # Read call
        balance = cm.call(erc20, "balanceOf", wallet.address)

        # Write call
        tx_hash = cm.transact(erc20, "transfer", "0xRecipient", 1000)
        receipt = wallet.wait_for_receipt(tx_hash)
    """

    def __init__(self, config: BlockchainConfig, wallet: Wallet):
        self.config = config
        self.wallet = wallet
        self.w3 = wallet.w3
        self._log = get_logger(config.LOG_FILE_PATH, config.LOG_LEVEL)

    # ------------------------------------------------------------------
    # Contract Loading
    # ------------------------------------------------------------------

    def load(self, address: str, abi: list) -> Contract:
        """Load a deployed contract by address and ABI."""
        checksum = Web3.to_checksum_address(address)
        contract = self.w3.eth.contract(address=checksum, abi=abi)
        self._log.system("CONTRACT_LOADED", {"address": checksum})
        return contract

    def load_from_file(self, address: str, abi_path: str) -> Contract:
        """Load a contract using an ABI JSON file path."""
        path = Path(abi_path)
        if not path.exists():
            raise ContractError(f"ABI file not found: {abi_path}")
        with open(path) as f:
            abi = json.load(f)
        return self.load(address, abi)

    def load_erc20(self, address: Optional[str] = None) -> Contract:
        """Load an ERC-20 contract using the standard minimal ABI."""
        addr = address or self.config.TOKEN_ADDRESS or self.config.CONTRACT_ADDRESS
        if not addr:
            raise ContractError("No token/contract address configured. Set TOKEN_ADDRESS in .env.")
        return self.load(addr, ERC20_ABI)

    # ------------------------------------------------------------------
    # Contract Deployment
    # ------------------------------------------------------------------

    def deploy(self, abi: list, bytecode: str, *constructor_args) -> tuple[str, Contract]:
        """
        Deploy a new contract.

        Args:
            abi:              Contract ABI list.
            bytecode:         Compiled contract bytecode (hex string).
            *constructor_args: Arguments passed to the constructor.

        Returns:
            (contract_address, Contract instance)
        """
        contract = self.w3.eth.contract(abi=abi, bytecode=bytecode)

        # Build constructor transaction
        constructor = contract.constructor(*constructor_args)
        tx: TxParams = constructor.build_transaction({
            "from": self.wallet.address,
            "nonce": self.wallet.get_nonce(),
            "chainId": self.config.CHAIN_ID,
            **self.wallet.get_gas_params(),
        })
        tx["gas"] = self.wallet.estimate_gas(tx)

        self._log.system("CONTRACT_DEPLOYING", {
            "constructor_args": str(constructor_args),
            "gas": tx["gas"],
        })

        tx_hash = self.wallet.send_transaction(tx)
        receipt = self.wallet.wait_for_receipt(tx_hash)

        if receipt["status"] == 0:
            raise ContractError(f"Contract deployment reverted. TX: {tx_hash}")

        deployed_address = receipt["contractAddress"]
        self._log.system("CONTRACT_DEPLOYED", {"address": deployed_address, "tx": tx_hash})

        return deployed_address, self.load(deployed_address, abi)

    def deploy_from_files(
        self, abi_path: str, bytecode_path: str, *constructor_args
    ) -> tuple[str, Contract]:
        """Deploy using ABI and bytecode from files."""
        with open(abi_path) as f:
            abi = json.load(f)
        with open(bytecode_path) as f:
            bytecode = f.read().strip()
        return self.deploy(abi, bytecode, *constructor_args)

    # ------------------------------------------------------------------
    # Read Calls (free — eth_call)
    # ------------------------------------------------------------------

    def call(self, contract: Contract, function_name: str, *args) -> Any:
        """
        Execute a read-only contract call (no gas, no transaction).

        Returns the function's return value.
        """
        try:
            fn = contract.functions[function_name](*args)
            result = fn.call({"from": self.wallet.address})
            self._log.contract_call(
                contract=contract.address,
                function=function_name,
                args=args,
                result=result,
                is_write=False,
            )
            return result
        except Exception as e:
            self._log.error(f"contract.call({function_name})", e)
            raise ContractError(f"Read call failed: {function_name}({args}): {e}") from e

    # ------------------------------------------------------------------
    # Write Calls (costs gas — sends transaction)
    # ------------------------------------------------------------------

    def transact(
        self,
        contract: Contract,
        function_name: str,
        *args,
        value_wei: int = 0,
        gas: Optional[int] = None,
    ) -> str:
        """
        Execute a state-changing contract function.

        Returns the transaction hash.
        """
        try:
            fn = contract.functions[function_name](*args)

            tx: TxParams = fn.build_transaction({
                "from": self.wallet.address,
                "value": value_wei,
                "nonce": self.wallet.get_nonce(),
                "chainId": self.config.CHAIN_ID,
                **self.wallet.get_gas_params(),
            })
            tx["gas"] = gas or self.wallet.estimate_gas(tx)

            self._log.contract_call(
                contract=contract.address,
                function=function_name,
                args=args,
                result="(pending)",
                is_write=True,
            )

            tx_hash = self.wallet.send_transaction(tx)
            return tx_hash

        except Exception as e:
            self._log.error(f"contract.transact({function_name})", e)
            raise ContractError(f"Write call failed: {function_name}({args}): {e}") from e

    def transact_and_wait(
        self,
        contract: Contract,
        function_name: str,
        *args,
        value_wei: int = 0,
        gas: Optional[int] = None,
        timeout: int = 120,
    ) -> dict:
        """Transact and block until the receipt is available."""
        tx_hash = self.transact(contract, function_name, *args,
                                value_wei=value_wei, gas=gas)
        return self.wallet.wait_for_receipt(tx_hash, timeout=timeout)

    # ------------------------------------------------------------------
    # ERC-20 Convenience Methods
    # ------------------------------------------------------------------

    def erc20_balance(self, contract: Contract, address: str) -> tuple[int, float]:
        """
        Return (raw_balance_int, human_readable_float) for an ERC-20 token.
        """
        raw = self.call(contract, "balanceOf", Web3.to_checksum_address(address))
        try:
            decimals = self.call(contract, "decimals")
        except Exception:
            decimals = 18
        human = raw / (10 ** decimals)
        self._log.balance_query(
            address=address,
            token=contract.address,
            balance=str(human),
            unit=f"(decimals={decimals})",
        )
        return raw, human

    def erc20_transfer(
        self,
        contract: Contract,
        to: str,
        amount_human: float,
        wait: bool = True,
    ) -> Union[str, dict]:
        """
        Transfer ERC-20 tokens.

        Args:
            contract:     ERC-20 contract instance.
            to:           Recipient address.
            amount_human: Amount in human units (e.g. 1.5 USDC).
            wait:         If True, wait for receipt.

        Returns:
            tx_hash (str) if wait=False, receipt (dict) if wait=True.
        """
        try:
            decimals = self.call(contract, "decimals")
        except Exception:
            decimals = 18
        amount_raw = int(amount_human * (10 ** decimals))

        if wait:
            return self.transact_and_wait(
                contract, "transfer", Web3.to_checksum_address(to), amount_raw
            )
        return self.transact(contract, "transfer", Web3.to_checksum_address(to), amount_raw)

    def erc20_mint(
        self,
        contract: Contract,
        to: str,
        amount_human: float,
        wait: bool = True,
    ) -> Union[str, dict]:
        """
        Mint ERC-20 tokens (only works if caller has MINTER_ROLE).
        """
        try:
            decimals = self.call(contract, "decimals")
        except Exception:
            decimals = 18
        amount_raw = int(amount_human * (10 ** decimals))

        if wait:
            return self.transact_and_wait(
                contract, "mint", Web3.to_checksum_address(to), amount_raw
            )
        return self.transact(contract, "mint", Web3.to_checksum_address(to), amount_raw)

    def erc20_approve(
        self,
        contract: Contract,
        spender: str,
        amount_human: float,
        wait: bool = True,
    ) -> Union[str, dict]:
        """Approve a spender to use tokens on behalf of the wallet."""
        try:
            decimals = self.call(contract, "decimals")
        except Exception:
            decimals = 18
        amount_raw = int(amount_human * (10 ** decimals))

        if wait:
            return self.transact_and_wait(
                contract, "approve", Web3.to_checksum_address(spender), amount_raw
            )
        return self.transact(contract, "approve", Web3.to_checksum_address(spender), amount_raw)

    # ------------------------------------------------------------------
    # Event Logs
    # ------------------------------------------------------------------

    def get_transfer_events(
        self,
        contract: Contract,
        from_block: int = 0,
        to_block: Union[int, str] = "latest",
        from_address: Optional[str] = None,
        to_address: Optional[str] = None,
    ) -> list[dict]:
        """
        Fetch Transfer events from an ERC-20 contract.
        Optionally filter by sender or recipient address.
        """
        try:
            filters = {}
            if from_address:
                filters["from"] = Web3.to_checksum_address(from_address)
            if to_address:
                filters["to"] = Web3.to_checksum_address(to_address)

            events = contract.events.Transfer.get_logs(
                argument_filters=filters,
                from_block=from_block,
                to_block=to_block,
            )
            return [dict(e) for e in events]
        except Exception as e:
            self._log.error("get_transfer_events", e)
            return []
