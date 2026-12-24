#pragma once
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>
#include <chrono>
#include <imkit/theme.h>
#include "clay.h"

namespace planb {
// Matches the shared session snapshot. The desktop never owns the engine.
struct Transfer {
    std::string id, name;
    bool started = false, active = false, complete = false;
    std::uint64_t completed_bytes = 0, size_bytes = 0;
    std::string message;
};
enum class View { All, Name, Started, Stopped, Complete, Incomplete };
enum class Focus { Transfers, Details };
enum class Request { None, Refresh, Add, Pause, Resume };
struct Rect { float x=0, y=0, width=0, height=0; };
struct Workspace {
    std::vector<Transfer> rows;
    std::string selected_id;
    View view = View::All;
    Focus focus = Focus::Transfers;
    int detail_tab = 0;
    bool detail_tab_request = false;
    bool focus_request = true, scroll_selection = true;
    bool demonstration = true;
    bool busy=false, polling=false, connected=false, dialog_open=false, dialog_focus=true;
    Request request=Request::None;
    std::string argument, error, connection_error, dialog_error;
    std::chrono::steady_clock::time_point next_refresh{};
    char torrent_path[4096]{};
    std::string session_label = "Demonstration workspace";
    std::vector<std::size_t> visible() const;
    void replace(std::vector<Transfer> snapshots);
    void select_view(View next);
    void move(int delta);
    const Transfer* selected() const;
    void reconcile();
    void command(Request, std::string value={});
    void dispatched();
    void completed(Request, std::vector<Transfer>, std::string failure,
                   std::chrono::steady_clock::time_point now);
    bool refresh_due(std::chrono::steady_clock::time_point now) const;
    void open_add();
    const std::string& message() const;
};
struct Layout {
    Clay_Context* context = nullptr;
    std::vector<char> memory;
    Rect list, details, status;
    Rect detail_tabs[2];
    Rect add_button,pause_button,resume_button,path_input,dialog_add,dialog_cancel;
    Rect first_row;
    bool stacked = true;
    unsigned errors = 0;
    float list_scroll_y = 0;
    std::size_t submitted_rows = 0;
    float row_height = 0;
    Layout();
    Layout(const Layout&) = delete;
    Layout& operator=(const Layout&) = delete;
};
imkit::Theme make_theme();
void draw_workspace(Workspace&, Layout&, const imkit::Theme&);
std::vector<Transfer> demonstration();
std::string bytes(std::uint64_t);
// Single-line display only; original metadata stays unchanged for details/tooltip.
std::string fit_transfer_name(std::string_view, float available_width);
}
