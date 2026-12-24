#pragma once
#include "workspace.h"
#include <condition_variable>
#include <filesystem>
#include <mutex>
#include <optional>
#include <thread>

namespace planb {
struct SessionResult {
    Request operation = Request::Refresh;
    std::vector<Transfer> rows;
    std::string error;
};
// One background client request at a time; the UI thread never waits for RPC.
class SessionAdapter {
public:
    SessionAdapter(std::filesystem::path bridge, std::filesystem::path directory,
                   std::chrono::milliseconds timeout=std::chrono::seconds(8));
    ~SessionAdapter();
    bool submit(Request, const std::string& argument);
    std::optional<SessionResult> take();
private:
    std::filesystem::path bridge_, directory_;
    std::mutex mutex_;
    std::condition_variable cv_;
    std::optional<std::pair<Request,std::string>> request_;
    std::optional<SessionResult> result_;
    bool stopping_=false, busy_=false;
    std::chrono::milliseconds timeout_;
    std::thread thread_;
    void work();
};
SessionResult decode_response(const std::string&, Request);
}
