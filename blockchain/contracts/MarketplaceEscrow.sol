// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

import "./TrustRegistry.sol";

/**
 * @title MarketplaceEscrow
 * @notice Holds buyer funds until an order completes, and executes the outcome
 *         of the marketplace's automated dispute-resolution engine.
 *
 * Money flow
 * ----------
 *   buyer --createOrder{value}--> [contract holds funds]
 *      buyer confirms  -> confirmDelivery()  -> funds to seller
 *      buyer disputes  -> raiseDispute()     -> funds stay locked
 *                         resolveDispute()   -> refund buyer OR release seller
 *                                               OR split (partial refund)
 *
 * Security properties implemented here
 * ------------------------------------
 *   * Reentrancy: a `nonReentrant` mutex plus the checks-effects-interactions
 *     ordering - state is finalised BEFORE any ether is sent.
 *   * Double payment:  an order id can only be funded once (`Status.None` check).
 *   * Double refund / double release: every terminal path requires
 *     `Status.Funded` or `Status.Disputed` and immediately writes a terminal
 *     status, so a second call reverts.
 *   * Unauthorized resolution: only an authorised arbiter may resolve.
 *   * Invalid order / addresses / values: explicit requires on every input.
 *   * Pull-over-push withdrawal fallback: if a direct transfer fails (e.g. the
 *     recipient is a contract that rejects ether) the amount is credited to a
 *     withdrawable balance instead of bricking the order.
 */
