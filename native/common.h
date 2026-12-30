#pragma once
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <msctf.h>
#include <initguid.h>
#include <inputscope.h>
#include <wrl/client.h>
#include <algorithm>
#include <vector>
#include <string>
#include <memory>
#include <atomic>
#include <iterator>
using Microsoft::WRL::ComPtr;
using std::wstring;
using std::vector;
constexpr GUID EchoClass={0xcbdf6a87,0x045a,0x443a,{0x92,0x42,0x75,0xb1,0x94,0x4e,0x87,0xda}};
constexpr GUID EchoProfile={0x7dafa2a4,0xcaf8,0x4876,{0x8c,0x2f,0x87,0x78,0x93,0xdc,0x45,0xf8}};
constexpr LANGID Chinese=0x0804;
inline vector<wstring> split(const wstring& s, wchar_t sep) {
    vector<wstring> v;
    if (s.empty()) return v;
    size_t start=0;
    for (;;) {
        size_t pos=s.find(sep,start);
        v.emplace_back(s.substr(start,pos-start));
        if (pos==wstring::npos) return v;
        start=pos+1;
    }
}
struct Channel {
    HANDLE pipe=INVALID_HANDLE_VALUE;
    DWORD serial=0;
    int theme=0,points=12,face=0;
    wstring seq()const{return L"010"+std::to_wstring(serial);}
    wstring app,contextEvent;
    const DWORD* policy=nullptr;
    DWORD revision=0;
    bool basic=true,stats=false,offered=false;
    wstring identity() const {return std::to_wstring(basic?0:revision)+L"|"+app;}
    // Only read the app list on change. A missing or incomplete policy
    // disables surrounding text, receipts and personal predictions.
    bool refreshPolicy(){
        DWORD v=policy?*reinterpret_cast<const volatile DWORD*>(policy):0;
        if(v==revision)return false;
        revision=0;basic=true;
        if(v && !(v&1)){
            MemoryBarrier();
            bool block=policy[1]!=0 || app.empty();
            auto names=reinterpret_cast<const wchar_t*>(policy+2);
            size_t n=wcsnlen_s(names,32764);
            if(n>=32764)return true;
            if(!block&&n){
                for(auto& name:split(wstring(names,n),L'\n')){
                    if(CompareStringOrdinal(name.c_str(),-1,app.c_str(),-1,TRUE)==CSTR_EQUAL){
                        block=true;break;
                    }
                }
            }
            MemoryBarrier();
            if(*reinterpret_cast<const volatile DWORD*>(policy)==v){
                revision=v;basic=block;
            }
        }
        return true;
    }
    bool wantsContext() const {
        if(basic)return false;
        if(contextEvent.empty())return false;
        HANDLE gate=OpenEventW(SYNCHRONIZE,FALSE,contextEvent.c_str());
        if(!gate)return false;
        bool enabled=WaitForSingleObject(gate,0)==WAIT_OBJECT_0;
        CloseHandle(gate);
        return enabled;
    }
    vector<wstring> words,parts;
    wstring label;
    bool waiting=false,receipts=false,follow=false;
    wchar_t stage=0;
    Channel(){
        wchar_t path[1024]={};
        GetModuleFileNameW(nullptr,path,1023);
        auto p=wcsrchr(path,L'\\');
        app=p?p+1:path;
    }
    ~Channel(){disconnect();}
    void clear(){
        stats=offered=false; waiting=false; receipts=false; follow=false; stage=0; words.clear();parts.clear();label.clear();++serial;
    }
    void disconnect(){
        clear();
        if(pipe!=INVALID_HANDLE_VALUE)CloseHandle(pipe);
        pipe=INVALID_HANDLE_VALUE;
        if(policy)UnmapViewOfFile(policy);
        policy=nullptr;revision=0;basic=true;
    }
    bool connected() const {
        DWORD available=0;
        return pipe!=INVALID_HANDLE_VALUE&&PeekNamedPipe(pipe,nullptr,0,nullptr,&available,nullptr);
    }
    bool connect(){
        DWORD n=0;
        if(connected())return true;
        if(pipe!=INVALID_HANDLE_VALUE)disconnect();
        DWORD session=0;
        if(!ProcessIdToSessionId(GetCurrentProcessId(),&session)) return false;
        wchar_t base[1024];
        DWORD len=GetEnvironmentVariableW(L"LOCALAPPDATA",base,1024);
        if(!len||len>=1024)return false;
        wstring file=wstring(base)+L"\\EchoIME\\host-"+std::to_wstring(session)+L".txt";
        HANDLE token=CreateFileW(file.c_str(),GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_DELETE,nullptr,OPEN_EXISTING,0,nullptr);
        if(token==INVALID_HANDLE_VALUE)return false;
        char data[33]={};
        BOOL ok=ReadFile(token,data,sizeof(data),&n,nullptr);
        CloseHandle(token);
        if(!ok||n!=32)return false;
        wstring address=L"\\\\.\\pipe\\EchoIME-";
        for(unsigned i=0;i<n;++i){
            if(!isxdigit((unsigned char)data[i]))return false;
            address+=data[i];
        }
        contextEvent=L"Local\\EchoIME.Context9."+wstring(data,data+n);
        pipe=CreateFileW(address.c_str(),GENERIC_READ|GENERIC_WRITE,0,nullptr,OPEN_EXISTING,
                         SECURITY_SQOS_PRESENT|SECURITY_IDENTIFICATION,nullptr);
        if(pipe==INVALID_HANDLE_VALUE)return false;
        DWORD mode=PIPE_READMODE_MESSAGE|PIPE_NOWAIT;
        if(!SetNamedPipeHandleState(pipe,&mode,nullptr,nullptr)){disconnect();return false;}
        auto name=L"Local\\EchoIME.Policy."+wstring(data,data+n);
        HANDLE map=OpenFileMappingW(FILE_MAP_READ,FALSE,name.c_str());
        if(map){
            policy=static_cast<const DWORD*>(MapViewOfFile(map,FILE_MAP_READ,0,0,65536));
            CloseHandle(map);
        }
        return true;
    }
    bool send(const wstring& py,const wstring& before){
        clear();
        if(!connect())return false;
        wstring s=seq()+L"\n"+identity()+L"\n"+py+L"\n"+(basic?L"":before);
        DWORD n=0;
        if(!WriteFile(pipe,s.data(),DWORD(s.size()*2),&n,nullptr)||n!=s.size()*2){disconnect();return false;}
        waiting=true;
        return true;
    }
    void count(const wstring& code) noexcept {
        if(!stats||basic||pipe==INVALID_HANDLE_VALUE)return;
        try{
            wstring s=seq()+L"\n"+identity()+L"\n#"+code+L"\n";
            DWORD n=0;
            WriteFile(pipe,s.data(),DWORD(s.size()*2),&n,nullptr);
        }catch(...){}
    }
    void offer(){
        if(stats&&!offered){offered=true;count(L"O");}
    }
    void committed(int kind,const wstring& text,size_t prefix) noexcept {
        if(!stats)return;
        try{
            int han=0,extra=0;
            for(size_t i=0;i<text.size();++i){
                unsigned c=text[i];
                if(IS_HIGH_SURROGATE(c)&&i+1<text.size()&&IS_LOW_SURROGATE(text[i+1])){
                    c=0x10000+((c-0xd800)<<10)+(text[++i]-0xdc00);
                }
                if((c>=0x3400&&c<=0x4dbf)||(c>=0x4e00&&c<=0x9fff)||(c>=0x20000&&c<=0x323af)){
                    ++han;if(i>=prefix)++extra;
                }
            }
            count(std::to_wstring(kind)+L","+std::to_wstring(han)+L","+std::to_wstring(extra));
        }catch(...){}
    }
    // A receipt contains only the request ID, the stage and the displayed index.
    // Older hosts never opt in. A failed receipt must never retry a text insertion.
    void selected(size_t index,wchar_t displayedStage=0) noexcept {
        if(!receipts || pipe==INVALID_HANDLE_VALUE)return;
        if(!displayedStage){
            if(!stage || index>=words.size())return;
            displayedStage=stage;
        }
        receipts=false;
        try{
            wstring s=seq()+L"\n"+identity()+L"\n!"+displayedStage+std::to_wstring(index)+L"\n";
            DWORD n=0;
            WriteFile(pipe,s.data(),DWORD(s.size()*2),&n,nullptr);
        }catch(...){}
    }
    bool poll(){
        bool changed=false;
        for(int loops=0;loops<32 && pipe!=INVALID_HANDLE_VALUE;loops++){
            DWORD n=0;
            if(!PeekNamedPipe(pipe,nullptr,0,nullptr,&n,nullptr)){disconnect();return true;}
            if(!n)break;
            wchar_t text[4096];
            if(!ReadFile(pipe,text,sizeof(text),&n,nullptr)||n%2){disconnect();return true;}
            auto fields=split(wstring(text,n/2),L'\n');
            if(fields.size()!=5||fields[0]!=seq())continue;
            auto& code=fields[1];
            auto sep=code.find(L':');
            if(sep!=wstring::npos&&code.size()==sep+5){
                int mode=code[sep+1]-L'0',size=(code[sep+2]-L'0')*10+code[sep+3]-L'0',family=code[sep+4]-L'0';
                if(mode>=0&&mode<=2&&size>=10&&size<=16&&family>=0&&family<=2){theme=mode;points=size;face=family;}
                code.resize(sep);
            }
            stats=!basic&&!code.empty()&&code.back()==L'#';
            if(stats)code.pop_back();
            follow=!code.empty()&&code.back()==L'*';
            if(follow)code.pop_back();
            if(fields[1]==L"D+")receipts=true;
            stage=fields[1].empty()?0:fields[1][0];
            label=fields[2];
            words=split(fields[3],L'\t');
            parts=split(fields[4],L'\t');
            waiting=fields[1]!=L"F";
            changed=true;
        }
        return changed;
    }
};
