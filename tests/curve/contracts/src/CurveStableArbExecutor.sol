// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IERC20Minimal {
    function approve(address spender, uint256 amount) external returns (bool);
    function balanceOf(address account) external view returns (uint256);
    function transfer(address to, uint256 amount) external returns (bool);
}

interface IAaveV3PoolMinimal {
    function flashLoanSimple(
        address receiverAddress,
        address asset,
        uint256 amount,
        bytes calldata params,
        uint16 referralCode
    ) external;
}

contract CurveStableArbExecutor {
    struct SwapCall {
        address target;
        bytes data;
        uint256 value;
        address approvalToken;
        address approvalSpender;
        uint256 approvalAmount;
    }

    struct FlashLoanParams {
        SwapCall[] calls;
        address profitToken;
        uint256 minNetProfit;
        uint256 deadline;
    }

    address public immutable pool;
    address public owner;
    address public profitRecipient;
    bool public killed;
    uint256 public maxTradeSize;
    uint256 public maxGasPrice;
    uint256 public maxSlippageBps;

    mapping(address => bool) public allowedTokens;
    mapping(address => bool) public allowedTargets;

    error NotOwner();
    error Killed();
    error TokenNotAllowed(address token);
    error TargetNotAllowed(address target);
    error TradeTooLarge(uint256 amount);
    error GasTooHigh(uint256 gasPrice);
    error BadInitiator(address initiator);
    error BadCaller(address caller);
    error BadProfitToken(address token);
    error Expired(uint256 deadline);
    error SwapFailed(address target, bytes reason);
    error ProfitBelowMinimum(uint256 actual, uint256 required);

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    constructor(
        address pool_,
        address profitRecipient_,
        uint256 maxTradeSize_,
        uint256 maxGasPrice_,
        uint256 maxSlippageBps_
    ) {
        owner = msg.sender;
        pool = pool_;
        profitRecipient = profitRecipient_;
        maxTradeSize = maxTradeSize_;
        maxGasPrice = maxGasPrice_;
        maxSlippageBps = maxSlippageBps_;
    }

    receive() external payable {}

    function setOwner(address owner_) external onlyOwner {
        owner = owner_;
    }

    function setProfitRecipient(address profitRecipient_) external onlyOwner {
        profitRecipient = profitRecipient_;
    }

    function setKilled(bool killed_) external onlyOwner {
        killed = killed_;
    }

    function setLimits(
        uint256 maxTradeSize_,
        uint256 maxGasPrice_,
        uint256 maxSlippageBps_
    ) external onlyOwner {
        maxTradeSize = maxTradeSize_;
        maxGasPrice = maxGasPrice_;
        maxSlippageBps = maxSlippageBps_;
    }

    function setAllowedToken(address token, bool allowed) external onlyOwner {
        allowedTokens[token] = allowed;
    }

    function setAllowedTarget(address target, bool allowed) external onlyOwner {
        allowedTargets[target] = allowed;
    }

    function executeFlashLoan(
        address asset,
        uint256 amount,
        FlashLoanParams calldata params
    ) external onlyOwner {
        _preflight(asset, amount);
        IAaveV3PoolMinimal(pool).flashLoanSimple(
            address(this),
            asset,
            amount,
            abi.encode(params),
            0
        );
    }

    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes calldata encodedParams
    ) external returns (bool) {
        if (msg.sender != pool) revert BadCaller(msg.sender);
        if (initiator != address(this)) revert BadInitiator(initiator);
        _preflight(asset, amount);

        FlashLoanParams memory params = abi.decode(encodedParams, (FlashLoanParams));
        if (params.profitToken != asset) revert BadProfitToken(params.profitToken);
        if (params.deadline < block.timestamp) revert Expired(params.deadline);

        for (uint256 i; i < params.calls.length; i++) {
            SwapCall memory swapCall = params.calls[i];
            if (!allowedTargets[swapCall.target]) revert TargetNotAllowed(swapCall.target);
            _approveSwapCall(swapCall);
            (bool success, bytes memory reason) = swapCall.target.call{value: swapCall.value}(
                swapCall.data
            );
            if (!success) revert SwapFailed(swapCall.target, reason);
            _resetSwapApproval(swapCall);
        }

        uint256 owed = amount + premium;
        uint256 balance = IERC20Minimal(asset).balanceOf(address(this));
        uint256 requiredBalance = owed + params.minNetProfit;
        if (balance < requiredBalance) {
            revert ProfitBelowMinimum(balance > owed ? balance - owed : 0, params.minNetProfit);
        }

        uint256 profit = balance - owed;
        if (profit > 0) {
            _safeTransfer(asset, profitRecipient, profit);
        }
        _safeApprove(asset, pool, owed);
        return true;
    }

    function _preflight(address asset, uint256 amount) internal view {
        if (killed) revert Killed();
        if (!allowedTokens[asset]) revert TokenNotAllowed(asset);
        if (amount > maxTradeSize) revert TradeTooLarge(amount);
        if (maxGasPrice > 0 && tx.gasprice > maxGasPrice) revert GasTooHigh(tx.gasprice);
    }

    function _safeApprove(address token, address spender, uint256 amount) internal {
        bool success = IERC20Minimal(token).approve(spender, 0);
        require(success, "APPROVE_RESET_FAILED");
        success = IERC20Minimal(token).approve(spender, amount);
        require(success, "APPROVE_FAILED");
    }

    function _approveSwapCall(SwapCall memory swapCall) internal {
        if (swapCall.approvalAmount == 0) return;
        if (!allowedTokens[swapCall.approvalToken]) revert TokenNotAllowed(swapCall.approvalToken);
        if (!allowedTargets[swapCall.approvalSpender]) {
            revert TargetNotAllowed(swapCall.approvalSpender);
        }
        _safeApprove(swapCall.approvalToken, swapCall.approvalSpender, swapCall.approvalAmount);
    }

    function _resetSwapApproval(SwapCall memory swapCall) internal {
        if (swapCall.approvalAmount == 0) return;
        _safeApprove(swapCall.approvalToken, swapCall.approvalSpender, 0);
    }

    function _safeTransfer(address token, address to, uint256 amount) internal {
        bool success = IERC20Minimal(token).transfer(to, amount);
        require(success, "TRANSFER_FAILED");
    }
}
