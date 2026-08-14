// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {CurveStableArbExecutor} from "../src/CurveStableArbExecutor.sol";

contract MockToken {
    string public name = "Mock USD";
    string public symbol = "mUSD";
    uint8 public decimals = 18;

    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    function mint(address to, uint256 amount) external {
        balanceOf[to] += amount;
    }

    function approve(address spender, uint256 amount) external returns (bool) {
        allowance[msg.sender][spender] = amount;
        return true;
    }

    function transfer(address to, uint256 amount) external returns (bool) {
        require(balanceOf[msg.sender] >= amount, "BALANCE");
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        require(balanceOf[from] >= amount, "BALANCE");
        require(allowance[from][msg.sender] >= amount, "ALLOWANCE");
        allowance[from][msg.sender] -= amount;
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        return true;
    }
}

contract MockAavePool {
    MockToken public immutable token;
    uint256 public premium;

    constructor(MockToken token_, uint256 premium_) {
        token = token_;
        premium = premium_;
    }

    function flashLoanSimple(
        address receiverAddress,
        address asset,
        uint256 amount,
        bytes calldata params,
        uint16 referralCode
    ) external {
        referralCode;
        require(asset == address(token), "ASSET");
        require(token.transfer(receiverAddress, amount), "LOAN_TRANSFER");
        (bool success, bytes memory reason) = receiverAddress.call(
            abi.encodeWithSignature(
                "executeOperation(address,uint256,uint256,address,bytes)",
                asset,
                amount,
                premium,
                receiverAddress,
                params
            )
        );
        if (!success) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
        require(token.transferFrom(receiverAddress, address(this), amount + premium), "REPAY");
    }
}

contract MockPayoutTarget {
    MockToken public immutable token;

    constructor(MockToken token_) {
        token = token_;
    }

    function payout(uint256 amount) external {
        require(token.transfer(msg.sender, amount), "PAYOUT");
    }
}

contract MockApprovalSwapTarget {
    MockToken public immutable token;

    constructor(MockToken token_) {
        token = token_;
    }

    function swap(uint256 amountIn, uint256 amountOut) external {
        require(token.transferFrom(msg.sender, address(this), amountIn), "PULL");
        require(token.transfer(msg.sender, amountOut), "PAYOUT");
    }
}

