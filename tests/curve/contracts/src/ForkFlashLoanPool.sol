// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IERC20ForkFlashLoan {
    function transfer(address to, uint256 amount) external returns (bool);
    function transferFrom(address from, address to, uint256 amount) external returns (bool);
}

interface IFlashLoanSimpleReceiver {
    function executeOperation(
        address asset,
        uint256 amount,
        uint256 premium,
        address initiator,
        bytes calldata params
    ) external returns (bool);
}

contract ForkFlashLoanPool {
    uint256 public premium;

    constructor(uint256 premium_) {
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
        require(IERC20ForkFlashLoan(asset).transfer(receiverAddress, amount), "LOAN_TRANSFER");
        require(
            IFlashLoanSimpleReceiver(receiverAddress).executeOperation(
                asset,
                amount,
                premium,
                receiverAddress,
                params
            ),
            "CALLBACK"
        );
        require(
            IERC20ForkFlashLoan(asset).transferFrom(
                receiverAddress,
                address(this),
                amount + premium
            ),
            "REPAY"
        );
    }
}
