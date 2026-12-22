#include "rln_status.h"
#include "rln_module_api.h" // generated from metadata.json#dependencies

#include <algorithm>
#include <cstdio>
#include <nlohmann/json.hpp>

#include <liblogosdelivery_rln.h> // logosdelivery_rln_status_changed
#include <logos_async_result.h>   // logos::AsyncResult

using nlohmann::json;

namespace {

constexpr const char* kReady = "ready";
constexpr const char* kPending = "pending";
constexpr const char* kActionRequired = "action_required";
constexpr const char* kFailed = "failed";

// Below the retry interval, so that one lost reply costs one interval.
constexpr int kReadTimeoutMs = 25'000;

// Between the first read and the one that confirms it.
constexpr std::chrono::milliseconds kConfirmDelay{2'000};

std::string text(const json& object, const char* key)
{
    const auto it = object.find(key);
    return it != object.end() && it->is_string() ? it->get<std::string>() : std::string();
}

} // namespace

std::string RlnStatus::toJson() const
{
    json out{{"state", state}};
    if (!detail.empty()) {
        out["detail"] = detail;
    }
    return out.dump(-1, ' ', false, json::error_handler_t::replace);
}

std::optional<RlnStatus> rlnStatusFromMembership(const std::string& reply)
{
    const json membership = json::parse(reply, nullptr, /*allow_exceptions=*/false);
    if (!membership.is_object()) {
        return std::nullopt;
    }

    if (const auto error = membership.find("error"); error != membership.end()) {
        if (!error->is_object() || text(*error, "class") != "permanent") {
            return std::nullopt;
        }
        return RlnStatus{kActionRequired, text(*error, "message")};
    }

    const std::string state = text(membership, "state");
    if (state.empty()) {
        return std::nullopt;
    }
    if (state == "active" || state == "grace_period") {
        return RlnStatus{kReady, {}};
    }

    const auto provisioning = membership.find("provisioning");
    if (provisioning != membership.end() && provisioning->is_object()) {
        const std::string step = text(*provisioning, "step");
        const bool stuck = step == "awaiting_funding" || step == "refused";
        return RlnStatus{stuck ? kActionRequired : kPending, text(*provisioning, "detail")};
    }
    if (state == "pending" || state == "prepared") {
        return RlnStatus{kPending, "membership " + state};
    }

    const std::string reason = text(membership, "failed_reason");
    return RlnStatus{kActionRequired,
                     "membership " + state + (reason.empty() ? "" : ": " + reason)};
}

struct RlnStatusReporter::Shared {
    mutable std::mutex mutex;
    std::condition_variable changed;
    RlnStatus status{kPending, {}};
    bool stopped = false;
    bool stale = true; // the membership has to be read
    bool replied = false;
    std::optional<RlnStatus> reply;

    // Reports under the lock, so the library gets the statuses in order.
    void report(const RlnStatus& next)
    {
        std::lock_guard<std::mutex> lock(mutex);
        if (stopped || status == next) {
            return;
        }
        status = next;
        fprintf(stderr, "DeliveryModuleImpl: rln status %s%s%s\n", next.state.c_str(),
                next.detail.empty() ? "" : ": ", next.detail.c_str());
        (void)logosdelivery_rln_status_changed(next.toJson().c_str());
    }
};

RlnStatusReporter::RlnStatusReporter(std::chrono::milliseconds retryInterval)
    : m_retryInterval(retryInterval)
    , m_shared(std::make_shared<Shared>())
{
}

RlnStatusReporter::~RlnStatusReporter()
{
    stop();
}

RlnStatus RlnStatusReporter::current() const
{
    std::lock_guard<std::mutex> lock(m_shared->mutex);
    return m_shared->status;
}

void RlnStatusReporter::follow(RlnModule* rlnModule, std::string registryId,
                               std::string rlnIdentifier)
{
    if (m_thread.joinable()) {
        return;
    }
    m_thread = std::thread(run, m_shared, rlnModule, std::move(registryId),
                           std::move(rlnIdentifier), m_retryInterval);
}

void RlnStatusReporter::fail(const std::string& reason)
{
    m_shared->report({kFailed, reason});
}

void RlnStatusReporter::reset()
{
    stop();
    std::lock_guard<std::mutex> lock(m_shared->mutex);
    m_shared->status = {kPending, {}};
    m_shared->stopped = false;
    m_shared->stale = true;
    m_shared->replied = false;
    m_shared->reply.reset();
}

void RlnStatusReporter::stop()
{
    {
        std::lock_guard<std::mutex> lock(m_shared->mutex);
        m_shared->stopped = true;
    }
    m_shared->changed.notify_all();
    if (m_thread.joinable()) {
        m_thread.join();
    }
}

void RlnStatusReporter::run(std::shared_ptr<Shared> shared, RlnModule* rlnModule,
                            std::string registryId, std::string rlnIdentifier,
                            std::chrono::milliseconds retryInterval)
{
    const std::weak_ptr<Shared> weak = shared;
    auto subscription = rlnModule->onMembership_state_changed(
        [weak, registryId](const std::string& changedRegistryId, const std::string&,
                           const std::string&, const std::string&, const std::string&) {
            const auto self = weak.lock();
            if (!self || changedRegistryId != registryId) {
                return;
            }
            {
                std::lock_guard<std::mutex> lock(self->mutex);
                self->stale = true;
            }
            self->changed.notify_all();
        });

    bool confirmed = false;
    std::unique_lock<std::mutex> lock(shared->mutex);
    while (!shared->stopped) {
        shared->stale = false;
        shared->replied = false;
        lock.unlock();
        rlnModule->get_membership_stateAsyncResult(
            registryId, rlnIdentifier,
            [weak](logos::AsyncResult<std::string> result) {
                const auto self = weak.lock();
                if (!self) {
                    return;
                }
                {
                    std::lock_guard<std::mutex> lock(self->mutex);
                    self->reply = result.ok() ? rlnStatusFromMembership(result.value) : std::nullopt;
                    self->replied = true;
                }
                self->changed.notify_all();
            },
            kReadTimeoutMs);
        lock.lock();
        shared->changed.wait(lock, [&] { return shared->stopped || shared->replied; });
        if (shared->stopped) {
            break;
        }
        const std::optional<RlnStatus> next = shared->reply;
        const bool confirm = !confirmed && next && next->state == kActionRequired;
        confirmed = confirmed || next;
        lock.unlock();
        if (next && !confirm) {
            shared->report(*next);
        }
        lock.lock();

        const auto woken = [&] { return shared->stopped || shared->stale; };
        if (next && next->state == kReady) {
            shared->changed.wait(lock, woken);
        } else {
            shared->changed.wait_for(
                lock, confirm ? std::min(retryInterval, kConfirmDelay) : retryInterval, woken);
        }
    }
    lock.unlock();
    subscription.cancel();
}
