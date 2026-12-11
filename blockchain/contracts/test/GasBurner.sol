// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

/**
 * Test double for the gas-stipend fix in MarketplaceEscrow._pay().
 *
 * A recipient contract whose fallback consumes unbounded gas used to be able to
 * revert the ENTIRE payout transaction: with all remaining gas forwarded, the
 * 63/64 rule left the escrow too little to finish, so the pull-over-push
 * fallback it was supposed to trigger never ran. In a split dispute resolution
 * that also took the other party's payment down with it.
 *
 * With a capped stipend the call simply fails, and the escrow credits
 * `pendingWithdrawals` as designed.
 */
contract GasBurner {
    uint256 public sink;

    receive() external payable {
        // Burn far more than any sane stipend, without an explicit revert.
        for (uint256 i = 0; i < 100000; i++) {
            sink = i;
        }
    }
}
