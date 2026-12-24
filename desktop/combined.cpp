#include "config.h"
#include "combined.h"
#include "workspace.h"

#include <SDL3/SDL.h>
#include <imgui.h>
#include <imgui_impl_sdl3.h>
#include <imgui_impl_sdlrenderer3.h>

#include "control.h"
#include "core/download.h"
#include "core/download_list.h"
#include "core/manager.h"
#include "globals.h"
#include "rpc/parse_commands.h"

#include <torrent/object_stream.h>
#include <torrent/system/scheduler.h>
#include <torrent/system/thread.h>
#include <torrent/utils/string_manip.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <iostream>
#include <optional>
#include <stdexcept>

#include "embedded_font.h"

namespace {
using namespace std::chrono_literals;

void require_sdl(bool ok) {
    if (!ok)
        throw std::runtime_error(SDL_GetError());
}

class Window {
public:
    ~Window() {
        if (renderer_ready) ImGui_ImplSDLRenderer3_Shutdown();
        if (platform_ready) ImGui_ImplSDL3_Shutdown();
        if (ImGui::GetCurrentContext()) ImGui::DestroyContext();
        SDL_DestroyRenderer(renderer);
        SDL_DestroyWindow(window);
        SDL_Quit();
    }

    void open() {
        // The build links the X11 backend and software rasterizer statically.
        SDL_SetHint(SDL_HINT_VIDEO_DRIVER, "x11");
        require_sdl(SDL_Init(SDL_INIT_VIDEO));
        if (std::string_view(SDL_GetCurrentVideoDriver()) != "x11")
            throw std::runtime_error("rTorrent GUI requires an X11 or XWayland display");
        window = SDL_CreateWindow("rTorrent", 1024, 768, SDL_WINDOW_RESIZABLE);
        require_sdl(window != nullptr);
        require_sdl(SDL_SetWindowMinimumSize(window, 800, 600));
        renderer = SDL_CreateRenderer(window, "software");
        require_sdl(renderer != nullptr);

        IMGUI_CHECKVERSION();
        ImGui::CreateContext();
        auto& io = ImGui::GetIO();
        io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard;
        io.IniFilename = nullptr;
        ImFontConfig font;
        font.FontDataOwnedByAtlas = false;
        if (!io.Fonts->AddFontFromMemoryTTF(embedded_font, sizeof embedded_font, 16, &font))
            throw std::runtime_error("Cannot initialize the embedded Inter font");
        platform_ready = ImGui_ImplSDL3_InitForSDLRenderer(window, renderer);
        renderer_ready = ImGui_ImplSDLRenderer3_Init(renderer);
        if (!platform_ready || !renderer_ready)
            throw std::runtime_error("Cannot initialize the Dear ImGui renderer");
    }

    bool frame(planb::Workspace& workspace, planb::Layout& layout, const imkit::Theme& theme) {
        SDL_Event event;
        while (SDL_PollEvent(&event)) {
            ImGui_ImplSDL3_ProcessEvent(&event);
            if (event.type == SDL_EVENT_QUIT || event.type == SDL_EVENT_WINDOW_CLOSE_REQUESTED)
                return false;
        }
        ImGui_ImplSDLRenderer3_NewFrame();
        ImGui_ImplSDL3_NewFrame();
        ImGui::NewFrame();
        planb::draw_workspace(workspace, layout, theme);
        ImGui::Render();
        require_sdl(SDL_SetRenderDrawColor(renderer, 17, 20, 25, 255));
        require_sdl(SDL_RenderClear(renderer));
        ImGui_ImplSDLRenderer3_RenderDrawData(ImGui::GetDrawData(), renderer);
        require_sdl(SDL_RenderPresent(renderer));
        return true;
    }

private:
    SDL_Window* window = nullptr;
    SDL_Renderer* renderer = nullptr;
    bool platform_ready = false;
    bool renderer_ready = false;
};

core::DownloadList& transfers() {
    return *control->core()->download_list();
}

std::vector<planb::Transfer> snapshot() {
    std::vector<planb::Transfer> rows;
    rows.reserve(transfers().size());
    for (const auto& download : transfers()) {
        auto target = rpc::make_target(download);
        rows.push_back({
            rpc::call_command_string("d.hash", target),
            rpc::call_command_string("d.name", target),
            rpc::call_command_value("d.state", target) != 0,
            download->is_active(),
            rpc::call_command_value("d.complete", target) != 0,
            static_cast<std::uint64_t>(rpc::call_command_value("d.completed_bytes", target)),
            static_cast<std::uint64_t>(rpc::call_command_value("d.size_bytes", target)),
            download->message(),
        });
    }
    std::ranges::sort(rows, {}, &planb::Transfer::id);
    return rows;
}

std::string read_metainfo(const std::string& path) {
    constexpr std::size_t limit = 8 * 1024 * 1024;
    int fd = open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0)
        throw std::runtime_error("Cannot open the torrent file");
    struct Close {
        int fd;
        ~Close() { close(fd); }
    } file{fd};

