// Stub of the codegen-generated rln_module client, for unit tests.
//
// The real header is emitted at build time by logos-cpp-generator from
// metadata.json#dependencies (the std/LIDL variant). The unit tests build the
// module sources without that codegen step, so this stand-in provides the
// subset of `RlnModule` that src/rln_bridge.cpp calls.
//
// The async twins answer SYNCHRONOUSLY, from the calling thread. The real
// client only does that for a refusal lp declined to send; a test wants it
// always, so an assertion can follow the call with no wait and no flake. What
// they answer is stubError(): a CallError, because a unit test has no host and
// every call would fail against one. Set it to drive the bridge's
// classification — an object_unavailable is a transport failure, an
// invalid_args is a provider refusal — and reset it between tests.
//
// Keep the signatures in sync with the generated header when bumping the
// rln_module flake input. Verify with, in logos-rln-modules:
//   nix build .#headers-lp   (logos-rln-module/, emits rln_module_api.h)

#pragma once
#ifndef __rln_module_api_stub__
#define __rln_module_api_stub__

#include <algorithm>
#include <functional>
#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <vector>

#include <logos_async_result.h>
#include <logos_call_error.h>
#include <logos_result.h>

namespace rln_module_stub {

// The error every stubbed call answers with. A unit test links no host, so the
// honest default is "the target is not there".
inline logos::CallError& stubError()
{
    static logos::CallError err =
        logos::callErrorObjectUnavailable("rln_module", "stub: no host");
    return err;
}

inline void resetStubError()
{
    stubError() =
        logos::callErrorObjectUnavailable("rln_module", "stub: no host");
}

// The membership state replies to give in order; the last one repeats. Empty:
// every read fails with stubError(), as the other calls do.
struct Membership {
    std::mutex mutex;
    std::vector<std::string> replies;
    int reads = 0;
    std::function<void(const std::string&, const std::string&, const std::string&,
                       const std::string&, const std::string&)> onChanged;
};

inline Membership& membership()
{
    static Membership m;
    return m;
}

inline void resetMembership(std::vector<std::string> replies = {})
{
    std::lock_guard<std::mutex> lock(membership().mutex);
    membership().replies = std::move(replies);
    membership().reads = 0;
    membership().onChanged = nullptr;
}

// What get_epoch_quota answers. Null: it fails with stubError().
inline nlohmann::json& epochQuota()
{
    static nlohmann::json quota;
    return quota;
}

// Stands in for logos::SubHandle.
struct SubHandle {
    void cancel()
    {
        std::lock_guard<std::mutex> lock(membership().mutex);
        membership().onChanged = nullptr;
    }
};

} // namespace rln_module_stub

class RlnModule {
public:
    explicit RlnModule(const std::string&) {}

    StdLogosResult start(const std::string&, logos::CallError* err = nullptr,
                         int /*timeout_ms*/ = 0)
    {
        if (err) { *err = rln_module_stub::stubError(); }
        return {};
    }
    StdLogosResult stop(logos::CallError* err = nullptr, int /*timeout_ms*/ = 0)
    {
        if (err) { *err = rln_module_stub::stubError(); }
        return {};
    }

    void get_membership_stateAsyncResult(
        const std::string&, const std::string&,
        std::function<void(logos::AsyncResult<std::string>)> callback,
        int /*timeout_ms*/ = 0)
    {
        auto& m = rln_module_stub::membership();
        std::string reply;
        {
            std::lock_guard<std::mutex> lock(m.mutex);
            const std::size_t read = static_cast<std::size_t>(m.reads++);
            if (!m.replies.empty()) {
                reply = m.replies[std::min(read, m.replies.size() - 1)];
            }
        }
        if (reply.empty()) {
            answer(std::move(callback), std::string());
            return;
        }
        logos::AsyncResult<std::string> res;
        res.value = std::move(reply);
        callback(res);
    }

    rln_module_stub::SubHandle onMembership_state_changed(
        std::function<void(const std::string&, const std::string&, const std::string&,
                           const std::string&, const std::string&)> callback)
    {
        std::lock_guard<std::mutex> lock(rln_module_stub::membership().mutex);
        rln_module_stub::membership().onChanged = std::move(callback);
        return {};
    }

    void get_registry_parametersAsyncResult(
        const std::string&, const std::string&,
        std::function<void(logos::AsyncResult<StdLogosResult>)> callback,
        int /*timeout_ms*/ = 0)
    {
        answer(std::move(callback), StdLogosResult{});
    }

    void get_epoch_quotaAsyncResult(
        const std::string&, const std::string&, const std::string&,
        std::function<void(logos::AsyncResult<StdLogosResult>)> callback,
        int /*timeout_ms*/ = 0)
    {
        if (!rln_module_stub::epochQuota().is_null()) {
            logos::AsyncResult<StdLogosResult> res;
            res.value = {true, rln_module_stub::epochQuota()};
            callback(res);
            return;
        }
        answer(std::move(callback), StdLogosResult{});
    }

    void generate_proofAsyncResult(
        const std::string&, const std::string&, const std::string&, const std::string&,
        std::function<void(logos::AsyncResult<StdLogosResult>)> callback,
        int /*timeout_ms*/ = 0)
    {
        answer(std::move(callback), StdLogosResult{});
    }

    void validate_proofAsyncResult(
        const std::string&, const std::string&, const std::string&, const std::string&,
        const std::string&,
        std::function<void(logos::AsyncResult<StdLogosResult>)> callback,
        int /*timeout_ms*/ = 0)
    {
        answer(std::move(callback), StdLogosResult{});
    }

private:
    // Mirrors the generated body: the value is whatever the decode yields on a
    // failed call, and the error is what the caller branches on.
    template <typename T>
    static void answer(std::function<void(logos::AsyncResult<T>)> callback, T value)
    {
        if (!callback) { return; }
        logos::AsyncResult<T> res;
        res.value = std::move(value);
        res.error = rln_module_stub::stubError();
        callback(res);
    }
};

#endif /* __rln_module_api_stub__ */
