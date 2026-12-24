#include "workspace.h"
#include "session_client.h"
#include <SDL.h>
#include <SDL_opengl.h>
#include <imgui_impl_sdl2.h>
#include <imgui_impl_opengl3.h>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <vector>
#include <memory>
#include <chrono>
#include <iomanip>

namespace {
std::string json_text(const std::string& value){
    std::string out="\"";for(unsigned char c:value){if(c=='"'||c=='\\'){out+='\\';out+=c;}else if(c<32){char code[7];std::snprintf(code,sizeof code,"\\u%04x",c);out+=code;}else out+=c;}return out+'"';
}
void record_state(const std::filesystem::path& path,const planb::Workspace& w,const planb::Layout& l,unsigned frames,unsigned captures){
    if(path.empty())return;
    auto temporary=path;temporary+=".tmp";std::ofstream out(temporary);
    out<<"{\"frames\":"<<frames<<",\"captures\":"<<captures<<",\"busy\":"<<w.busy<<",\"polling\":"<<w.polling<<",\"dialog\":"<<w.dialog_open<<",\"draft\":"<<json_text(w.torrent_path)<<",\"focus\":"<<json_text(w.focus==planb::Focus::Transfers?"transfers":"details")<<",\"connected\":"<<w.connected<<",\"error\":"<<json_text(w.message())<<",\"selected\":"<<json_text(w.selected_id)<<",\"rows\":[";
    for(std::size_t i=0;i<w.rows.size();++i){const auto& r=w.rows[i];if(i)out<<',';out<<"{\"id\":"<<json_text(r.id)<<",\"started\":"<<r.started<<",\"complete\":"<<r.complete<<",\"completed_bytes\":"<<r.completed_bytes<<",\"size_bytes\":"<<r.size_bytes<<'}';}
    out<<"],\"targets\":{";bool first=true;
    for(auto [name,rect]:{std::pair{"add",l.add_button},{"pause",l.pause_button},{"resume",l.resume_button},{"path",l.path_input},{"confirm",l.dialog_add},{"cancel",l.dialog_cancel}}){if(!first)out<<',';first=false;out<<json_text(name)<<":["<<rect.x<<','<<rect.y<<','<<rect.width<<','<<rect.height<<']';}
    out<<"}}\n";out.close();std::filesystem::rename(temporary,path);
}
struct Host {
    SDL_Window* window=nullptr;
    SDL_GLContext gl=nullptr;
    bool imgui=false, platform=false, renderer=false;
    ~Host() {
        if(renderer) ImGui_ImplOpenGL3_Shutdown();
        if(platform) ImGui_ImplSDL2_Shutdown();
        if(imgui) ImGui::DestroyContext();
        if(gl) SDL_GL_DeleteContext(gl);
        if(window) SDL_DestroyWindow(window);
        SDL_Quit();
    }
    Host() {
        if(SDL_Init(SDL_INIT_VIDEO|SDL_INIT_TIMER)!=0) throw std::runtime_error(SDL_GetError());
        SDL_GL_SetAttribute(SDL_GL_CONTEXT_MAJOR_VERSION,3);
        SDL_GL_SetAttribute(SDL_GL_CONTEXT_MINOR_VERSION,0);
        SDL_GL_SetAttribute(SDL_GL_DOUBLEBUFFER,1);
        window=SDL_CreateWindow("planb-torrent",SDL_WINDOWPOS_CENTERED,SDL_WINDOWPOS_CENTERED,1024,768,SDL_WINDOW_OPENGL|SDL_WINDOW_RESIZABLE|SDL_WINDOW_ALLOW_HIGHDPI);
        if(!window) throw std::runtime_error(SDL_GetError());
        SDL_SetWindowMinimumSize(window,800,600);
        gl=SDL_GL_CreateContext(window);
        if(!gl) throw std::runtime_error(SDL_GetError());
        SDL_GL_MakeCurrent(window,gl); SDL_GL_SetSwapInterval(0);
        IMGUI_CHECKVERSION(); ImGui::CreateContext();imgui=true;
        auto& io=ImGui::GetIO();io.ConfigFlags|=ImGuiConfigFlags_NavEnableKeyboard;io.IniFilename=nullptr;
        const auto font=std::filesystem::canonical("/proc/self/exe").parent_path()/"desktop-assets"/"Inter-Regular.ttf";
        if(!std::filesystem::is_regular_file(font)||!io.Fonts->AddFontFromFileTTF(font.c_str(),16))
            throw std::runtime_error("Missing desktop-assets/Inter-Regular.ttf beside executable");
        platform=ImGui_ImplSDL2_InitForOpenGL(window,gl);
        renderer=ImGui_ImplOpenGL3_Init("#version 130");
        if(!platform||!renderer) throw std::runtime_error("Dear ImGui backend initialization failed");
    }
    bool frame(planb::Workspace& w,planb::Layout& layout,const imkit::Theme& theme) {
        SDL_Event event;bool running=true;
        while(SDL_PollEvent(&event)) {ImGui_ImplSDL2_ProcessEvent(&event);if(event.type==SDL_QUIT)running=false;}
        int width=0,height=0; SDL_GL_GetDrawableSize(window,&width,&height);
        if(width<=0||height<=0) {SDL_Delay(10);return running;}
        ImGui_ImplOpenGL3_NewFrame();ImGui_ImplSDL2_NewFrame();ImGui::NewFrame();
        planb::draw_workspace(w,layout,theme);ImGui::Render();
        glViewport(0,0,width,height);glClearColor(.94f,.96f,.98f,1);glClear(GL_COLOR_BUFFER_BIT);
        ImGui_ImplOpenGL3_RenderDrawData(ImGui::GetDrawData());
        return running;
    }
    void capture(const std::filesystem::path& path) {
        int width,height; SDL_GL_GetDrawableSize(window,&width,&height);
        std::vector<unsigned char> pixels(static_cast<std::size_t>(width)*height*3);
        glPixelStorei(GL_PACK_ALIGNMENT,1);glReadBuffer(GL_BACK);
        glReadPixels(0,0,width,height,GL_RGB,GL_UNSIGNED_BYTE,pixels.data());
        if(glGetError()!=GL_NO_ERROR)throw std::runtime_error("Framebuffer readback failed");
        std::ofstream out(path,std::ios::binary);out<<"P6\n"<<width<<" "<<height<<"\n255\n";
        for(int y=height-1;y>=0;--y) out.write(reinterpret_cast<char*>(pixels.data()+static_cast<std::size_t>(y)*width*3),width*3);
        if(!out)throw std::runtime_error("Capture write failed");
    }
};
}
int main(int argc,char** argv) {
    try {
        std::filesystem::path smoke,session,state_output;
        bool journey_matrix=false;
        float font_scale=1;
        bool empty=false;
        for(int i=1;i<argc;++i) {
            std::string arg=argv[i];
            if(arg=="--smoke"&&i+1<argc)smoke=argv[++i];
            else if(arg=="--smoke-journey"&&i+1<argc){smoke=argv[++i];journey_matrix=true;}
            else if(arg=="--session"&&i+1<argc)session=argv[++i];
            else if(arg=="--state-output"&&i+1<argc)state_output=argv[++i];
            else if(arg=="--font-scale"&&i+1<argc){font_scale=std::stof(argv[++i]);if(!(font_scale>=.5f&&font_scale<=2.5f))throw std::runtime_error("Font scale must be 0.5..2.5");}
            else if(arg=="--empty")empty=true;
            else if(arg=="--help") {std::cout<<"planb-torrent-desktop [--session PRIVATE_DIRECTORY] [--font-scale 1.0] [--empty]\nWithout --session, displays labeled demonstration data. Start the session separately with the CLI serve command.\n";return 0;}
            else throw std::runtime_error("Unknown/incomplete option: "+arg);
        }
        Host host;
        planb::Workspace w;w.replace(empty||!session.empty()?std::vector<planb::Transfer>{}:planb::demonstration());
        std::unique_ptr<planb::SessionAdapter> adapter;
        if(!session.empty()){
            w.demonstration=false;w.session_label="Shared session";
            adapter=std::make_unique<planb::SessionAdapter>(std::filesystem::canonical("/proc/self/exe").parent_path()/"desktop-assets/session_bridge.py",session);
            w.command(planb::Request::Refresh);
        }
        planb::Layout layout;auto theme=planb::make_theme();imkit::ApplyTheme(theme,font_scale);
        if(smoke.empty()) {
            bool running=true;
            unsigned frames=0,captures=0;
            while(running) {
                if(adapter)if(auto result=adapter->take()){
                    w.completed(result->operation,std::move(result->rows),std::move(result->error),std::chrono::steady_clock::now());
                }
                if(adapter&&w.refresh_due(std::chrono::steady_clock::now()))w.command(planb::Request::Refresh);
                if(w.request!=planb::Request::None){
                    if(adapter){if(adapter->submit(w.request,w.argument))w.dispatched();}
                    else {w.completed(w.request,{},"No session connected. Launch with --session and a running CLI session owner.",std::chrono::steady_clock::now());w.request=planb::Request::None;}
                }
                running=host.frame(w,layout,theme);++frames;
                if(!state_output.empty()&&ImGui::IsKeyPressed(ImGuiKey_F12)){auto path=state_output;path+=".ppm";host.capture(path);++captures;}
                record_state(state_output,w,layout,frames,captures);
                SDL_GL_SwapWindow(host.window);SDL_Delay(10);
            }
            return 0;
        }
        std::filesystem::create_directories(smoke);
        std::ofstream manifest(smoke/"matrix.tsv");
        manifest<<"case\twidth\theight\tscale\trows\tfocus\tlist_x\tlist_y\tlist_w\tlist_h\tdetails_x\tdetails_y\tdetails_w\tdetails_h\tstatus_y\tstatus_h\n";
        unsigned captures=0;
        for(auto dimensions:{std::pair{1024,768},std::pair{1600,900}})for(float scale:{1.0f,1.5f})for(int scenario=0;scenario<3;++scenario) {
            SDL_SetWindowSize(host.window,dimensions.first,dimensions.second);
            SDL_WarpMouseInWindow(host.window,0,0);
            imkit::ApplyTheme(theme,scale);
            w.dialog_open=false;w.error.clear();w.connection_error.clear();w.dialog_error.clear();
            w.replace(!journey_matrix&&scenario==0?std::vector<planb::Transfer>{}:planb::demonstration());
            w.select_view(planb::View::All);
            if(journey_matrix){
                if(scenario==0){w.dialog_open=true;w.dialog_focus=true;std::snprintf(w.torrent_path,sizeof w.torrent_path,"/home/user/Downloads/local-transfer.torrent");}
                if(scenario==2)w.error="session_unavailable: Cannot reach the shared session. Start the CLI serve command for this private directory, then choose Refresh.";
            }else if(scenario==2){w.selected_id=w.rows[2].id;w.focus=planb::Focus::Details;w.focus_request=true;}
            for(int frame=0;frame<8;++frame){host.frame(w,layout,theme);if(frame<7)SDL_GL_SwapWindow(host.window);SDL_Delay(12);}
            std::string name=std::to_string(dimensions.first)+"x"+std::to_string(dimensions.second)+"-"+(scale==1?"100":"150")+"-"+(journey_matrix?(scenario==0?"dialog":scenario==1?"list":"error"):(scenario==0?"empty":scenario==1?"populated":"long-details"));
            host.capture(smoke/(name+".ppm"));
            int width,height;SDL_GL_GetDrawableSize(host.window,&width,&height);
            if(width!=dimensions.first||height!=dimensions.second||layout.errors)throw std::runtime_error("Capture size/layout mismatch");
            auto a=layout.list,b=layout.details,c=layout.status;
            manifest<<name<<'\t'<<width<<'\t'<<height<<'\t'<<scale<<'\t'<<w.rows.size()<<'\t'<<(w.focus==planb::Focus::Details?"details":"transfers")<<'\t'<<a.x<<'\t'<<a.y<<'\t'<<a.width<<'\t'<<a.height<<'\t'<<b.x<<'\t'<<b.y<<'\t'<<b.width<<'\t'<<b.height<<'\t'<<c.y<<'\t'<<c.height<<'\n';
            SDL_GL_SwapWindow(host.window);++captures;
        }
        std::ofstream facts(smoke/"renderer.txt");facts<<"OpenGL "<<glGetString(GL_VERSION)<<"\nRenderer "<<glGetString(GL_RENDERER)<<"\nImGui "<<IMGUI_VERSION<<"\ncaptures "<<captures<<"\nClay errors "<<layout.errors<<'\n';
        std::cout<<"native workspace: "<<captures<<" captures; Clay errors="<<layout.errors<<"\n";
        return captures==12&&manifest?0:1;
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