    struct stat status {};
    if (fstat(fd, &status) != 0 || !S_ISREG(status.st_mode))
        throw std::runtime_error("Torrent metadata must be a regular file");
    std::array<char, 8192> buffer;
    std::string data;
    for (;;) {
        const auto count = read(fd, buffer.data(), buffer.size());
        if (count < 0 && errno == EINTR)
            continue;
        if (count < 0)
            throw std::runtime_error("Cannot read the torrent file");
        if (count == 0)
            return data;
        if (data.size() + count > limit)
            throw std::runtime_error("Torrent metadata exceeds 8 MiB");
        data.append(buffer.data(), count);
    }
}

std::string add_download(const std::string& path) {
    auto data = read_metainfo(path);
    torrent::Object metadata;
    const auto* end = data.data() + data.size();
    if (torrent::object_read_bencode_c(data.data(), end, &metadata) != end
        || !metadata.is_map() || !metadata.has_key("info"))
        throw std::runtime_error("Invalid torrent metadata");

    const auto identity = torrent::utils::transform_to_hex_str(torrent::object_sha1(&metadata.get_key("info")));
    if (transfers().find_hex(identity.c_str()) != transfers().end())
        throw std::runtime_error("Torrent is already in this session");

    // Pass the exact bytes that were parsed. The engine adds the transfer stopped.
    control->core()->try_create_download(data, core::Manager::create_raw_data, {});
    return identity;
}
} // namespace

void run_graphical_rtorrent() {
    Window window;
    window.open();
    planb::Workspace workspace;
    workspace.demonstration = false;
    workspace.session_label = "rTorrent session";
    planb::Layout layout;
    const auto theme = planb::make_theme();
    imkit::ApplyTheme(theme, 1.0f);
    workspace.command(planb::Request::Refresh);

    auto* thread = torrent::system::Thread::self();
    auto* scheduler = torrent::this_thread::scheduler();
    struct PendingAdd {
        std::string id;
        std::chrono::steady_clock::time_point deadline;
    };
    std::optional<PendingAdd> pending_add;
    torrent::system::SchedulerEntry tick;
    tick.slot() = [&] {
        if (control->is_shutdown_received())
            return;
        try {
            const auto now = std::chrono::steady_clock::now();
            if (pending_add) {
                if (transfers().find_hex(pending_add->id.c_str()) != transfers().end()) {
                    workspace.completed(planb::Request::Add, snapshot(), {}, now);
                    pending_add.reset();
                } else if (now >= pending_add->deadline) {
                    workspace.completed(planb::Request::Add, {}, "rTorrent did not accept the torrent", now);
                    pending_add.reset();
                }
            }
            if (workspace.refresh_due(now))
                workspace.command(planb::Request::Refresh);
            const auto request = workspace.request;
            if (request != planb::Request::None) {
                workspace.dispatched();
                try {
                    if (request == planb::Request::Add) {
                        pending_add = PendingAdd{add_download(workspace.argument), now + 2s};
                    } else {
                        if (request != planb::Request::Refresh) {
                            auto download = transfers().find_hex(workspace.argument.c_str());
                            if (download == transfers().end())
                                throw std::runtime_error("Torrent is no longer in this session");
                            rpc::call_command(request == planb::Request::Pause ? "d.stop" : "d.start",
                                              {}, rpc::make_target(*download));
                        }
                        workspace.completed(request, snapshot(), {}, now);
                    }
                } catch (const std::exception& error) {
                    workspace.completed(request, {}, error.what(), now);
                }
            }
            if (window.frame(workspace, layout, theme)) {
                scheduler->wait_for(&tick, 16ms);
                return;
            }
        } catch (const std::exception& error) {
            std::cerr << "rTorrent GUI: " << error.what() << '\n';
        }
        control->receive_normal_shutdown();
    };
    scheduler->wait_for(&tick, 0us);
    thread->event_loop();
    scheduler->erase(&tick);
}