contract CurveStableArbExecutorTest {
    MockToken token;
    MockAavePool pool;
    CurveStableArbExecutor executor;
    MockPayoutTarget target;
    MockApprovalSwapTarget swapTarget;
    address profitRecipient = address(0xBEEF);

    function setUp() public {
        token = new MockToken();
        pool = new MockAavePool(token, 1);
        executor = new CurveStableArbExecutor(
            address(pool),
            profitRecipient,
            1_000_000 ether,
            0,
            100
        );
        target = new MockPayoutTarget(token);
        swapTarget = new MockApprovalSwapTarget(token);

        token.mint(address(pool), 1_000_000 ether);
        token.mint(address(target), 1_000_000 ether);
        token.mint(address(swapTarget), 1_000_000 ether);
        executor.setAllowedToken(address(token), true);
        executor.setAllowedTarget(address(target), true);
        executor.setAllowedTarget(address(swapTarget), true);
    }

    function testProfitableFlashLoanSendsProfitAndRepaysPool() public {
        uint256 poolBefore = token.balanceOf(address(pool));
        CurveStableArbExecutor.FlashLoanParams memory params = _singlePayoutParams(110, 10);

        executor.executeFlashLoan(address(token), 100, params);

        assert(token.balanceOf(address(pool)) == poolBefore + 1);
        assert(token.balanceOf(profitRecipient) == 109);
        assert(token.balanceOf(address(executor)) == 0);
    }

    function testRevertsWhenProfitBelowMinimum() public {
        CurveStableArbExecutor.FlashLoanParams memory params = _singlePayoutParams(10, 50);

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}

        assert(token.balanceOf(profitRecipient) == 0);
    }

    function testRevertsWhenKilled() public {
        executor.setKilled(true);
        CurveStableArbExecutor.FlashLoanParams memory params = _singlePayoutParams(110, 10);

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function testRevertsWhenTokenNotAllowed() public {
        MockToken otherToken = new MockToken();
        CurveStableArbExecutor.FlashLoanParams memory params = _singlePayoutParams(110, 10);

        try executor.executeFlashLoan(address(otherToken), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function testRevertsWhenTradeTooLarge() public {
        executor.setLimits(99, 0, 100);
        CurveStableArbExecutor.FlashLoanParams memory params = _singlePayoutParams(110, 10);

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function testRevertsWhenTargetNotAllowed() public {
        MockPayoutTarget unallowedTarget = new MockPayoutTarget(token);
        token.mint(address(unallowedTarget), 1_000 ether);

        CurveStableArbExecutor.SwapCall[] memory calls = new CurveStableArbExecutor.SwapCall[](1);
        calls[0] = CurveStableArbExecutor.SwapCall({
            target: address(unallowedTarget),
            data: abi.encodeWithSignature("payout(uint256)", 110),
            value: 0,
            approvalToken: address(0),
            approvalSpender: address(0),
            approvalAmount: 0
        });
        CurveStableArbExecutor.FlashLoanParams memory params = CurveStableArbExecutor
            .FlashLoanParams({
            calls: calls,
            profitToken: address(token),
            minNetProfit: 10,
            deadline: block.timestamp + 1
        });

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function testRevertsWhenExpired() public {
        CurveStableArbExecutor.SwapCall[] memory calls = new CurveStableArbExecutor.SwapCall[](1);
        calls[0] = CurveStableArbExecutor.SwapCall({
            target: address(target),
            data: abi.encodeWithSignature("payout(uint256)", 110),
            value: 0,
            approvalToken: address(0),
            approvalSpender: address(0),
            approvalAmount: 0
        });
        CurveStableArbExecutor.FlashLoanParams memory params = CurveStableArbExecutor
            .FlashLoanParams({
            calls: calls,
            profitToken: address(token),
            minNetProfit: 10,
            deadline: 0
        });

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function testProfitableSwapApprovesTargetThenResetsAllowance() public {
        uint256 poolBefore = token.balanceOf(address(pool));
        CurveStableArbExecutor.SwapCall[] memory calls = new CurveStableArbExecutor.SwapCall[](1);
        calls[0] = CurveStableArbExecutor.SwapCall({
            target: address(swapTarget),
            data: abi.encodeWithSignature("swap(uint256,uint256)", 100, 111),
            value: 0,
            approvalToken: address(token),
            approvalSpender: address(swapTarget),
            approvalAmount: 100
        });
        CurveStableArbExecutor.FlashLoanParams memory params = CurveStableArbExecutor
            .FlashLoanParams({
            calls: calls,
            profitToken: address(token),
            minNetProfit: 10,
            deadline: block.timestamp + 1
        });

        executor.executeFlashLoan(address(token), 100, params);

        assert(token.balanceOf(address(pool)) == poolBefore + 1);
        assert(token.balanceOf(profitRecipient) == 10);
        assert(token.allowance(address(executor), address(swapTarget)) == 0);
        assert(token.balanceOf(address(executor)) == 0);
    }

    function testRevertsWhenApprovalTokenNotAllowed() public {
        MockToken otherToken = new MockToken();
        CurveStableArbExecutor.SwapCall[] memory calls = new CurveStableArbExecutor.SwapCall[](1);
        calls[0] = CurveStableArbExecutor.SwapCall({
            target: address(swapTarget),
            data: abi.encodeWithSignature("swap(uint256,uint256)", 100, 111),
            value: 0,
            approvalToken: address(otherToken),
            approvalSpender: address(swapTarget),
            approvalAmount: 100
        });
        CurveStableArbExecutor.FlashLoanParams memory params = CurveStableArbExecutor
            .FlashLoanParams({
            calls: calls,
            profitToken: address(token),
            minNetProfit: 10,
            deadline: block.timestamp + 1
        });

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function testRevertsWhenApprovalSpenderNotAllowed() public {
        MockApprovalSwapTarget unallowedSwapTarget = new MockApprovalSwapTarget(token);
        token.mint(address(unallowedSwapTarget), 1_000 ether);
        CurveStableArbExecutor.SwapCall[] memory calls = new CurveStableArbExecutor.SwapCall[](1);
        calls[0] = CurveStableArbExecutor.SwapCall({
            target: address(swapTarget),
            data: abi.encodeWithSignature("swap(uint256,uint256)", 100, 111),
            value: 0,
            approvalToken: address(token),
            approvalSpender: address(unallowedSwapTarget),
            approvalAmount: 100
        });
        CurveStableArbExecutor.FlashLoanParams memory params = CurveStableArbExecutor
            .FlashLoanParams({
            calls: calls,
            profitToken: address(token),
            minNetProfit: 10,
            deadline: block.timestamp + 1
        });

        try executor.executeFlashLoan(address(token), 100, params) {
            revert("expected revert");
        } catch {}
    }

    function _singlePayoutParams(
        uint256 payoutAmount,
        uint256 minNetProfit
    ) internal view returns (CurveStableArbExecutor.FlashLoanParams memory) {
        CurveStableArbExecutor.SwapCall[] memory calls = new CurveStableArbExecutor.SwapCall[](1);
        calls[0] = CurveStableArbExecutor.SwapCall({
            target: address(target),
            data: abi.encodeWithSignature("payout(uint256)", payoutAmount),
            value: 0,
            approvalToken: address(0),
            approvalSpender: address(0),
            approvalAmount: 0
        });
        return CurveStableArbExecutor.FlashLoanParams({
            calls: calls,
            profitToken: address(token),
            minNetProfit: minNetProfit,
            deadline: block.timestamp + 1
        });
    }
}
