#include "workspace.h"
#include <imkit/widgets.h>
#include <imkit/components.h>
#include <imkit/patterns.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <numeric>

namespace planb {
namespace {
constexpr std::array<const char*, 6> views = {"All", "Name", "Started", "Stopped", "Complete", "Incomplete"};
const ImVec4 ink{0.12f,0.19f,0.27f,1}, muted{0.30f,0.37f,0.44f,1};
const ImVec4 accent{0.12f,0.34f,0.65f,1}, green{0.08f,0.40f,0.30f,1};
const char* state(const Transfer& row) {
    if (!row.message.empty()) return "Attention";
    if (!row.started) return "Stopped";
    if (row.complete) return "Seeding";
    return row.active ? "Downloading" : "Starting";
}
float fraction(const Transfer& row) {
    return row.size_bytes ? std::clamp(double(row.completed_bytes)/row.size_bytes,0.0,1.0) : 0;
}
void label(const char* text) { ImGui::TextColored(muted,"%s",text); }
Rect box(Clay_ElementId id) {
    auto b = Clay_GetElementData(id).boundingBox;
    return {b.x,b.y,b.width,b.height};
}
void heading(const char* title, bool focused) {
    ImGui::TextColored(ink,"%s",title);
    if (focused) {
        ImGui::SameLine();
        ImGui::TextColored(accent,"[Keyboard focus]");
    }
    ImGui::Separator();
}
void shortcuts(Workspace& w) {
    auto& io=ImGui::GetIO();
    if(io.WantTextInput || ImGui::IsPopupOpen("",ImGuiPopupFlags_AnyPopupId)) return;
    if(io.KeyCtrl&&ImGui::IsKeyPressed(ImGuiKey_O)&&!w.busy){w.open_add();return;}
    if(ImGui::IsKeyPressed(ImGuiKey_F5))w.command(Request::Refresh);
    if(ImGui::IsKeyPressed(ImGuiKey_P)&&!io.KeyCtrl&&w.selected())w.command(Request::Pause,w.selected_id);
    if(ImGui::IsKeyPressed(ImGuiKey_R)&&!io.KeyCtrl&&w.selected())w.command(Request::Resume,w.selected_id);
    constexpr ImGuiKey digits[]={ImGuiKey_1,ImGuiKey_2,ImGuiKey_3,ImGuiKey_4,ImGuiKey_5,ImGuiKey_6};
    for(int i=0;i<6;++i) if(ImGui::IsKeyPressed(digits[i])) w.select_view(static_cast<View>(i));
    if(ImGui::IsKeyPressed(ImGuiKey_RightArrow) && w.selected()) {
        if(w.focus==Focus::Details) {w.detail_tab=1;w.detail_tab_request=true;}
        w.focus=Focus::Details; w.focus_request=true;
    }
    if(ImGui::IsKeyPressed(ImGuiKey_LeftArrow) && w.focus==Focus::Details) {
        w.detail_tab=0;w.detail_tab_request=true;w.focus_request=true;
    }
    if(ImGui::IsKeyPressed(ImGuiKey_Escape)) {
        w.focus=Focus::Transfers; w.focus_request=true;
    }
    if(w.focus==Focus::Transfers) {
        if(ImGui::IsKeyPressed(ImGuiKey_J) || (io.KeyCtrl&&ImGui::IsKeyPressed(ImGuiKey_N))) w.move(1);
        if(ImGui::IsKeyPressed(ImGuiKey_K) || (io.KeyCtrl&&ImGui::IsKeyPressed(ImGuiKey_P))) w.move(-1);
        if(ImGui::IsKeyPressed(ImGuiKey_DownArrow)) w.move(1);
        if(ImGui::IsKeyPressed(ImGuiKey_UpArrow)) w.move(-1);
        if(ImGui::IsKeyPressed(ImGuiKey_PageDown)) w.move(8);
        if(ImGui::IsKeyPressed(ImGuiKey_PageUp)) w.move(-8);
        if(ImGui::IsKeyPressed(ImGuiKey_Home)) w.move(-1000000);
        if(ImGui::IsKeyPressed(ImGuiKey_End)) w.move(1000000);
    }
}
void draw_list(Workspace& w, Layout& layout, const imkit::Theme& theme) {
    layout.submitted_rows=0;
    heading("Transfers",w.focus==Focus::Transfers);
    auto visible=w.visible();
    if(visible.empty()) {
        ImGui::Spacing(); ImGui::TextUnformatted(w.rows.empty()?"Your workspace is clear.":"No transfers in this view.");
        ImGui::TextWrapped(w.rows.empty()?"Transfers added to the shared session will appear here. Select a row to inspect its progress and identity.":"Choose All to see the rest of your session.");
        if(!w.rows.empty() && imkit::Button("Show all transfers")) w.select_view(View::All);
        return;
    }
    const float em=ImGui::GetFontSize();
    layout.row_height=em*2.15f;
    const bool roomy=ImGui::GetContentRegionAvail().x>55*em;
    const int columns=roomy?5:3;
    if(ImGui::BeginTable("transfer-table",columns,ImGuiTableFlags_RowBg|ImGuiTableFlags_BordersInnerH|ImGuiTableFlags_ScrollY|ImGuiTableFlags_Resizable|ImGuiTableFlags_SizingStretchProp,ImGui::GetContentRegionAvail())) {
        ImGui::TableSetupColumn("Name",ImGuiTableColumnFlags_WidthStretch,3.8f);
        ImGui::TableSetupColumn("State",ImGuiTableColumnFlags_WidthFixed,8.0f*em);
        ImGui::TableSetupColumn("Progress",ImGuiTableColumnFlags_WidthFixed,8.0f*em);
        if(roomy) {
            ImGui::TableSetupColumn("Completed",ImGuiTableColumnFlags_WidthFixed,7*em);
            ImGui::TableSetupColumn("Size",ImGuiTableColumnFlags_WidthFixed,7*em);
        }
        ImGui::TableSetupScrollFreeze(0,1); ImGui::TableHeadersRow();
        // Uniform single-line rows: keep clipping independent of first-row focus.
        ImGuiListClipper clip; clip.Begin(static_cast<int>(visible.size()),layout.row_height);
        // Include the selected row when keyboard navigation scrolls it into view.
        if(w.scroll_selection) for(int i=0;i<static_cast<int>(visible.size());++i)
            if(w.rows[visible[i]].id==w.selected_id) clip.IncludeItemByIndex(i);
        while(clip.Step()) for(int i=clip.DisplayStart;i<clip.DisplayEnd;++i) {
            ++layout.submitted_rows;
            const auto& row=w.rows[visible[i]];
            bool selected=row.id==w.selected_id;
            ImGui::PushID(row.id.c_str());
            ImGui::TableNextRow(0,em*2.15f);
            ImGui::TableSetColumnIndex(0);
            if(selected&&w.focus_request&&w.focus==Focus::Transfers) {
                ImGui::SetKeyboardFocusHere(); w.focus_request=false;
            }
            const auto text_origin=ImGui::GetCursorScreenPos();
            const float inset=ImGui::GetStyle().CellPadding.x;
            const float text_width=std::max(0.0f,ImGui::GetContentRegionAvail().x-2*inset);
            const auto display=fit_transfer_name(row.name,text_width);
            // Metadata never participates in label hashing or the ## label syntax.
            if(imkit::Selectable("##transfer",selected,ImGuiSelectableFlags_SpanAllColumns,ImVec2(0,em*1.6f))) {
                w.selected_id=row.id; w.focus=Focus::Transfers;
            }
            if(i==0){auto lo=ImGui::GetItemRectMin(),hi=ImGui::GetItemRectMax();layout.first_row={lo.x,lo.y,hi.x-lo.x,hi.y-lo.y};}
            auto* draw=ImGui::GetWindowDrawList();
            const auto clip_min=draw->GetClipRectMin(),clip_max=draw->GetClipRectMax();
            draw->PushClipRect({text_origin.x+inset,clip_min.y},{text_origin.x+inset+text_width,clip_max.y},true);
            draw->AddText({text_origin.x+inset,text_origin.y+em*.3f},ImGui::GetColorU32(ImGuiCol_Text),display.data(),display.data()+display.size());
            draw->PopClipRect();
            if(ImGui::IsItemHovered()) {
                ImGui::BeginTooltip();ImGui::PushTextWrapPos(32*em);
                ImGui::TextUnformatted(row.name.data(),row.name.data()+row.name.size());
                ImGui::TextUnformatted(row.id.c_str());ImGui::PopTextWrapPos();ImGui::EndTooltip();
            }
            if(selected&&w.scroll_selection) {
                if(ImGui::GetItemRectMin().y<clip_min.y) ImGui::SetScrollHereY(0);
                else if(ImGui::GetItemRectMax().y>clip_max.y) ImGui::SetScrollHereY(1);
                w.scroll_selection=false;
            }
            ImGui::TableSetColumnIndex(1);
            ImGui::TextColored(!row.message.empty()?ImVec4(0.65f,0.23f,0.10f,1):(row.complete?green:ink),"%s",state(row));
            ImGui::TableSetColumnIndex(2);
            char progress[20]; std::snprintf(progress,sizeof progress,"%.1f%%",fraction(row)*100);
            ImGui::PushStyleColor(ImGuiCol_PlotHistogram,row.complete?green:accent);
            imkit::ProgressTrackView track;track.fraction=fraction(row);track.valueText=progress;
            imkit::ProgressTrack("progress",track,{&theme});
            ImGui::PopStyleColor();
            if(roomy) {
                ImGui::TableSetColumnIndex(3); ImGui::TextUnformatted(bytes(row.completed_bytes).c_str());
                ImGui::TableSetColumnIndex(4); ImGui::TextUnformatted(bytes(row.size_bytes).c_str());
            }
            ImGui::PopID();
        }
        layout.list_scroll_y=ImGui::GetScrollY();
        ImGui::EndTable();
    }
}
void draw_details(Workspace& w, Layout& layout, const imkit::Theme& theme) {
    heading("Transfer details",w.focus==Focus::Details);
    const auto* row=w.selected();
    if(!row) {ImGui::TextWrapped("Select a transfer to see its details. Use Up / Down to browse, then Right to focus this pane.");return;}
    if(ImGui::BeginTabBar("detail-tabs")) {
        const char* tabs[]={"Overview","Identity"};
        const int requested=w.detail_tab_request?w.detail_tab:-1;
        const int focus_tab=w.detail_tab;
        for(int i=0;i<2;++i) {
            if(w.focus_request&&w.focus==Focus::Details&&focus_tab==i) { ImGui::SetKeyboardFocusHere(); w.focus_request=false; }
            const bool active=imkit::BeginTabItem(tabs[i],nullptr,requested==i?ImGuiTabItemFlags_SetSelected:0);
            const auto lo=ImGui::GetItemRectMin(),hi=ImGui::GetItemRectMax();
            layout.detail_tabs[i]={lo.x,lo.y,hi.x-lo.x,hi.y-lo.y};
            if(active) {
                w.detail_tab=i;
                if(i==0) {
                    ImGui::Spacing();
                    ImGui::TextWrapped("%s",row->name.c_str()); ImGui::Spacing();
                    imkit::StatusBadge(state(*row),!row->message.empty()?imkit::StatusKind::Warning:(row->complete?imkit::StatusKind::Success:imkit::StatusKind::Neutral),imkit::ComponentOptions{.theme=&theme});
                    ImGui::Spacing();
                    char progress[60]; std::snprintf(progress,sizeof progress,"%.1f%% complete",fraction(*row)*100);
                    imkit::ProgressTrackView track;track.fraction=fraction(*row);track.valueText=progress;
                    imkit::ProgressTrack("detail-progress",track,{&theme});
                    ImGui::TextWrapped("%s of %s",bytes(row->completed_bytes).c_str(),bytes(row->size_bytes).c_str());
                    if(!row->message.empty()) {
                        ImGui::Spacing(); label("Session message");
                        ImGui::TextWrapped("%s",row->message.c_str());
                    }
                } else {
                    ImGui::Spacing(); label("Stable info hash (v1)");
                    // Copyable full ID, using native text input with no mutation.
                    char id[128]; std::snprintf(id,sizeof id,"%s",row->id.c_str());
                    ImGui::SetNextItemWidth(-1); imkit::InputText("##info-hash",id,sizeof id,ImGuiInputTextFlags_ReadOnly);
                    ImGui::Spacing(); ImGui::TextWrapped("Selection follows this ID when the list is sorted or refreshed.");
                    ImGui::TextWrapped("Started: %s    Active: %s",row->started?"yes":"no",row->active?"yes":"no");
                }
                ImGui::EndTabItem();
            }
        }
        w.detail_tab_request=false;
        ImGui::EndTabBar();
    }
}
}
std::vector<std::size_t> Workspace::visible() const {
    std::vector<std::size_t> result;
    for(std::size_t i=0;i<rows.size();++i) {
        const auto& r=rows[i];
        if(view==View::Started&&!r.started) continue;
        if(view==View::Stopped&&r.started) continue;
        if(view==View::Complete&&!r.complete) continue;
        if(view==View::Incomplete&&r.complete) continue;
        result.push_back(i);
    }
    std::stable_sort(result.begin(),result.end(),[&](auto a,auto b){
        if(view==View::Name && rows[a].name!=rows[b].name) return rows[a].name<rows[b].name;
        return rows[a].id<rows[b].id;
    });
    return result;
}
void Workspace::reconcile() {
    const auto indexes=visible();
    if(std::none_of(indexes.begin(),indexes.end(),[&](auto i){return rows[i].id==selected_id;}))
        selected_id=indexes.empty()?"":rows[indexes.front()].id;
}
void Workspace::replace(std::vector<Transfer> snapshots) {rows=std::move(snapshots);reconcile();}
void Workspace::command(Request operation,std::string value){
    if(operation==Request::None||busy||(operation==Request::Refresh&&polling))return;
    // A user action supersedes a not-yet-dispatched poll, or queues behind an
    // active poll. Capture the ID now; selection may move before dispatch.
    if(request!=Request::None&&request!=Request::Refresh)return;
    request=operation;argument=std::move(value);
    if(operation!=Request::Refresh){busy=true;if(operation==Request::Add)dialog_error.clear();else error.clear();}
}
void Workspace::dispatched(){polling=request==Request::Refresh;request=Request::None;}
bool Workspace::refresh_due(std::chrono::steady_clock::time_point now) const {
    return !dialog_open&&!busy&&!polling&&request==Request::None&&now>=next_refresh;
}
void Workspace::completed(Request operation,std::vector<Transfer> snapshots,std::string failure,std::chrono::steady_clock::time_point now){
    next_refresh=now+std::chrono::seconds(1);
    if(operation==Request::Refresh){polling=false;connection_error=failure;connected=connection_error.empty();}
    else {
        busy=false;
        if(operation==Request::Add)dialog_error=failure;else error=failure;
    }
    if(failure.empty()){
        connected=true;connection_error.clear();replace(std::move(snapshots));
        if(operation==Request::Add){dialog_open=false;torrent_path[0]=0;focus=Focus::Transfers;focus_request=true;}
    }
}
void Workspace::open_add(){dialog_open=true;dialog_focus=true;dialog_error.clear();}
const std::string& Workspace::message() const{return dialog_open?dialog_error:!error.empty()?error:connection_error;}
void Workspace::select_view(View next) {view=next;reconcile();focus=Focus::Transfers;focus_request=scroll_selection=true;}
void Workspace::move(int delta) {
    auto indexes=visible(); if(indexes.empty()) return;
    auto it=std::find_if(indexes.begin(),indexes.end(),[&](auto i){return rows[i].id==selected_id;});
    const auto pos=it==indexes.end()?0:it-indexes.begin();
    auto next=std::clamp<std::ptrdiff_t>(pos+delta,0,indexes.size()-1);
    selected_id=rows[indexes[next]].id;focus_request=scroll_selection=true;
}
const Transfer* Workspace::selected() const {
    auto it=std::find_if(rows.begin(),rows.end(),[&](const auto& r){return r.id==selected_id;});
    return it==rows.end()?nullptr:&*it;
}
Layout::Layout() {
    memory.resize(Clay_MinMemorySize());
    context=Clay_Initialize(Clay_CreateArenaWithCapacityAndMemory(memory.size(),memory.data()),{1024,768},
        {.errorHandlerFunction=[](Clay_ErrorData e){if(e.userData) ++*static_cast<unsigned*>(e.userData);},.userData=&errors});
}
imkit::Theme make_theme() {
    auto theme=imkit::MakeTheme(imkit::ThemePreset::PrecisionLight);
    imkit::SetDensity(theme,imkit::Density::Compact);
    imkit::SetAccent(theme,accent);
    theme.motion.enabled=false;
    return theme;
}
std::string bytes(std::uint64_t value) {
    char out[48];
    const char* units[]={"B","KiB","MiB","GiB","TiB"};
    double n=value;int i=0;while(n>=1024&&i<4){n/=1024;++i;}
    std::snprintf(out,sizeof out,i?"%.1f %s":"%.0f %s",n,units[i]);return out;
}
std::string fit_transfer_name(std::string_view name, float width) {
    std::string line;
    for(unsigned char c:name) {
        if(c=='\n') line+="\\n";
        else if(c=='\r') line+="\\r";
        else if(c=='\t') line+="\\t";
        else if(c<32||c==127) line+='?';
        else line+=static_cast<char>(c);
    }
    if(ImGui::CalcTextSize(line.data(),line.data()+line.size(),false).x<=width) return line;
    const float ellipsis=ImGui::CalcTextSize("...").x;
    if(width<ellipsis) return {};
    const char* remaining=line.data();
    ImGui::GetFont()->CalcTextSizeA(ImGui::GetFontSize(),width-ellipsis,0,line.data(),line.data()+line.size(),&remaining);
    return std::string(line.data(),static_cast<std::size_t>(remaining-line.data()))+"...";
}
void draw_workspace(Workspace& w, Layout& layout, const imkit::Theme& theme) {
    ImGui::SetNextWindowPos({0,0}); ImGui::SetNextWindowSize(ImGui::GetIO().DisplaySize);
    const auto flags=ImGuiWindowFlags_NoDecoration|ImGuiWindowFlags_NoMove|ImGuiWindowFlags_NoSavedSettings;
    ImGui::Begin("planb-workspace",nullptr,flags);
    shortcuts(w);
    const float em=ImGui::GetFontSize();
    ImGui::TextColored(ink,"planb-torrent");ImGui::SameLine();
    label(w.session_label.c_str());
    ImGui::Spacing();
    // View picker remains one compact native control even at 150% and minimum width.
    label("View");ImGui::SameLine();ImGui::SetNextItemWidth(11*em);
    int view=static_cast<int>(w.view);
    if(imkit::Combo("##view",&view,views.data(),views.size())) w.select_view(static_cast<View>(view));
    ImGui::SameLine();ImGui::TextColored(muted,"%zu shown / %zu total",w.visible().size(),w.rows.size());
    ImGui::SameLine();
    if(imkit::Button("Keyboard help")) ImGui::OpenPopup("Shortcuts");
    if(ImGui::BeginPopup("Shortcuts")) {
        ImGui::TextUnformatted("Ctrl-O: add local torrent   P: pause   R: resume\nF5: refresh   1-6: views\nUp / Down or j / k: select transfer\nCtrl-P / Ctrl-N: select transfer\nPage Up / Down, Home / End: jump\nRight from list: details\nLeft / Right in details: Overview / Identity\nEsc: transfers   Tab / Shift-Tab: control focus");
        ImGui::EndPopup();
    }
    auto target=[] {auto lo=ImGui::GetItemRectMin(),hi=ImGui::GetItemRectMax();return Rect{lo.x,lo.y,hi.x-lo.x,hi.y-lo.y};};
    ImGui::BeginDisabled(w.busy);
    if(imkit::Button("Add torrent"))w.open_add();
    layout.add_button=target();ImGui::SameLine();
    ImGui::BeginDisabled(!w.selected());
    if(imkit::Button("Pause"))w.command(Request::Pause,w.selected_id);
    layout.pause_button=target();ImGui::SameLine();
    if(imkit::Button("Resume"))w.command(Request::Resume,w.selected_id);
    layout.resume_button=target();ImGui::EndDisabled();ImGui::SameLine();
    if(imkit::Button("Refresh"))w.command(Request::Refresh);
    ImGui::EndDisabled();
    if(w.busy){ImGui::SameLine();label("Waiting for shared session...");}
    else if(w.polling){ImGui::SameLine();label("Refreshing...");}
    auto message_box=[&](const char* id,const std::string& message,float lines){
        // Full diagnostics remain scrollable without displacing action controls
        // or the workspace, even for an unbroken path near the input limit.
        const float height=std::min(lines*em,ImGui::GetIO().DisplaySize.y*.16f);
        ImGui::BeginChild(id,{0,height},ImGuiChildFlags_Borders);
        ImGui::TextWrapped("%s",message.c_str());
        ImGui::EndChild();
    };
    if(!w.dialog_open&&!w.message().empty()) {
        ImGui::PushStyleColor(ImGuiCol_Text,ImVec4(.65f,.23f,.10f,1));
        message_box("session-error",w.message(),3);ImGui::PopStyleColor();
        if(imkit::Button("Dismiss message")){if(!w.error.empty())w.error.clear();else w.connection_error.clear();}
    }
    if(w.dialog_open&&!ImGui::IsPopupOpen("Add local torrent"))ImGui::OpenPopup("Add local torrent");
    ImGui::SetNextWindowSize({std::min(48*em,ImGui::GetIO().DisplaySize.x-4*em),0});
    ImGui::SetNextWindowSizeConstraints({0,0},{ImGui::GetIO().DisplaySize.x-2*em,ImGui::GetIO().DisplaySize.y-4*em});
    if(ImGui::BeginPopupModal("Add local torrent",nullptr,ImGuiWindowFlags_AlwaysAutoResize)) {
        if(!w.dialog_open){ImGui::CloseCurrentPopup();}
        else {
            ImGui::TextWrapped("Choose a local .torrent file. It will be added stopped to the shared session.");
            ImGui::BeginDisabled(w.busy);
            if(w.dialog_focus){ImGui::SetKeyboardFocusHere();w.dialog_focus=false;}
            ImGui::SetNextItemWidth(-1);imkit::InputText("##torrent-path",w.torrent_path,sizeof w.torrent_path);
            layout.path_input=target();
            ImGui::BeginDisabled(w.torrent_path[0]==0);
            if(imkit::Button("Add stopped"))w.command(Request::Add,w.torrent_path);
            layout.dialog_add=target();ImGui::EndDisabled();ImGui::SameLine();
            if(imkit::Button("Cancel")||(!w.busy&&ImGui::IsKeyPressed(ImGuiKey_Escape))){w.dialog_open=false;w.focus=Focus::Transfers;w.focus_request=true;ImGui::CloseCurrentPopup();}
            layout.dialog_cancel=target();ImGui::EndDisabled();
            if(w.busy)ImGui::TextWrapped("Waiting for the shared session acknowledgement...");
            if(!w.dialog_error.empty())message_box("import-error",w.dialog_error,5);
        }
        ImGui::EndPopup();
    }
    ImGui::Separator();
    const auto origin=ImGui::GetCursorScreenPos();
    const auto area=ImGui::GetContentRegionAvail();
    layout.stacked=area.x<75*em;
    auto* previous=Clay_GetCurrentContext();Clay_SetCurrentContext(layout.context);
    Clay_SetLayoutDimensions({area.x,area.y});Clay_BeginLayout();
    const auto grow=CLAY_SIZING_GROW(0);
    const auto gap=static_cast<uint16_t>(std::round(em*.5f));
    CLAY(CLAY_ID("workspace"),{.layout={.sizing={grow,grow},.childGap=gap,.layoutDirection=CLAY_TOP_TO_BOTTOM}}) {
        CLAY(CLAY_ID("body"),{.layout={.sizing={grow,grow},.childGap=gap,.layoutDirection=layout.stacked?CLAY_TOP_TO_BOTTOM:CLAY_LEFT_TO_RIGHT}}) {
            CLAY(CLAY_ID("list"),{.layout={.sizing={grow,grow}}}) {}
            CLAY(CLAY_ID("details"),{.layout={.sizing={layout.stacked?grow:CLAY_SIZING_FIXED(23*em),layout.stacked?CLAY_SIZING_FIXED(std::min(area.y*.44f,17*em)):grow}}}) {}
        }
        CLAY(CLAY_ID("status"),{.layout={.sizing={grow,CLAY_SIZING_FIXED(em*2.7f)}}}) {}
    }
    (void)Clay_EndLayout(ImGui::GetIO().DeltaTime);
    layout.list=box(CLAY_ID("list"));layout.details=box(CLAY_ID("details"));layout.status=box(CLAY_ID("status"));
    Clay_SetCurrentContext(previous);
    auto pane=[&](const char* id,Rect rect,bool focused,auto draw) {
        if(rect.width<4||rect.height<4)return;
        ImGui::SetCursorScreenPos({origin.x+rect.x,origin.y+rect.y});
        ImGui::PushStyleColor(ImGuiCol_Border,focused?accent:ImVec4(.72f,.77f,.82f,1));
        ImGui::PushStyleVar(ImGuiStyleVar_ChildBorderSize,focused?2.0f:1.0f);
        if(ImGui::BeginChild(id,{rect.width,rect.height},ImGuiChildFlags_Borders)) {
            if(ImGui::IsWindowHovered(ImGuiHoveredFlags_ChildWindows)&&ImGui::IsMouseClicked(0))
                w.focus=std::string(id)=="details"?Focus::Details:Focus::Transfers;
            draw();
        }
        ImGui::EndChild();ImGui::PopStyleVar();ImGui::PopStyleColor();
    };
    pane("transfers",layout.list,w.focus==Focus::Transfers,[&]{draw_list(w,layout,theme);});
    pane("details",layout.details,w.focus==Focus::Details,[&]{draw_details(w,layout,theme);});
    ImGui::SetCursorScreenPos({origin.x+layout.status.x,origin.y+layout.status.y});
    ImGui::BeginChild("status",{layout.status.width,layout.status.height});
    ImGui::Separator();
    ImGui::TextColored(muted,"%s",w.demonstration?"Demo data | No session connected":w.connected?"Shared session | Connected":"Shared session | Unavailable");
    ImGui::SameLine(); ImGui::TextColored(muted,"|  Up/Down select   Right details   1-6 views");
    ImGui::EndChild();ImGui::End();
}
std::vector<Transfer> demonstration() {
    constexpr std::uint64_t mib=1024*1024;
    return {
        {"1000000000000000000000000000000000000001","Alpine Linux 3.22 - x86_64.iso",true,true,false,212*mib,412*mib,""},
        {"2000000000000000000000000000000000000002","Debian 13.0.0 - amd64 netinst.iso",true,true,true,754*mib,754*mib,""},
        {"3000000000000000000000000000000000000003","Field recordings - community archive - unabridged directory with a deliberately long transfer name for clipping and detail wrapping",false,false,false,418*mib,2400*mib,""},
        {"4000000000000000000000000000000000000004","Open map tiles - Central Europe",false,false,false,0,1800*mib,""},
        {"5000000000000000000000000000000000000005","Public domain image collection",true,false,false,142*mib,980*mib,"Waiting for a local peer; demonstration diagnostic."},
        {"6000000000000000000000000000000000000006","Research ## dataset ### sample 06\nsecond line\rCR\tTab",true,true,true,64*mib,64*mib,""}
    };
}
}
