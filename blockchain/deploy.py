"""
blockchain/deploy.py
--------------------
Deployment script for FlipToken.sol.

Compiles the Solidity contract using py-solc-x and deploys it
to the configured network (Sepolia, Base Sepolia, etc.).

Usage:
    python blockchain/deploy.py

After deployment, copy the printed contract address into your .env:
    CONTRACT_ADDRESS=0x...
"""

import json
import sys
import os
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent.parent))

from blockchain.config   import BlockchainConfig
from blockchain.wallet   import Wallet
from blockchain.contract import ContractManager
from blockchain.logging_bc import get_logger


def compile_contract(sol_path: str) -> tuple[list, str]:
    """
    Compile a Solidity file using py-solc-x.
    Returns (abi, bytecode).
    """
    try:
        from solcx import compile_source, install_solc
    except ImportError:
        print("ERROR: py-solc-x not installed. Run: pip install py-solc-x")
        sys.exit(1)

    # Install solc compiler if not present
    install_solc("0.8.20", show_progress=True)

    with open(sol_path) as f:
        source = f.read()

    compiled = compile_source(
        source,
        output_values=["abi", "bin"],
        solc_version="0.8.20",
        optimize=True,
        optimize_runs=200,
    )

    # Find the FlipToken contract in compiled output
    contract_key = next(
        (k for k in compiled if "FlipToken" in k), None
    )
    if not contract_key:
        raise ValueError("FlipToken contract not found in compiled output.")

    abi      = compiled[contract_key]["abi"]
    bytecode = compiled[contract_key]["bin"]
    return abi, bytecode


def main():
    config = BlockchainConfig.from_env()
    log    = get_logger(config.LOG_FILE_PATH, config.LOG_LEVEL)

    log.system("DEPLOY_START", config.summary())
    print(f"\n{'='*60}")
    print("  FlipToken Deployment Script")
    print(f"  Network:  Chain ID {config.CHAIN_ID}")
    print(f"  RPC:      {config.RPC_URL}")
    print(f"  Dry Run:  {config.DRY_RUN}")
    print(f"{'='*60}\n")

    # Paths
    sol_path = Path(__file__).parent / "contracts" / "FlipToken.sol"
    abi_path = Path(__file__).parent / "abi" / "FlipToken.json"

    if not sol_path.exists():
        print(f"ERROR: Contract not found at {sol_path}")
        sys.exit(1)

    # Compile
    print("Compiling FlipToken.sol...")
    abi, bytecode = compile_contract(str(sol_path))
    print(f"Compilation successful. ABI has {len(abi)} entries.")

    # Save ABI
    with open(abi_path, "w") as f:
        json.dump(abi, f, indent=2)
    print(f"ABI saved to {abi_path}")

    # Deploy
    wallet = Wallet(config)
    cm     = ContractManager(config, wallet)

    print(f"\nDeploying from wallet: {wallet.address}")
    print("Constructor args: name='Flip Token', symbol='FLIP', decimals=18, initialSupply=1_000_000 FLIP\n")

    initial_supply = 1_000_000 * (10 ** 18)  # 1 million FLIP

    deployed_address, contract = cm.deploy(
        abi,
        bytecode,
        "Flip Token",    # _name
        "FLIP",          # _symbol
        18,              # _decimals
        initial_supply,  # _initialSupply
    )

    print(f"\n{'='*60}")
    print(f"  ✅ FlipToken deployed successfully!")
    print(f"  Address:  {deployed_address}")
    print(f"  Add to .env:")
    print(f"    CONTRACT_ADDRESS={deployed_address}")
    print(f"{'='*60}\n")

    # Verify initial balance
    raw, human = cm.erc20_balance(contract, wallet.address)
    print(f"  Deployer balance: {human:,.0f} FLIP")

    log.system("DEPLOY_COMPLETE", {
        "address": deployed_address,
        "deployer": wallet.address,
        "initial_supply": str(initial_supply),
    })


if __name__ == "__main__":
    main()
