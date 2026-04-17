"""
blockchain/
-----------
Modular crypto trading and smart contract interaction package.

Modules:
    config      → Environment configuration loader.
    wallet      → Private key management, signing, nonce tracking.
    contract    → Contract deployment, read/write calls, ERC-20 helpers.
    trade       → High-level trading ops: ETH/token transfers, x402 payments.
    logging_bc  → Structured JSON + console logging for all blockchain events.

Quick start:
    from blockchain.config   import BlockchainConfig
    from blockchain.wallet   import Wallet
    from blockchain.trade    import TradeEngine

    config = BlockchainConfig.from_env()
    wallet = Wallet(config)
    engine = TradeEngine(config, wallet)

    print(engine.get_all_balances())
"""