contract MarketplaceEscrow {
    // --------------------------------------------------------------------- //
    // Types
    // --------------------------------------------------------------------- //
    enum Status {
        None,       // 0 - never created
        Funded,     // 1 - buyer's ether held by this contract
        Completed,  // 2 - released to seller
        Refunded,   // 3 - returned to buyer
        Disputed,   // 4 - locked pending resolution
        Cancelled   // 5 - cancelled before fulfilment
    }

    enum Resolution {
        RefundBuyer,    // 0
        ReleaseSeller,  // 1
        PartialRefund   // 2
    }

    struct EscrowOrder {
        address payable buyer;
        address payable seller;
        uint256 amount;
        Status status;
        uint64 createdAt;
        uint64 resolvedAt;
        bytes32 orderRef;      // keccak256 of the off-chain order identifier
        bytes32 evidenceHash;  // keccak256 of dispute evidence, set on dispute
    }

    // --------------------------------------------------------------------- //
    // Storage
    // --------------------------------------------------------------------- //
    address public owner;
    TrustRegistry public trustRegistry;

    mapping(address => bool) public arbiters;
    mapping(uint256 => EscrowOrder) private _orders;
    mapping(address => uint256) public pendingWithdrawals;

    uint256 public orderCount;
    uint256 public totalLocked;

    /// @dev Reentrancy mutex. 1 = idle, 2 = executing.
    uint256 private _reentrancyStatus = 1;

    /// @dev How long a funded order waits before the seller may claim it.
    uint256 public autoReleaseDelay = 14 days;
    uint256 public constant MIN_AUTO_RELEASE_DELAY = 1 days;
    uint256 public constant MAX_AUTO_RELEASE_DELAY = 90 days;

    // --------------------------------------------------------------------- //
    // Events
    // --------------------------------------------------------------------- //
    event OrderCreated(
        uint256 indexed orderId,
        address indexed buyer,
        address indexed seller,
        uint256 amount,
        bytes32 orderRef,
        uint64 timestamp
    );
    event DeliveryConfirmed(uint256 indexed orderId, address indexed buyer, uint64 timestamp);
    event FundsReleased(
        uint256 indexed orderId, address indexed seller, uint256 amount, uint64 timestamp
    );
    event FundsRefunded(
        uint256 indexed orderId, address indexed buyer, uint256 amount, uint64 timestamp
    );
    event DisputeRaised(
        uint256 indexed orderId, address indexed buyer, bytes32 evidenceHash, uint64 timestamp
    );
    event DisputeResolved(
        uint256 indexed orderId,
        Resolution resolution,
        uint256 buyerAmount,
        uint256 sellerAmount,
        address indexed resolvedBy,
        uint64 timestamp
    );
    event OrderCancelled(uint256 indexed orderId, uint64 timestamp);
    event ArbiterUpdated(address indexed arbiter, bool enabled);
    event AutoReleased(
        uint256 indexed orderId, address indexed seller, uint256 amount, uint64 timestamp
    );
    event AutoReleaseDelayUpdated(uint256 newDelay);
    event WithdrawalCredited(address indexed payee, uint256 amount);
    event Withdrawn(address indexed payee, uint256 amount);

    // --------------------------------------------------------------------- //
    // Modifiers
    // --------------------------------------------------------------------- //
    modifier onlyOwner() {
        require(msg.sender == owner, "Escrow: caller is not the owner");
        _;
    }

    modifier onlyArbiter() {
        require(
            arbiters[msg.sender] || msg.sender == owner, "Escrow: caller is not an arbiter"
        );
        _;
    }

    modifier nonReentrant() {
        require(_reentrancyStatus == 1, "Escrow: reentrant call");
        _reentrancyStatus = 2;
        _;
        _reentrancyStatus = 1;
    }

    modifier orderExists(uint256 orderId) {
        require(
            _orders[orderId].status != Status.None, "Escrow: order does not exist"
        );
        _;
    }

    // --------------------------------------------------------------------- //
    // Construction
    // --------------------------------------------------------------------- //
    constructor(address trustRegistryAddress) {
        owner = msg.sender;
        arbiters[msg.sender] = true;
        emit ArbiterUpdated(msg.sender, true);
        if (trustRegistryAddress != address(0)) {
            trustRegistry = TrustRegistry(trustRegistryAddress);
        }
    }

    function setArbiter(address arbiter, bool enabled) external onlyOwner {
        require(arbiter != address(0), "Escrow: zero address");
        arbiters[arbiter] = enabled;
        emit ArbiterUpdated(arbiter, enabled);
    }

    function setTrustRegistry(address trustRegistryAddress) external onlyOwner {
        require(trustRegistryAddress != address(0), "Escrow: zero address");
        trustRegistry = TrustRegistry(trustRegistryAddress);
    }

    // --------------------------------------------------------------------- //
    // Buyer actions
    // --------------------------------------------------------------------- //
    /**
     * @notice Fund a new escrow order. Called from the buyer's MetaMask wallet,
     *         so the buyer's private key signs the payment and the server never
     *         holds it.
     */
    function createOrder(address payable seller, bytes32 orderRef)
        external
        payable
        nonReentrant
        returns (uint256 orderId)
    {
        require(seller != address(0), "Escrow: invalid seller address");
        require(seller != msg.sender, "Escrow: buyer and seller must differ");
        require(msg.value > 0, "Escrow: amount must be greater than zero");
        require(orderRef != bytes32(0), "Escrow: invalid order reference");

        orderId = ++orderCount;
        _orders[orderId] = EscrowOrder({
            buyer: payable(msg.sender),
            seller: seller,
            amount: msg.value,
            status: Status.Funded,
            createdAt: uint64(block.timestamp),
            resolvedAt: 0,
            orderRef: orderRef,
            evidenceHash: bytes32(0)
        });
        totalLocked += msg.value;

        emit OrderCreated(
            orderId, msg.sender, seller, msg.value, orderRef, uint64(block.timestamp)
        );
    }

    /// @notice Buyer confirms delivery; funds go to the seller.
    function confirmDelivery(uint256 orderId) external nonReentrant orderExists(orderId) {
        EscrowOrder storage o = _orders[orderId];
        require(msg.sender == o.buyer, "Escrow: only the buyer can confirm");
        require(o.status == Status.Funded, "Escrow: order is not in a funded state");

        // checks-effects-interactions: finalise state first
        uint256 amount = o.amount;
        o.status = Status.Completed;
        o.resolvedAt = uint64(block.timestamp);
        totalLocked -= amount;

        emit DeliveryConfirmed(orderId, msg.sender, uint64(block.timestamp));
        _pay(o.seller, amount);
        emit FundsReleased(orderId, o.seller, amount, uint64(block.timestamp));
    }

    /**
     * @notice Release an undisputed order to the seller after the buyer has had
     *         `autoReleaseDelay` to confirm or dispute it.
     *
     * Without this, a seller who has shipped goods depends entirely on the
     * buyer acting: `confirmDelivery` is buyer-only and `cancelOrder` refunds
     * the buyer, so a silent buyer could freeze the payment forever. The delay
     * gives the buyer the full dispute window first, and a disputed order is
     * excluded because its status is no longer `Funded`.
     */
    function releaseAfterTimeout(uint256 orderId) external nonReentrant orderExists(orderId) {
        EscrowOrder storage o = _orders[orderId];
        require(
            msg.sender == o.seller || arbiters[msg.sender] || msg.sender == owner,
            "Escrow: only the seller or an arbiter can claim"
        );
        require(o.status == Status.Funded, "Escrow: order is not in a funded state");
        require(
            block.timestamp >= uint256(o.createdAt) + autoReleaseDelay,
            "Escrow: auto-release window has not elapsed"
        );

        uint256 amount = o.amount;
        o.status = Status.Completed;
        o.resolvedAt = uint64(block.timestamp);
        totalLocked -= amount;

        emit AutoReleased(orderId, o.seller, amount, uint64(block.timestamp));
        _pay(o.seller, amount);
        emit FundsReleased(orderId, o.seller, amount, uint64(block.timestamp));
    }

    /// @notice Owner may tune the auto-release window (bounded, so it can never
    ///         be set so short that a buyer loses the chance to dispute).
    function setAutoReleaseDelay(uint256 newDelay) external onlyOwner {
        require(
            newDelay >= MIN_AUTO_RELEASE_DELAY && newDelay <= MAX_AUTO_RELEASE_DELAY,
            "Escrow: delay out of range"
        );
        autoReleaseDelay = newDelay;
        emit AutoReleaseDelayUpdated(newDelay);
    }

    /// @notice Buyer raises a dispute; funds stay locked in the contract.
    function raiseDispute(uint256 orderId, bytes32 evidenceHash)
        external
        orderExists(orderId)
    {
        EscrowOrder storage o = _orders[orderId];
        require(msg.sender == o.buyer, "Escrow: only the buyer can dispute");
        require(o.status == Status.Funded, "Escrow: order is not disputable");

        o.status = Status.Disputed;
        o.evidenceHash = evidenceHash;

        emit DisputeRaised(orderId, msg.sender, evidenceHash, uint64(block.timestamp));
    }

    // --------------------------------------------------------------------- //
    // Seller / arbiter actions
    // --------------------------------------------------------------------- //
    /// @notice Seller cancels an unfulfilled order and returns the funds.
    function cancelOrder(uint256 orderId) external nonReentrant orderExists(orderId) {
        EscrowOrder storage o = _orders[orderId];
        require(
            msg.sender == o.seller || arbiters[msg.sender] || msg.sender == owner,
            "Escrow: not permitted to cancel"
        );
        require(o.status == Status.Funded, "Escrow: order is not cancellable");

        uint256 amount = o.amount;
        o.status = Status.Cancelled;
        o.resolvedAt = uint64(block.timestamp);
        totalLocked -= amount;

        emit OrderCancelled(orderId, uint64(block.timestamp));
        _pay(o.buyer, amount);
        emit FundsRefunded(orderId, o.buyer, amount, uint64(block.timestamp));
    }

    /**
     * @notice Execute the outcome of the dispute-resolution engine.
     * @param buyerBps For PartialRefund, the share returned to the buyer in
     *                 basis points (1..9999). Ignored otherwise.
     *
     * Only an authorised arbiter may call this. The status is written to a
     * terminal value before any transfer, so a repeated or reentrant call
     * reverts on the `Status.Disputed` requirement - this is the
     * "duplicate resolution" protection the assignment asks for.
     */
    function resolveDispute(uint256 orderId, Resolution resolution, uint16 buyerBps)
        external
        nonReentrant
        onlyArbiter
        orderExists(orderId)
    {
        EscrowOrder storage o = _orders[orderId];
        require(o.status == Status.Disputed, "Escrow: order is not disputed");

        uint256 amount = o.amount;
        uint256 buyerAmount;
        uint256 sellerAmount;

        if (resolution == Resolution.RefundBuyer) {
            buyerAmount = amount;
            o.status = Status.Refunded;
        } else if (resolution == Resolution.ReleaseSeller) {
            sellerAmount = amount;
            o.status = Status.Completed;
        } else {
            require(buyerBps > 0 && buyerBps < 10000, "Escrow: invalid split");
            buyerAmount = (amount * buyerBps) / 10000;
            sellerAmount = amount - buyerAmount;
            o.status = Status.Refunded;
        }

        o.resolvedAt = uint64(block.timestamp);
        totalLocked -= amount;

        emit DisputeResolved(
            orderId, resolution, buyerAmount, sellerAmount, msg.sender, uint64(block.timestamp)
        );

        if (buyerAmount > 0) {
            _pay(o.buyer, buyerAmount);
            emit FundsRefunded(orderId, o.buyer, buyerAmount, uint64(block.timestamp));
        }
        if (sellerAmount > 0) {
            _pay(o.seller, sellerAmount);
            emit FundsReleased(orderId, o.seller, sellerAmount, uint64(block.timestamp));
        }
    }

    // --------------------------------------------------------------------- //
    // Payment helpers (pull-over-push fallback)
    // --------------------------------------------------------------------- //
    function _pay(address payable to, uint256 amount) private {
        // A capped gas stipend is what makes the fallback below actually work.
        // Forwarding all remaining gas lets a recipient contract burn it and
        // revert the whole transaction - including the other party's payout in
        // a split resolution - instead of falling through to a withdrawal
        // credit. 30,000 covers a plain transfer plus a simple receive hook.
        (bool ok, ) = to.call{value: amount, gas: 30000}("");
        if (!ok) {
            pendingWithdrawals[to] += amount;
            emit WithdrawalCredited(to, amount);
        }
    }

    function withdraw() external nonReentrant {
        uint256 amount = pendingWithdrawals[msg.sender];
        require(amount > 0, "Escrow: nothing to withdraw");
        pendingWithdrawals[msg.sender] = 0; // effect before interaction
        (bool ok, ) = payable(msg.sender).call{value: amount}("");
        require(ok, "Escrow: withdrawal failed");
        emit Withdrawn(msg.sender, amount);
    }

    // --------------------------------------------------------------------- //
    // Views
    // --------------------------------------------------------------------- //
    function getOrder(uint256 orderId)
        external
        view
        returns (
            address buyer,
            address seller,
            uint256 amount,
            Status status,
            uint64 createdAt,
            uint64 resolvedAt,
            bytes32 orderRef,
            bytes32 evidenceHash
        )
    {
        EscrowOrder storage o = _orders[orderId];
        return (
            o.buyer,
            o.seller,
            o.amount,
            o.status,
            o.createdAt,
            o.resolvedAt,
            o.orderRef,
            o.evidenceHash
        );
    }

    function getStatus(uint256 orderId) external view returns (Status) {
        return _orders[orderId].status;
    }

    /// @dev Reject stray ether: funds must arrive through createOrder so that
    ///      every wei in this contract belongs to an identifiable order.
    receive() external payable {
        revert("Escrow: use createOrder to deposit");
    }
}
