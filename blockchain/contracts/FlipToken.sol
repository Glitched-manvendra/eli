// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/**
 * @title FlipToken
 * @notice ERC-20 token for the Momentum Flip trading agent testnet.
 *
 * Features:
 * - Standard ERC-20: transfer, approve, transferFrom, balanceOf, allowance.
 * - Mintable: owner and addresses with MINTER_ROLE can mint new tokens.
 * - Burnable: any holder can burn their own tokens.
 * - Role-based access: owner can grant/revoke MINTER_ROLE.
 * - Deployable on Ethereum Sepolia, Base Sepolia, or Hyperliquid testnet.
 *
 * Deployment:
 *   npx hardhat run scripts/deploy.js --network sepolia
 *   OR via contract.py deploy() function in this project.
 */
contract FlipToken {

    // ----------------------------------------------------------------
    // State
    // ----------------------------------------------------------------

    string  public name;
    string  public symbol;
    uint8   public decimals;
    uint256 public totalSupply;

    address public owner;

    mapping(address => uint256) private _balances;
    mapping(address => mapping(address => uint256)) private _allowances;
    mapping(address => bool) public minters;

    // ----------------------------------------------------------------
    // Events
    // ----------------------------------------------------------------

    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);
    event Mint(address indexed to, uint256 amount);
    event Burn(address indexed from, uint256 amount);
    event MinterAdded(address indexed account);
    event MinterRemoved(address indexed account);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);

    // ----------------------------------------------------------------
    // Modifiers
    // ----------------------------------------------------------------

    modifier onlyOwner() {
        require(msg.sender == owner, "FlipToken: caller is not the owner");
        _;
    }

    modifier onlyMinter() {
        require(
            msg.sender == owner || minters[msg.sender],
            "FlipToken: caller does not have minter role"
        );
        _;
    }

    // ----------------------------------------------------------------
    // Constructor
    // ----------------------------------------------------------------

    /**
     * @param _name     Token name (e.g. "Flip Token")
     * @param _symbol   Token symbol (e.g. "FLIP")
     * @param _decimals Decimal places (18 for standard ERC-20)
     * @param _initialSupply Initial supply minted to deployer (in base units)
     */
    constructor(
        string memory _name,
        string memory _symbol,
        uint8  _decimals,
        uint256 _initialSupply
    ) {
        name     = _name;
        symbol   = _symbol;
        decimals = _decimals;
        owner    = msg.sender;

        if (_initialSupply > 0) {
            _mint(msg.sender, _initialSupply);
        }
    }

    // ----------------------------------------------------------------
    // ERC-20 Core
    // ----------------------------------------------------------------

    /**
     * @notice Returns the token balance of `account`.
     */
    function balanceOf(address account) public view returns (uint256) {
        return _balances[account];
    }

    /**
     * @notice Transfer `amount` tokens from caller to `to`.
     * @return success True if transfer succeeded.
     */
    function transfer(address to, uint256 amount) public returns (bool) {
        _transfer(msg.sender, to, amount);
        return true;
    }

    /**
     * @notice Returns the remaining allowance that `spender` can use on behalf of `owner`.
     */
    function allowance(address _owner, address spender) public view returns (uint256) {
        return _allowances[_owner][spender];
    }

    /**
     * @notice Approve `spender` to spend `amount` tokens on behalf of caller.
     * @return success True if approval succeeded.
     */
    function approve(address spender, uint256 amount) public returns (bool) {
        _approve(msg.sender, spender, amount);
        return true;
    }

    /**
     * @notice Transfer `amount` tokens from `from` to `to` using allowance.
     * @return success True if transfer succeeded.
     */
    function transferFrom(address from, address to, uint256 amount) public returns (bool) {
        uint256 currentAllowance = _allowances[from][msg.sender];
        require(currentAllowance >= amount, "FlipToken: transfer amount exceeds allowance");
        unchecked {
            _approve(from, msg.sender, currentAllowance - amount);
        }
        _transfer(from, to, amount);
        return true;
    }

    /**
     * @notice Increase the allowance granted to `spender`.
     */
    function increaseAllowance(address spender, uint256 addedValue) public returns (bool) {
        _approve(msg.sender, spender, _allowances[msg.sender][spender] + addedValue);
        return true;
    }

    /**
     * @notice Decrease the allowance granted to `spender`.
     */
    function decreaseAllowance(address spender, uint256 subtractedValue) public returns (bool) {
        uint256 current = _allowances[msg.sender][spender];
        require(current >= subtractedValue, "FlipToken: decreased allowance below zero");
        unchecked {
            _approve(msg.sender, spender, current - subtractedValue);
        }
        return true;
    }

    // ----------------------------------------------------------------
    // Mint
    // ----------------------------------------------------------------

    /**
     * @notice Mint `amount` new tokens to address `to`.
     * @dev Only callable by owner or addresses with minter role.
     * @param to     Recipient of minted tokens.
     * @param amount Amount to mint in base units.
     */
    function mint(address to, uint256 amount) external onlyMinter {
        require(to != address(0), "FlipToken: mint to zero address");
        require(amount > 0, "FlipToken: mint amount must be > 0");
        _mint(to, amount);
    }

    /**
     * @notice Convenience: mint tokens using human-readable amount.
     * @dev Multiplies by 10^decimals internally.
     * @param to            Recipient address.
     * @param humanAmount   Amount in human units (e.g. 100 for 100 FLIP).
     */
    function mintHuman(address to, uint256 humanAmount) external onlyMinter {
        _mint(to, humanAmount * (10 ** uint256(decimals)));
    }

    // ----------------------------------------------------------------
    // Burn
    // ----------------------------------------------------------------

    /**
     * @notice Burn `amount` tokens from caller's balance.
     * @param amount Amount to burn in base units.
     */
    function burn(uint256 amount) external {
        require(_balances[msg.sender] >= amount, "FlipToken: burn amount exceeds balance");
        _balances[msg.sender] -= amount;
        totalSupply -= amount;
        emit Burn(msg.sender, amount);
        emit Transfer(msg.sender, address(0), amount);
    }

    // ----------------------------------------------------------------
    // Role Management
    // ----------------------------------------------------------------

    /**
     * @notice Grant minter role to `account`.
     */
    function addMinter(address account) external onlyOwner {
        require(account != address(0), "FlipToken: zero address");
        minters[account] = true;
        emit MinterAdded(account);
    }

    /**
     * @notice Revoke minter role from `account`.
     */
    function removeMinter(address account) external onlyOwner {
        minters[account] = false;
        emit MinterRemoved(account);
    }

    /**
     * @notice Transfer contract ownership to `newOwner`.
     */
    function transferOwnership(address newOwner) external onlyOwner {
        require(newOwner != address(0), "FlipToken: new owner is zero address");
        emit OwnershipTransferred(owner, newOwner);
        owner = newOwner;
    }

    // ----------------------------------------------------------------
    // View Helpers
    // ----------------------------------------------------------------

    /**
     * @notice Returns total supply in human-readable units.
     */
    function totalSupplyHuman() external view returns (uint256) {
        return totalSupply / (10 ** uint256(decimals));
    }

    /**
     * @notice Returns balance of `account` in human-readable units.
     */
    function balanceOfHuman(address account) external view returns (uint256) {
        return _balances[account] / (10 ** uint256(decimals));
    }

    // ----------------------------------------------------------------
    // Internal
    // ----------------------------------------------------------------

    function _transfer(address from, address to, uint256 amount) internal {
        require(from != address(0), "FlipToken: transfer from zero address");
        require(to   != address(0), "FlipToken: transfer to zero address");
        require(_balances[from] >= amount, "FlipToken: transfer amount exceeds balance");

        unchecked {
            _balances[from] -= amount;
            _balances[to]   += amount;
        }
        emit Transfer(from, to, amount);
    }

    function _mint(address to, uint256 amount) internal {
        _balances[to] += amount;
        totalSupply   += amount;
        emit Mint(to, amount);
        emit Transfer(address(0), to, amount);
    }

    function _approve(address _owner, address spender, uint256 amount) internal {
        require(_owner   != address(0), "FlipToken: approve from zero address");
        require(spender  != address(0), "FlipToken: approve to zero address");
        _allowances[_owner][spender] = amount;
        emit Approval(_owner, spender, amount);
    }
}
