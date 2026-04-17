# Blockchain Trading Module — Context & Documentation

## Purpose

This module provides a modular, production-ready Python layer for:

1. **On-chain trading** — send ETH and ERC-20 tokens between addresses with full gas estimation, error handling, and receipt confirmation.
2. **Smart contract interaction** — deploy, read, and write to any Ethereum-compatible smart contract, with built-in ERC-20 helpers.
3. **x402 payments** — integrate the [x402 protocol](https://facilitator.heyelsa.build) for gasless USDC micropayments using EIP-3009 signed authorizations, settled on-chain by the Elsa facilitator.
4. **Testnet development** — deploy and interact with `FlipToken.sol`, a custom ERC-20 on Sepolia or Base Sepolia.

It is designed to work alongside the **Momentum Flip trading agent** (see `../context.md`) but is fully independent and reusable in any Python project.

---

## Architecture

```
blockchain/
├── config.py          → Load and validate all env vars (RPC, keys, addresses)
├── wallet.py          → Private key loading, signing, nonce management
├── contract.py        → Deploy, read, write smart contracts; ERC-20 helpers
├── trade.py           → High-level: send ETH/tokens, balances, x402 payments
├── logging_bc.py      → Structured JSON + console logging for all events
├── contracts/
│   └── FlipToken.sol  → Custom ERC-20 smart contract (mint, transfer, burn)
├── abi/
│   └── FlipToken.json → ABI for FlipToken (used by contract.py)
├── .env.template      → Blank config template
└── .env.example       → Example config with realistic values
```

---

## Module Details

### `config.py`
Loads all configuration from environment variables via `python-dotenv`.
Returns a `BlockchainConfig` dataclass — the single source of truth passed to every other module.

Key fields:
- `PRIVATE_KEY` / `WALLET_ADDRESS` — wallet credentials.
- `RPC_URL` / `RPC_URL_FALLBACK` — Ethereum JSON-RPC endpoints.
- `CHAIN_ID` — EIP-155 chain identifier.
- `CONTRACT_ADDRESS` / `TOKEN_ADDRESS` / `USDC_ADDRESS` — deployed contracts.
- `X402_*` — x402 facilitator settings.
- `BLOCKCHAIN_DRY_RUN` — if `true`, transactions are built but never broadcast.

---

### `wallet.py`
Manages a single Ethereum wallet from a private key.

Key capabilities:
- Derives the public address from the private key and validates it against `WALLET_ADDRESS`.
- Connects to the RPC with automatic fallback.
- Thread-safe nonce management (prevents nonce collisions on rapid-fire transactions).
- EIP-1559 gas parameter detection (falls back to legacy gas price on older networks).
- `sign_transaction()` / `send_transaction()` / `wait_for_receipt()`.
- `sign_message()` — EIP-191 plain message signing.
- `sign_typed_data()` — EIP-712 structured data signing.
- `sign_eip3009_authorization()` — signs a USDC `TransferWithAuthorization` for x402.

---

### `contract.py`
Wraps Web3.py contract interactions into clean, logged methods.

Key capabilities:
- `load(address, abi)` — load any deployed contract.
- `load_erc20(address)` — load using the built-in minimal ERC-20 ABI.
- `deploy(abi, bytecode, *args)` — deploy a new contract and return its address.
- `call(contract, fn, *args)` — free read call (no gas).
- `transact(contract, fn, *args)` — state-changing write call (costs gas).
- `transact_and_wait(...)` — write + block until mined.
- `erc20_balance()` / `erc20_transfer()` / `erc20_mint()` / `erc20_approve()` — ERC-20 helpers.
- `get_transfer_events()` — fetch and decode Transfer event logs.

---

### `trade.py`
High-level trading operations. The main entry point for most use cases.

Key capabilities:
- `send_eth(to, amount_eth)` — send native ETH with balance check.
- `send_token(to, amount)` — send ERC-20 tokens with balance check.
- `get_eth_balance(address)` — query ETH balance.
- `get_token_balance(address, token_address)` — query ERC-20 balance.
- `get_all_balances()` — query ETH + all configured tokens at once.
- `estimate_eth_transfer_gas()` / `estimate_token_transfer_gas()` — gas estimation.
- `x402_verify(payload, requirements)` — verify a payment via Elsa facilitator.
- `x402_settle(payload, requirements)` — settle a payment on-chain via Elsa.
- `x402_get_supported()` — list supported x402 networks.
- `x402_pay(to, amount_usdc)` — full end-to-end x402 payment (sign → verify → settle).

---

### `logging_bc.py`
Dual-output structured logger.

- **Console**: colored human-readable output via `loguru`.
- **Text file**: rotating plain text log.
- **JSONL file**: one JSON object per line for audit trails and analysis.

Event types logged: `TX_SENT`, `TX_CONFIRMED`, `TX_FAILED`, `CONTRACT_CALL`, `BALANCE`, `X402_VERIFY`, `X402_SETTLE`, `WALLET`, `ERROR`, `SYSTEM`.

---

### `FlipToken.sol`
A custom ERC-20 smart contract for testnet use.

Functions:
| Function | Access | Description |
|----------|--------|-------------|
| `balanceOf(address)` | Public | Returns token balance |
| `transfer(to, amount)` | Public | Transfer tokens |
| `transferFrom(from, to, amount)` | Public | Transfer via allowance |
| `approve(spender, amount)` | Public | Set allowance |
| `allowance(owner, spender)` | Public | Read allowance |
| `mint(to, amount)` | Owner/Minter | Mint new tokens |
| `mintHuman(to, humanAmount)` | Owner/Minter | Mint using human units |
| `burn(amount)` | Public | Burn caller's tokens |
| `addMinter(address)` | Owner | Grant minter role |
| `removeMinter(address)` | Owner | Revoke minter role |
| `transferOwnership(address)` | Owner | Transfer contract ownership |

---

## x402 Protocol Integration

The [x402 protocol](https://facilitator.heyelsa.build) enables HTTP-native crypto payments:

1. A client requests a resource and receives HTTP 402 with payment requirements.
2. The client signs an EIP-3009 USDC authorization **off-chain** (no gas needed from the payer).
3. The signed payload is sent to the Elsa facilitator at `https://facilitator.heyelsa.build`.
4. The facilitator **verifies** the signature, then **settles** the USDC transfer on-chain.

Supported networks (as of April 2026):
- `base` (mainnet)
- `base-sepolia` (testnet)

```
Client Wallet                Elsa Facilitator              Base Chain
     │                             │                            │
     │── sign EIP-3009 auth ──────▶│                            │
     │                             │── POST /verify ───────────▶│
     │                             │◀── isValid: true ──────────│
     │                             │── POST /settle ───────────▶│
     │                             │◀── tx: 0x... ──────────────│
     │◀── settlement response ─────│                            │
```

---

## Usage Instructions

### 1. Install Dependencies
```bash
pip install web3 eth-account python-dotenv requests loguru
```

### 2. Configure Environment
```bash
cp blockchain/.env.example .env
# Edit .env — add your PRIVATE_KEY, RPC_URL, and contract addresses
```

### 3. Deploy FlipToken (first time)
```python
from blockchain.config   import BlockchainConfig
from blockchain.wallet   import Wallet
from blockchain.contract import ContractManager
import json

config = BlockchainConfig.from_env()
wallet = Wallet(config)
cm     = ContractManager(config, wallet)

with open("blockchain/abi/FlipToken.json") as f:
    abi = json.load(f)

# Compile FlipToken.sol first (e.g. with solc or Hardhat)
# Then deploy:
address, contract = cm.deploy(
    abi,
    bytecode="0x...",           # compiled bytecode
    "Flip Token", "FLIP", 18,   # constructor args
    1_000_000 * 10**18          # initial supply: 1M FLIP
)
print(f"Deployed at: {address}")
```

### 4. Send Tokens
```python
from blockchain.config import BlockchainConfig
from blockchain.wallet import Wallet
from blockchain.trade  import TradeEngine

config = BlockchainConfig.from_env()
wallet = Wallet(config)
engine = TradeEngine(config, wallet)

# Check balances
print(engine.get_all_balances())

# Send 10 FLIP tokens
receipt = engine.send_token("0xRecipientAddress", 10.0)
print(f"TX: {receipt['transactionHash'].hex()}")
```

### 5. Mint Tokens
```python
from blockchain.contract import ContractManager
import json

cm = ContractManager(config, wallet)
with open("blockchain/abi/FlipToken.json") as f:
    abi = json.load(f)

contract = cm.load(config.CONTRACT_ADDRESS, abi)
receipt  = cm.erc20_mint(contract, wallet.address, 500.0)  # mint 500 FLIP
```

### 6. x402 Payment
```python
# Pay 1.50 USDC to a recipient via Elsa facilitator (Base Sepolia)
result = engine.x402_pay(
    to="0xRecipientAddress",
    amount_usdc=1.50,
)
print(f"Settled: {result['transaction']}")
```

### 7. View Logs
```bash
tail -f logs/blockchain.log       # human-readable
tail -f logs/blockchain.jsonl     # structured JSON events
```

---

## Security Notes

- **Never commit `.env`** — it contains your private key.
- Use a **dedicated testnet wallet** for development. Never use a wallet holding real funds.
- `BLOCKCHAIN_DRY_RUN=true` is the default — set to `false` only when ready for live transactions.
- The `PRIVATE_KEY` in `.env` is your wallet's raw private key. Treat it like a password.
- For production, consider using a hardware wallet or KMS instead of a raw private key in `.env`.

---

## Disclaimer

This software is for educational and research purposes. Interacting with smart contracts and sending transactions on mainnet involves real financial risk. Always test thoroughly on testnets first.
