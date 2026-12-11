// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

/**
 * @title TrustRegistry
 * @notice Tamper-evident registry of seller reputation for the Blockchain-AI
 *         Enhanced ONDC marketplace.
 *
 * Why this contract exists
 * -----------------------
 * A trust score that lives only in a marketplace's own database can be edited
 * by whoever operates that database. Writing the score - and the events that
 * caused it to change - to a public chain means every update is signed,
 * timestamped, ordered and permanently auditable by buyers, sellers and
 * regulators without trusting the operator.
 *
 * Access control
 * --------------
 *  - `owner`    : deploys the contract, manages the oracle set.
 *  - `oracles`  : backend signers permitted to record marketplace events.
 *  Sellers cannot write their own score; buyers cannot write anything. This is
 *  the "prevent unauthorized updates" requirement.
 */
contract TrustRegistry {
    // --------------------------------------------------------------------- //
    // Types
    // --------------------------------------------------------------------- //
    struct SellerRecord {
        bool registered;
        uint16 trustScore;              // 0..100
        uint32 successfulTransactions;
        uint32 cancelledTransactions;
        uint32 disputes;
        uint32 fraudEvents;
        uint64 registeredAt;
        uint64 updatedAt;
        bytes32 profileHash;            // keccak256 of the off-chain profile
    }

    // --------------------------------------------------------------------- //
    // Storage
    // --------------------------------------------------------------------- //
    address public owner;
    mapping(address => bool) public oracles;
    mapping(address => SellerRecord) private _sellers;
    address[] private _sellerList;

    /// @dev Guards against the same off-chain transaction being recorded twice.
    mapping(bytes32 => bool) public recordedTransactions;
    /// @dev orderRef => outcome code => recorded. Prevents replayed dispute records.
    mapping(bytes32 => mapping(uint8 => bool)) public recordedDisputeOutcomes;
    /// @dev orderRef => recorded. Prevents replayed fraud events.
    mapping(bytes32 => bool) public recordedFraudEvents;

    uint16 public constant MAX_SCORE = 100;

    // --------------------------------------------------------------------- //
    // Events  (indexed so a client can filter an address' whole history)
    // --------------------------------------------------------------------- //
    event SellerRegistered(address indexed seller, bytes32 profileHash, uint64 timestamp);
    event TransactionRecorded(
        address indexed seller,
        address indexed buyer,
        bytes32 indexed orderRef,
        uint256 amount,
        bool successful,
        uint64 timestamp
    );
    event TrustScoreUpdated(
        address indexed seller, uint16 previousScore, uint16 newScore, uint64 timestamp
    );
    event DisputeRecorded(
        address indexed seller, bytes32 indexed orderRef, uint8 outcome, uint64 timestamp
    );
    event FraudEventRecorded(
        address indexed seller,
        bytes32 indexed orderRef,
        uint16 fraudProbabilityBps,
        uint64 timestamp
    );
    event OracleUpdated(address indexed oracle, bool enabled);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);

    // --------------------------------------------------------------------- //
    // Modifiers
    // --------------------------------------------------------------------- //
    modifier onlyOwner() {
        require(msg.sender == owner, "TrustRegistry: caller is not the owner");
        _;
    }

    modifier onlyOracle() {
        require(
            oracles[msg.sender] || msg.sender == owner,
            "TrustRegistry: caller is not an authorised oracle"
        );
        _;
    }

    modifier validAddress(address a) {
        require(a != address(0), "TrustRegistry: zero address");
        _;
    }

    // --------------------------------------------------------------------- //
    // Construction
    // --------------------------------------------------------------------- //
    constructor() {
        owner = msg.sender;
        oracles[msg.sender] = true;
        emit OracleUpdated(msg.sender, true);
        emit OwnershipTransferred(address(0), msg.sender);
    }

    // --------------------------------------------------------------------- //
    // Administration
    // --------------------------------------------------------------------- //
    function setOracle(address oracle, bool enabled) external onlyOwner validAddress(oracle) {
        oracles[oracle] = enabled;
        emit OracleUpdated(oracle, enabled);
    }

    function transferOwnership(address newOwner) external onlyOwner validAddress(newOwner) {
        address previous = owner;
        owner = newOwner;
        oracles[newOwner] = true;
        emit OwnershipTransferred(previous, newOwner);
    }

    // --------------------------------------------------------------------- //
    // Seller lifecycle
    // --------------------------------------------------------------------- //
    /**
     * @notice Register a seller and anchor a hash of their off-chain profile.
     * @param seller       The seller's Ethereum address (their MetaMask account).
     * @param profileHash  keccak256 of the canonical off-chain profile document.
     * @param initialScore Starting trust score (the marketplace's neutral baseline).
     */
    function registerSeller(address seller, bytes32 profileHash, uint16 initialScore)
        external
        onlyOracle
        validAddress(seller)
    {
        require(!_sellers[seller].registered, "TrustRegistry: seller already registered");
        require(initialScore <= MAX_SCORE, "TrustRegistry: score out of range");

        _sellers[seller] = SellerRecord({
            registered: true,
            trustScore: initialScore,
            successfulTransactions: 0,
            cancelledTransactions: 0,
            disputes: 0,
            fraudEvents: 0,
            registeredAt: uint64(block.timestamp),
            updatedAt: uint64(block.timestamp),
            profileHash: profileHash
        });
        _sellerList.push(seller);

        emit SellerRegistered(seller, profileHash, uint64(block.timestamp));
    }

    /**
     * @notice Record the outcome of a marketplace transaction.
     * @param orderRef keccak256 reference to the off-chain order. Recording the
     *                 same reference twice is rejected, which prevents an
     *                 operator from inflating a seller's history by replaying
     *                 one successful order.
     */
    function recordTransaction(
        address seller,
        address buyer,
        bytes32 orderRef,
        uint256 amount,
        bool successful
    ) external onlyOracle validAddress(seller) validAddress(buyer) {
        require(_sellers[seller].registered, "TrustRegistry: seller not registered");
        require(orderRef != bytes32(0), "TrustRegistry: invalid order reference");
        require(!recordedTransactions[orderRef], "TrustRegistry: transaction already recorded");

        recordedTransactions[orderRef] = true;
        SellerRecord storage s = _sellers[seller];
        if (successful) {
            s.successfulTransactions += 1;
        } else {
            s.cancelledTransactions += 1;
        }
        s.updatedAt = uint64(block.timestamp);

        emit TransactionRecorded(
            seller, buyer, orderRef, amount, successful, uint64(block.timestamp)
        );
    }

    /**
     * @notice Publish a recomputed trust score.
     * @dev The arithmetic itself runs off-chain (it needs ML outputs and rating
     *      data that do not belong on a public ledger); what the chain provides
     *      is an immutable, ordered, signed record of what was published and when.
     */
    function updateTrustScore(address seller, uint16 newScore)
        external
        onlyOracle
        validAddress(seller)
    {
        require(_sellers[seller].registered, "TrustRegistry: seller not registered");
        require(newScore <= MAX_SCORE, "TrustRegistry: score out of range");

        SellerRecord storage s = _sellers[seller];
        uint16 previous = s.trustScore;
        s.trustScore = newScore;
        s.updatedAt = uint64(block.timestamp);

        emit TrustScoreUpdated(seller, previous, newScore, uint64(block.timestamp));
    }

    /**
     * @param outcome 0 = opened, 1 = refunded to buyer, 2 = released to seller,
     *                3 = escalated to admin
     */
    function recordDispute(address seller, bytes32 orderRef, uint8 outcome)
        external
        onlyOracle
        validAddress(seller)
    {
        require(_sellers[seller].registered, "TrustRegistry: seller not registered");
        require(orderRef != bytes32(0), "TrustRegistry: invalid order reference");
        require(outcome <= 3, "TrustRegistry: invalid outcome code");
        // Replay guard, matching recordTransaction: without it a faulty or
        // compromised oracle could inflate a seller's dispute count without
        // limit by resubmitting the same order reference.
        require(
            !recordedDisputeOutcomes[orderRef][outcome],
            "TrustRegistry: dispute outcome already recorded"
        );
        recordedDisputeOutcomes[orderRef][outcome] = true;

        if (outcome == 0) {
            _sellers[seller].disputes += 1;
        }
        _sellers[seller].updatedAt = uint64(block.timestamp);

        emit DisputeRecorded(seller, orderRef, outcome, uint64(block.timestamp));
    }

    /**
     * @param fraudProbabilityBps Model output in basis points (0..10000), so the
     *        probability is stored exactly without floating point.
     */
    function recordFraudEvent(address seller, bytes32 orderRef, uint16 fraudProbabilityBps)
        external
        onlyOracle
        validAddress(seller)
    {
        require(_sellers[seller].registered, "TrustRegistry: seller not registered");
        require(fraudProbabilityBps <= 10000, "TrustRegistry: probability out of range");
        require(orderRef != bytes32(0), "TrustRegistry: invalid order reference");
        // Replay guard: one fraud event per order reference.
        require(!recordedFraudEvents[orderRef], "TrustRegistry: fraud event already recorded");
        recordedFraudEvents[orderRef] = true;

        _sellers[seller].fraudEvents += 1;
        _sellers[seller].updatedAt = uint64(block.timestamp);

        emit FraudEventRecorded(seller, orderRef, fraudProbabilityBps, uint64(block.timestamp));
    }

    // --------------------------------------------------------------------- //
    // Views
    // --------------------------------------------------------------------- //
    function getTrustScore(address seller) external view returns (uint16) {
        require(_sellers[seller].registered, "TrustRegistry: seller not registered");
        return _sellers[seller].trustScore;
    }

    function getSeller(address seller)
        external
        view
        returns (
            bool registered,
            uint16 trustScore,
            uint32 successfulTransactions,
            uint32 cancelledTransactions,
            uint32 disputes,
            uint32 fraudEvents,
            uint64 registeredAt,
            uint64 updatedAt,
            bytes32 profileHash
        )
    {
        SellerRecord storage s = _sellers[seller];
        return (
            s.registered,
            s.trustScore,
            s.successfulTransactions,
            s.cancelledTransactions,
            s.disputes,
            s.fraudEvents,
            s.registeredAt,
            s.updatedAt,
            s.profileHash
        );
    }

    function isRegistered(address seller) external view returns (bool) {
        return _sellers[seller].registered;
    }

    function sellerCount() external view returns (uint256) {
        return _sellerList.length;
    }

    function sellerAt(uint256 index) external view returns (address) {
        require(index < _sellerList.length, "TrustRegistry: index out of bounds");
        return _sellerList[index];
    }
}
