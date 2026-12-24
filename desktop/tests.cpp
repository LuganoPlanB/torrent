#include "workspace.h"
#include "session_client.h"
#include <imgui_impl_null.h>
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <filesystem>
#include <fstream>
#include <thread>
#include <unistd.h>
#include <signal.h>
#include <sys/wait.h>

namespace {
unsigned checks=0;
void require(bool result,const char* name){++checks;if(!result)throw std::runtime_error(name);}
void frame(planb::Workspace& w,planb::Layout& l,const imkit::Theme& t){auto size=ImGui::GetIO().DisplaySize;ImGui_ImplNull_NewFrame();ImGui::GetIO().DisplaySize=size;ImGui::NewFrame();planb::draw_workspace(w,l,t);ImGui::Render();ImGui_ImplNullRender_RenderDrawData(ImGui::GetDrawData());}
void key(ImGuiKey k,planb::Workspace& w,planb::Layout& l,const imkit::Theme& t){ImGui::GetIO().AddKeyEvent(k,true);frame(w,l,t);ImGui::GetIO().AddKeyEvent(k,false);frame(w,l,t);}
void click(float x,float y,planb::Workspace& w,planb::Layout& l,const imkit::Theme& t){
    auto& io=ImGui::GetIO();io.AddMousePosEvent(x,y);frame(w,l,t);
    io.AddMouseButtonEvent(0,true);frame(w,l,t);io.AddMouseButtonEvent(0,false);frame(w,l,t);
    frame(w,l,t);
}
planb::SessionResult await(planb::SessionAdapter& adapter){
    auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(4);
    while(std::chrono::steady_clock::now()<deadline){if(auto result=adapter.take())return std::move(*result);std::this_thread::sleep_for(std::chrono::milliseconds(10));}
    throw std::runtime_error("client failed to settle within test bound");
}
void client_regressions(){
    char name[]="/tmp/planb-desktop-client-XXXXXX";auto directory=mkdtemp(name);require(directory!=nullptr,"private helper fixture directory");
    const auto path=std::filesystem::path(directory);const auto helper=path/"helper.py";
    struct Cleanup{std::filesystem::path path;~Cleanup(){std::filesystem::remove_all(path);}}cleanup{path};
    auto script=[&](const std::string& code){std::ofstream(helper)<<code;};
    const std::string success="import os,sys,time\nos.write(1,b'PBS1'+bytes(4))\n";
    script(success);
    {planb::SessionAdapter adapter(helper,path);require(adapter.submit(planb::Request::Refresh,""),"worker accepts refresh");require(await(adapter).error.empty(),"successful child snapshot accepted");}
    script(success+"sys.exit(7)\n");
    {planb::SessionAdapter adapter(helper,path);adapter.submit(planb::Request::Refresh,"");require(await(adapter).error.find("unsuccessfully")!=std::string::npos,"success payload from failed child rejected");}
    script("import os,sys,struct\ns=lambda x:struct.pack('!I',len(x))+x\nos.write(1,b'PBE1'+s(b'fixture')+s(b'action failed'))\nsys.exit(2)\n");
    {planb::SessionAdapter adapter(helper,path);adapter.submit(planb::Request::Pause,"");require(await(adapter).error=="fixture: action failed","nonzero typed bridge error preserved");}
    script(success+"open(sys.argv[2]+'/pid','w').write(str(os.getpid()))\nos.close(1)\ntime.sleep(30)\n");
    const auto start=std::chrono::steady_clock::now();
    {planb::SessionAdapter adapter(helper,path,std::chrono::milliseconds(350));adapter.submit(planb::Request::Refresh,"");require(await(adapter).error.find("timed out")!=std::string::npos,"EOF followed by stuck child respects deadline");}
    require(std::chrono::steady_clock::now()-start<std::chrono::seconds(2),"stuck helper and destructor remain bounded");
    pid_t pid=0;std::ifstream(path/"pid")>>pid;require(pid>0&&kill(pid,0)==-1&&errno==ESRCH,"timed-out helper no longer live");
    int status=0;require(waitpid(pid,&status,WNOHANG)==-1&&errno==ECHILD,"timed-out helper was reaped");
    script("import os,sys,time\nopen(sys.argv[2]+'/pid','w').write(str(os.getpid()))\ntime.sleep(30)\n");
    const auto closing=std::chrono::steady_clock::now();
    {planb::SessionAdapter adapter(helper,path,std::chrono::milliseconds(350));adapter.submit(planb::Request::Refresh,"");std::this_thread::sleep_for(std::chrono::milliseconds(100));}
    require(std::chrono::steady_clock::now()-closing<std::chrono::seconds(2),"shutdown with an active silent helper respects deadline");
    std::ifstream(path/"pid")>>pid;require(kill(pid,0)==-1&&errno==ESRCH&&waitpid(pid,&status,WNOHANG)==-1&&errno==ECHILD,"shutdown kills and reaps active helper");
    script("import time\ntime.sleep(1.2)\n"+success);
    {
        planb::SessionAdapter adapter(helper,path);planb::Workspace w;w.replace(planb::demonstration());
        auto id=w.selected_id;w.command(planb::Request::Refresh);require(adapter.submit(w.request,w.argument),"slow refresh dispatches");w.dispatched();
        std::this_thread::sleep_for(std::chrono::milliseconds(1050));
        require(w.polling&&!w.busy,"slow background poll leaves commands usable");
        w.command(planb::Request::Pause,id);w.move(1);w.command(planb::Request::Resume,w.selected_id);
        require(w.request==planb::Request::Pause&&w.argument==id&&w.busy,"mutation queues original ID once during poll");
        require(!adapter.submit(w.request,w.argument),"worker serializes queued mutation behind poll");
        auto result=await(adapter);const auto completed=std::chrono::steady_clock::now();w.completed(result.operation,std::move(result.rows),result.error,completed);
        require(w.busy&&w.request==planb::Request::Pause,"poll completion preserves queued mutation");
        require(adapter.submit(w.request,w.argument),"queued mutation dispatches after poll");w.dispatched();
        result=await(adapter);w.completed(result.operation,std::move(result.rows),result.error,completed);
        require(!w.busy&&!w.polling&&!w.refresh_due(completed+std::chrono::milliseconds(999)),"next poll waits from completion");
        require(w.refresh_due(completed+std::chrono::seconds(1)),"poll becomes due one second after completion");
    }
}
}
int main(){
    try {
        planb::Workspace w;w.replace(planb::demonstration());
        const auto first=w.selected_id; w.move(2);const auto selected=w.selected_id;
        auto reordered=w.rows;std::reverse(reordered.begin(),reordered.end());w.replace(reordered);
        require(w.selected_id==selected,"selection survives reordered snapshot");
        w.select_view(planb::View::Name);require(w.selected_id==selected,"selection survives name sorting");
        w.select_view(planb::View::Started);require(w.selected()&&w.selected()->started,"filtered selection has visible fallback");
        w.select_view(planb::View::Stopped);require(w.visible().size()==2,"stopped filter");
        w.select_view(planb::View::Complete);require(w.visible().size()==2,"complete filter");
        w.select_view(planb::View::Incomplete);require(w.visible().size()==4,"incomplete filter");
        w.replace({});require(w.selected()==nullptr&&w.selected_id.empty(),"empty snapshot clears selection");
        w.move(1);require(w.selected()==nullptr,"empty navigation safe");
        w.replace(planb::demonstration());w.select_view(planb::View::All);w.move(-999);require(w.selected_id==first,"home clamps");
        w.move(999);require(w.selected_id==w.rows.back().id,"end clamps");
        w.rows.back().name="A renamed transfer";w.reconcile();require(w.selected_id==w.rows.back().id,"rename retains identity");
        IMGUI_CHECKVERSION();ImGui::CreateContext();
        ImGui::GetIO().ConfigFlags|=ImGuiConfigFlags_NavEnableKeyboard;ImGui::GetIO().IniFilename=nullptr;
        auto font=std::filesystem::canonical("/proc/self/exe").parent_path()/"desktop-assets"/"Inter-Regular.ttf";
        require(ImGui::GetIO().Fonts->AddFontFromFileTTF(font.c_str(),16)!=nullptr,"production font loads");
        ImGui_ImplNull_Init();
        planb::Layout layout;auto theme=planb::make_theme();imkit::ApplyTheme(theme,1);
        ImGui::GetIO().DisplaySize={1024,768};w.replace(planb::demonstration());w.selected_id=first;w.select_view(planb::View::All);
        for(int i=0;i<5;++i)frame(w,layout,theme);
        key(ImGuiKey_J,w,layout,theme);require(w.selected_id==w.rows[1].id,"j selects next through actual ImGui input");
        key(ImGuiKey_K,w,layout,theme);require(w.selected_id==first,"k selects previous");
        key(ImGuiKey_RightArrow,w,layout,theme);require(w.focus==planb::Focus::Details,"right focuses details");
        key(ImGuiKey_RightArrow,w,layout,theme);require(w.detail_tab==1&&w.focus==planb::Focus::Details,"right in details opens Identity");
        key(ImGuiKey_LeftArrow,w,layout,theme);require(w.detail_tab==0&&w.focus==planb::Focus::Details,"left in details opens Overview");
        key(ImGuiKey_Escape,w,layout,theme);require(w.focus==planb::Focus::Transfers,"Escape returns focus");
        key(ImGuiKey_4,w,layout,theme);require(w.view==planb::View::Stopped,"numeric view switch");
        key(ImGuiKey_1,w,layout,theme);require(w.view==planb::View::All,"all view switch");
        w.selected_id=first;w.scroll_selection=w.focus_request=true;
        for(int i=0;i<4;++i)frame(w,layout,theme);
        click(layout.first_row.x+20,layout.first_row.y+layout.row_height*1.5f,w,layout,theme);require(w.selected_id==w.rows[1].id,"mouse selects transfer row");
        auto tab=layout.detail_tabs[1];click(tab.x+tab.width*.5f,tab.y+tab.height*.5f,w,layout,theme);require(w.detail_tab==1,"mouse opens identity tab");
        tab=layout.detail_tabs[0];click(tab.x+tab.width*.5f,tab.y+tab.height*.5f,w,layout,theme);require(w.detail_tab==0,"mouse returns to overview");
        require(planb::fit_transfer_name("literal ## name ### tail",10000)=="literal ## name ### tail","literal hash label syntax remains data");
        require(planb::fit_transfer_name("one\ntwo\rthree\tfour",10000)=="one\\ntwo\\rthree\\tfour","row line breaks are escaped");
        auto clipped=planb::fit_transfer_name(w.rows[2].name,120);
        require(clipped.ends_with("..."),"long label ends in ellipsis");
        require(ImGui::CalcTextSize(clipped.data(),clipped.data()+clipped.size(),false).x<=120,"ellipsis fits cell width");
        auto utf8=planb::fit_transfer_name("éééééééééééééééééééééé",65);
        require(utf8.ends_with("...")&&utf8.find("\xc3.")==std::string::npos,"ellipsis preserves UTF-8 codepoint boundary");
        require(planb::fit_transfer_name("long name",0).empty(),"zero-width name cannot overflow");
        const auto odd=w.rows[5].name;
        require(odd.find("##")!=std::string::npos&&odd.find('\n')!=std::string::npos,"odd demonstration metadata present");
        w.rows[1].name="literal ## name ### tail\nsecond line";
        const auto rename_id=w.selected_id;w.reconcile();frame(w,layout,theme);
        require(w.selected_id==rename_id&&w.rows[1].name.find('\n')!=std::string::npos,"rendering odd names preserves original metadata and identity");
        const auto before_resize=w.selected_id;
        for(auto size:{ImVec2(1024,768),ImVec2(1600,900)})for(float scale:{1.0f,1.5f}) {
            imkit::ApplyTheme(theme,scale);ImGui::GetIO().DisplaySize=size;
            for(int i=0;i<3;++i)frame(w,layout,theme);
            auto a=layout.list,b=layout.details,c=layout.status;
            require(a.width>0&&a.height>0&&b.width>0&&b.height>0,"all workspace panes have positive area");
            require((a.x+a.width<=b.x+.5f)||(a.y+a.height<=b.y+.5f),"list and details do not overlap");
            require(std::max(a.y+a.height,b.y+b.height)<=c.y+.5f,"status does not overlap work panes");
            require(layout.errors==0,"Clay error-free at required geometry");
            require(w.selected_id==before_resize,"resize and scale preserve selection");
            w.selected_id=w.rows[2].id;w.focus=planb::Focus::Details;w.scroll_selection=true;
            for(int i=0;i<4;++i)frame(w,layout,theme);
            require(layout.list_scroll_y==0,"already-visible detail selection leaves top row intact");
            if(layout.list.height>layout.row_height*7.5f)
                require(layout.submitted_rows==w.rows.size(),"all rows submitted when the viewport fits the full list");
            w.selected_id=before_resize;
        }
        ImGui::GetIO().DisplaySize={1024,768};imkit::ApplyTheme(theme,1);
        w.request=planb::Request::None;w.busy=false;w.focus=planb::Focus::Transfers;
        key(ImGuiKey_P,w,layout,theme);require(w.request==planb::Request::Pause&&w.argument==w.selected_id,"pause key requests selected stable ID");
        w.request=planb::Request::None;w.busy=true;
        key(ImGuiKey_R,w,layout,theme);require(w.request==planb::Request::None,"pending operation blocks duplicate command");
        w.busy=false;
        click(layout.add_button.x+10,layout.add_button.y+10,w,layout,theme);require(w.dialog_open,"mouse opens add dialog");
        ImGui::GetIO().AddInputCharactersUTF8("/tmp/local.torrent");frame(w,layout,theme);
        require(std::string(w.torrent_path)=="/tmp/local.torrent","add dialog receives keyboard path");
        click(layout.dialog_add.x+10,layout.dialog_add.y+10,w,layout,theme);require(w.request==planb::Request::Add&&w.argument=="/tmp/local.torrent","add button publishes path request");
        w.request=planb::Request::None;
        w.busy=true;key(ImGuiKey_Escape,w,layout,theme);require(w.dialog_open,"Escape cannot imply cancelling an in-flight import");w.busy=false;
        key(ImGuiKey_Escape,w,layout,theme);require(!w.dialog_open&&w.focus==planb::Focus::Transfers&&w.selected_id==before_resize,"cancel restores transfer focus and selection");
        auto empty_response=planb::decode_response(std::string("PBS1\0\0\0\0",8),planb::Request::Refresh);
        require(empty_response.error.empty()&&empty_response.rows.empty(),"empty shared snapshot transport");
        require(!planb::decode_response("PBS1",planb::Request::Refresh).error.empty(),"truncated shared response rejected");
        require(!planb::decode_response(std::string("PBS1\0\0\0\0x",9),planb::Request::Refresh).error.empty(),"trailing shared response rejected");
        const auto now=std::chrono::steady_clock::now();
        w.completed(planb::Request::Refresh,{},"connection lost",now);require(!w.connected&&w.connection_error=="connection lost","refresh failure records connection error");
        w.error="pause rejected";w.completed(planb::Request::Refresh,planb::demonstration(),"",now);
        require(w.connected&&w.connection_error.empty()&&w.error=="pause rejected","reconnect clears connection error and preserves actionable error");
        w.dialog_error="old import error";w.open_add();require(w.dialog_error.empty()&&w.message().empty(),"opening dialog excludes stale and unrelated errors");
        w.completed(planb::Request::Add,{},std::string(12000,'x'),now);require(w.dialog_open&&w.dialog_error.size()==12000&&w.error=="pause rejected","import failure stays exclusively in dialog");
        for(auto size:{ImVec2(1024,768),ImVec2(1600,900)})for(float scale:{1.0f,1.5f}){
            ImGui::GetIO().DisplaySize=size;imkit::ApplyTheme(theme,scale);
            for(int i=0;i<5;++i)frame(w,layout,theme);
            require(layout.dialog_add.y>0&&layout.dialog_add.y+layout.dialog_add.height<size.y&&layout.dialog_cancel.y+layout.dialog_cancel.height<size.y,"long import error leaves both controls onscreen");
        }
        ImGui_ImplNull_Shutdown();ImGui::DestroyContext();
        client_regressions();
        std::cout<<"workspace assertions: executed="<<checks<<" passed="<<checks<<" failed=0 skipped=0\n";return 0;
    }catch(const std::exception& e){std::cerr<<"workspace assertion "<<checks<<" failed: "<<e.what()<<'\n';return 1;}
}
