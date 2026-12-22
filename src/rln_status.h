#pragma once

// Tells the delivery library whether RLN can serve this node's sends, as the
// status of its RLN plugin (liblogosdelivery_rln.h: get_status and
// logosdelivery_rln_status_changed). The library knows no membership, so the
// reading of rln_module's membership states is here.

#include <chrono>
#include <condition_variable>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>

class RlnModule; // generated from metadata.json#dependencies

/// The status of an RLN plugin, in the library's terms.
struct RlnStatus {
    /// `ready`, `pending`, `action_required` or `failed`.
    std::string state;
    /// rln_module's own words, for logs and developer tools. May be empty.
    std::string detail;

    bool operator==(const RlnStatus&) const = default;
    std::string toJson() const;
};

/// The status a `get_membership_state` reply stands for. Empty for a reply
/// that says nothing about the membership, such as a transient error.
std::optional<RlnStatus> rlnStatusFromMembership(const std::string& reply);

/// Follows the membership of one scope and reports its status to the library.
///
/// `pending` from construction or reset() on. follow() then reads the
/// membership state at once, on every `membership_state_changed` event, and
/// again after each `retryInterval` until the status is `ready`: the steps of a
/// provisioning pass emit no event. When the first reply asks for an action, it
/// is read again before it is reported: the pass that rln_module starts with may
/// not show in the state yet.
class RlnStatusReporter {
public:
    static constexpr std::chrono::milliseconds kRetryInterval{30'000};

    explicit RlnStatusReporter(std::chrono::milliseconds retryInterval = kRetryInterval);
    ~RlnStatusReporter();
    RlnStatusReporter(const RlnStatusReporter&) = delete;
    RlnStatusReporter& operator=(const RlnStatusReporter&) = delete;

    /// The last status. Callable from any thread.
    RlnStatus current() const;

    /// Starts to follow a membership. `rlnModule` is borrowed from modules(),
    /// which outlives this object.
    void follow(RlnModule* rlnModule, std::string registryId, std::string rlnIdentifier);

    /// Reports that RLN cannot come up. Nothing changes this until reset().
    void fail(const std::string& reason);

    /// Stops following, without a report, and goes back to `pending`. Does not
    /// wait for a membership read that is still in flight.
    void reset();

private:
    // Shared with the callbacks of the typed client, which can run after this
    // object is gone.
    struct Shared;

    static void run(std::shared_ptr<Shared> shared, RlnModule* rlnModule,
                    std::string registryId, std::string rlnIdentifier,
                    std::chrono::milliseconds retryInterval);
    void stop();

    const std::chrono::milliseconds m_retryInterval;
    std::shared_ptr<Shared> m_shared;
    std::thread m_thread;
};
