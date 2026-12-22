// Shared test-observable state for the mocked liblogosdelivery RLN surface.
// Lets tests fire the callbacks the module registered (simulating the library
// requesting an RLN op) and inspect what rlnRespond forwarded.
#pragma once

#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

#include <liblogosdelivery_rln.h>

namespace delivery_test_rln {

// Last struct installed via logosdelivery_rln_set_plugin. All slots are
// nullptr after a NULL (clear) install.
extern LogosDeliveryRlnPlugin g_callbacks;
extern void* g_userData;
extern bool g_callbacksSet;    // true once set_plugin was called at least once
extern int g_setCallbacksCalls;

// Last logosdelivery_rln_response arguments.
extern uint64_t g_lastResponseReqId;
extern std::string g_lastResponseJson;
extern bool g_responseFired;

// Config JSON the module handed to logosdelivery_create_node.
extern std::string g_lastCreateConfigJson;

// When non-empty, logosdelivery_ctx_start_node dispatches but its reply is a
// failure carrying this reason, as a start that failed inside the node.
extern std::string g_startNodeReplyError;

// Every logosdelivery_rln_status_changed argument, in order. A reporter calls it
// from a thread of its own.
extern std::vector<std::string> g_reportedStatuses;
extern std::mutex g_reportedStatusesMutex;

inline std::vector<std::string> reportedStatuses() {
    std::lock_guard<std::mutex> lock(g_reportedStatusesMutex);
    return g_reportedStatuses;
}

extern LogosDeliveryMixRlnCallFn g_mixCallback;
extern bool g_mixCallbackSetBeforeRuntime;
extern bool g_nimRuntimeInitialized;
extern int g_mixSetCallbackCalls;
extern const void* g_createdCtxHandle;
extern const void* g_lastMixCtxHandle;

inline void resetRlnMockState() {
    g_callbacks = LogosDeliveryRlnPlugin{};
    g_userData = nullptr;
    g_callbacksSet = false;
    g_setCallbacksCalls = 0;
    g_lastResponseReqId = 0;
    g_lastResponseJson.clear();
    g_responseFired = false;
    g_lastCreateConfigJson.clear();
    g_startNodeReplyError.clear();
    {
        std::lock_guard<std::mutex> lock(g_reportedStatusesMutex);
        g_reportedStatuses.clear();
    }
    g_mixCallback = nullptr;
    g_mixCallbackSetBeforeRuntime = false;
    g_nimRuntimeInitialized = false;
    g_mixSetCallbackCalls = 0;
    g_createdCtxHandle = nullptr;
    g_lastMixCtxHandle = nullptr;
}

} // namespace delivery_test_rln
