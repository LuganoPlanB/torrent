#include "session_client.h"
#include <spawn.h>
#include <sys/wait.h>
#include <poll.h>
#include <fcntl.h>
#include <unistd.h>
#include <signal.h>
#include <chrono>
#include <cerrno>
#include <stdexcept>

extern char** environ;
namespace planb {
SessionResult decode_response(const std::string& input, Request operation) {
    SessionResult out;out.operation=operation;
    try {
        std::size_t offset=4;
        auto integer=[&](unsigned size) {
            if(size>input.size()-std::min(offset,input.size()))throw std::runtime_error("Truncated desktop response");
            std::uint64_t value=0;while(size--)value=(value<<8)|static_cast<unsigned char>(input[offset++]);return value;
        };
        auto text=[&] {
            auto size=integer(4);if(size>input.size()-offset)throw std::runtime_error("Truncated desktop text");
            auto value=input.substr(offset,size);offset+=size;return value;
        };
        if(input.starts_with("PBE1")) {auto code=text();out.error=code+": "+text();}
        else if(input.starts_with("PBS1")) {
            auto count=integer(4);if(count>100000)throw std::runtime_error("Too many desktop rows");
            for(std::uint64_t i=0;i<count;++i) {
                Transfer row;row.id=text();row.name=text();
                if(row.id.size()!=40||row.id.find_first_not_of("0123456789ABCDEF")!=std::string::npos)throw std::runtime_error("Invalid snapshot ID");
                auto started=integer(1),active=integer(1),complete=integer(1);
                if(started>1||active>1||complete>1)throw std::runtime_error("Invalid snapshot flag");
                row.started=started;row.active=active;row.complete=complete;
                row.completed_bytes=integer(8);row.size_bytes=integer(8);row.message=text();out.rows.push_back(std::move(row));
            }
        } else throw std::runtime_error("Missing desktop response header");
        if(offset!=input.size())throw std::runtime_error("Trailing desktop response data");
    }catch(const std::exception& e){out.rows.clear();out.error=std::string("protocol: ")+e.what();}
    return out;
}
namespace {
SessionResult invoke(const std::filesystem::path& bridge,const std::filesystem::path& directory,Request operation,const std::string& argument,std::chrono::milliseconds timeout) {
    int pipefd[2];if(pipe2(pipefd,O_CLOEXEC)!=0)throw std::runtime_error("Cannot create desktop client pipe");
    posix_spawn_file_actions_t actions;posix_spawn_file_actions_init(&actions);
    posix_spawn_file_actions_adddup2(&actions,pipefd[1],STDOUT_FILENO);
    posix_spawn_file_actions_addclose(&actions,pipefd[0]);
    const char* command=operation==Request::Add?"add":operation==Request::Pause?"pause":operation==Request::Resume?"resume":"list";
    auto script=bridge.string(),session=directory.string();
    char* argv[]={const_cast<char*>("python3"),script.data(),const_cast<char*>("--session"),session.data(),const_cast<char*>(command),const_cast<char*>(argument.c_str()),nullptr};
    if(operation==Request::Refresh)argv[5]=nullptr;
    pid_t pid=0;const int error=posix_spawnp(&pid,"python3",&actions,nullptr,argv,environ);
    posix_spawn_file_actions_destroy(&actions);close(pipefd[1]);
    if(error){close(pipefd[0]);throw std::runtime_error("Cannot launch Python desktop client");}
    fcntl(pipefd[0],F_SETFL,O_NONBLOCK);
    const auto deadline=std::chrono::steady_clock::now()+timeout;
    std::string output;bool eof=false,exited=false;int status=0;
    auto reap=[&]{while(waitpid(pid,&status,0)<0&&errno==EINTR){}exited=true;};
    auto stop=[&]{if(!exited){kill(pid,SIGKILL);reap();}close(pipefd[0]);};
    while(!eof||!exited) {
        if(std::chrono::steady_clock::now()>=deadline){stop();throw std::runtime_error("Desktop client timed out before response and process exit");}
        // EOF is not process completion: a child can close stdout and stall.
        // Continue checking WNOHANG under the same deadline through its exit.
        pollfd poller{eof?-1:pipefd[0],POLLIN,0};poll(&poller,1,20);
        char buffer[8192];ssize_t size;
        while(!eof&&(size=read(pipefd[0],buffer,sizeof buffer))>0) {
            output.append(buffer,size);
            if(output.size()>16*1024*1024){stop();throw std::runtime_error("Desktop response exceeds 16 MiB");}
        }
        if(!eof&&size==0)eof=true;
        else if(!eof&&size<0&&errno!=EAGAIN&&errno!=EWOULDBLOCK&&errno!=EINTR){stop();throw std::runtime_error("Cannot read desktop response");}
        if(!exited){
            const auto result=waitpid(pid,&status,WNOHANG);
            if(result==pid)exited=true;
            else if(result<0&&errno!=EINTR){close(pipefd[0]);throw std::runtime_error("Cannot collect desktop client status");}
        }
    }
    close(pipefd[0]);
    auto response=decode_response(output,operation);
    // The bridge deliberately uses a nonzero exit with PBE1. Keep that typed
    // error, but never treat a successful payload from a failed child as success.
    if((!WIFEXITED(status)||WEXITSTATUS(status)!=0)&&(response.error.empty()||!output.starts_with("PBE1")))
        throw std::runtime_error("Desktop client exited unsuccessfully");
    return response;
}
}
SessionAdapter::SessionAdapter(std::filesystem::path bridge,std::filesystem::path directory,std::chrono::milliseconds timeout):bridge_(std::move(bridge)),directory_(std::move(directory)),timeout_(timeout),thread_([this]{work();}){}
SessionAdapter::~SessionAdapter(){{std::lock_guard lock(mutex_);stopping_=true;}cv_.notify_one();thread_.join();}
bool SessionAdapter::submit(Request operation,const std::string& argument) {
    std::lock_guard lock(mutex_);if(busy_)return false;busy_=true;request_=std::pair{operation,argument};cv_.notify_one();return true;
}
std::optional<SessionResult> SessionAdapter::take(){std::lock_guard lock(mutex_);auto out=std::move(result_);result_.reset();if(out)busy_=false;return out;}
void SessionAdapter::work(){
    for(;;){
        std::pair<Request,std::string> request;
        {std::unique_lock lock(mutex_);cv_.wait(lock,[&]{return stopping_||request_.has_value();});if(stopping_)return;request=std::move(*request_);request_.reset();}
        SessionResult result;result.operation=request.first;
        try{result=invoke(bridge_,directory_,request.first,request.second,timeout_);}catch(const std::exception& e){result.error=e.what();}
        {std::lock_guard lock(mutex_);result_=std::move(result);}
    }
}
}
