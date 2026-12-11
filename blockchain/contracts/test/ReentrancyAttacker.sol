// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

/**
 * @title ReentrancyAttacker
 * @notice TEST-ONLY contract. It is never deployed by the migrations and is not
 *         part of the marketplace. It exists so the test suite can prove that
 *         MarketplaceEscrow's `nonReentrant` guard and checks-effects-
 *         interactions ordering actually hold.
 */
interface IEscrow {
    function confirmDelivery(uint256 orderId) external;
    function withdraw() external;
}

contract ReentrancyAttacker {
    IEscrow public immutable escrow;
    bool public rejectPayments;
    bool public reentryAttempted;
    bool public reentryFailed;

    constructor(address escrowAddress) {
        escrow = IEscrow(escrowAddress);
    }

    function setRejectPayments(bool value) external {
        rejectPayments = value;
    }

    /// @dev Called when the escrow pays this contract.
    receive() external payable {
        if (rejectPayments) {
            revert("attacker: payments rejected");
        }
        if (!reentryAttempted) {
            reentryAttempted = true;
            // Attempt to re-enter the escrow while it is mid-payout.
            try escrow.confirmDelivery(1) {
                reentryFailed = false; // the guard did NOT hold
            } catch {
                reentryFailed = true; // expected: guard held
            }
        }
    }
}
