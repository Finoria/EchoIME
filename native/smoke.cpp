#include "common.h"
#include <cstdio>
#include <chrono>
#ifdef ECHO_SOLO_SMOKE
#include <psapi.h>
#pragma comment(lib,"psapi.lib")
#endif
#define CHECK(x) do { HRESULT hr_=(x); if(FAILED(hr_)){printf("line %d HRESULT=%08lx %s\n",__LINE__,hr_,#x);return 1;} } while(0)
#define REQUIRE(x) do {if(!(x)){printf("line %d failed: %s, last=%lu\n",__LINE__,#x,GetLastError());return 1;}}while(0)

// Test-only document. Windows supplies ITfContext, edit locks, ranges and ITfInsertAtSelection.
struct Store final : ITextStoreACP {
    HWND window=nullptr;
    ComPtr<ITextStoreACPSink> sink;
    wstring value;
    LONG a=0,b=0;
    ULONG refs=1;
    bool locked=false;
    int contextReads=0,readSessionTexts=0;
    bool readOnly=false;
    RECT caret{64,64,64,88};
    ULONG STDMETHODCALLTYPE AddRef() override{return ++refs;}
    ULONG STDMETHODCALLTYPE Release() override{auto n=--refs;if(!n)delete this;return n;}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id,void**v) override{
        *v=nullptr;if(id!=__uuidof(ITextStoreACP)&&id!=IID_IUnknown)return E_NOINTERFACE;
        *v=static_cast<ITextStoreACP*>(this);AddRef();return S_OK;
    }
#define METHOD HRESULT STDMETHODCALLTYPE
    METHOD AdviseSink(REFIID,IUnknown* obj,DWORD) override{return obj->QueryInterface(IID_PPV_ARGS(&sink));}
    METHOD UnadviseSink(IUnknown*) override{sink.Reset();return S_OK;}
    METHOD RequestLock(DWORD flags,HRESULT* res) override{
        if(!sink)return E_UNEXPECTED;
        if(locked){*res=TS_E_SYNCHRONOUS;return S_OK;}
        readOnly=(flags&TS_LF_READWRITE)==TS_LF_READ;
        locked=true;*res=sink->OnLockGranted(flags&TS_LF_READWRITE);locked=false;return S_OK;
    }
    METHOD GetStatus(TS_STATUS*s) override{*s={};return S_OK;}
    METHOD QueryInsert(LONG start,LONG,ULONG n,LONG* x,LONG* y) override{*x=start;*y=start+n;return S_OK;}
    METHOD GetSelection(ULONG,ULONG,TS_SELECTION_ACP*s,ULONG* n) override{*n=1;*s={a,b,{TS_AE_END,FALSE}};return S_OK;}
    METHOD SetSelection(ULONG,const TS_SELECTION_ACP*s) override{a=s->acpStart;b=s->acpEnd;return S_OK;}
    METHOD GetText(LONG x,LONG y,WCHAR* out,ULONG max,ULONG* actual,TS_RUNINFO* run,ULONG nr,ULONG* rn,LONG* next) override{
        // Echo's surrounding-text reads are in READ locks. TSF can fetch a
        // text cache during a READWRITE insertion even with context disabled.
        if(out&&max){
            ++contextReads;
            if(readOnly)++readSessionTexts;
        }
        if(y<0)y=(LONG)value.size();
        if(x<0||x>y||y>(LONG)value.size())return TS_E_INVALIDPOS;
        ULONG n=max?std::min(max,(ULONG)(y-x)):(ULONG)(y-x);
        if(out&&max)value.copy(out,n,x);
        if(actual)*actual=max?n:0;
        if(run&&nr)*run={n,TS_RT_PLAIN};
        if(rn)*rn=(nr&&n)?1:0;
        if(next)*next=x+n;
        return S_OK;
    }
    METHOD SetText(DWORD,LONG x,LONG y,const WCHAR*s,ULONG n,TS_TEXTCHANGE* t) override{
        if(x<0||y<x||y>(LONG)value.size())return TS_E_INVALIDPOS;
        value.replace(x,y-x,s,n);
        if(t)*t={x,y,x+(LONG)n};
        a=b=x+n;
        SetWindowTextW(window,value.c_str());
        return S_OK;
    }
    METHOD GetFormattedText(LONG,LONG,IDataObject**) override{return E_NOTIMPL;}
    METHOD GetEmbedded(LONG,REFGUID,REFIID,IUnknown**) override{return E_NOTIMPL;}
    METHOD QueryInsertEmbedded(const GUID*,const FORMATETC*,BOOL* yes) override{*yes=FALSE;return S_OK;}
    METHOD InsertEmbedded(DWORD,LONG,LONG,IDataObject*,TS_TEXTCHANGE*) override{return E_NOTIMPL;}
    METHOD InsertTextAtSelection(DWORD flags,const WCHAR*s,ULONG n,LONG*x,LONG*y,TS_TEXTCHANGE*t) override{
        if(x)*x=a;
        if(y)*y=a+n;
        if(flags&TS_IAS_QUERYONLY)return S_OK;
        return SetText(0,a,b,s,n,t);
    }
    METHOD InsertEmbeddedAtSelection(DWORD,IDataObject*,LONG*,LONG*,TS_TEXTCHANGE*) override{return E_NOTIMPL;}
    METHOD RequestSupportedAttrs(DWORD,ULONG,const TS_ATTRID*) override{return S_OK;}
    METHOD RequestAttrsAtPosition(LONG,ULONG,const TS_ATTRID*,DWORD) override{return S_OK;}
    METHOD RequestAttrsTransitioningAtPosition(LONG,ULONG,const TS_ATTRID*,DWORD) override{return S_OK;}
    METHOD FindNextAttrTransition(LONG,LONG y,ULONG,const TS_ATTRID*,DWORD,LONG*x,BOOL*found,LONG*offset) override{*x=y;*found=FALSE;*offset=0;return S_OK;}
    METHOD RetrieveRequestedAttrs(ULONG,TS_ATTRVAL*,ULONG*n) override{*n=0;return S_OK;}
    METHOD GetEndACP(LONG* n) override{*n=(LONG)value.size();return S_OK;}
    METHOD GetActiveView(TsViewCookie*v) override{*v=1;return S_OK;}
    METHOD GetACPFromPoint(TsViewCookie,const POINT*,DWORD,LONG*) override{return E_NOTIMPL;}
    METHOD GetTextExt(TsViewCookie,LONG,LONG,RECT*r,BOOL*b_) override{*r=caret;*b_=FALSE;return S_OK;}
    METHOD GetScreenExt(TsViewCookie,RECT*r) override{*r={0,0,500,500};return S_OK;}
    METHOD GetWnd(TsViewCookie,HWND*h) override{*h=window;return S_OK;}
};

#include "smoke_keys.inc"
static void pump(DWORD ms){
    ULONGLONG start=GetTickCount64();
    do{
        MSG msg{};
        while(PeekMessageW(&msg,nullptr,0,0,PM_REMOVE)){
            TranslateMessage(&msg);DispatchMessageW(&msg);
        }
        Sleep(4);
    }while(GetTickCount64()-start<ms);
}
#include "profile_test.h"
// Locate only the non-activating popup on this test application's own thread.
static BOOL CALLBACK findPopup(HWND h,LPARAM out){
    wchar_t cls[32]={};
    GetClassNameW(h,cls,32);
    auto style=GetWindowLongPtrW(h,GWL_EXSTYLE);
    if(IsWindowVisible(h) && !_wcsicmp(cls,L"Static") && (style&WS_EX_NOACTIVATE) && (style&WS_EX_TOPMOST)){
        *reinterpret_cast<HWND*>(out)=h;
        return FALSE;
    }
    return TRUE;
}
static bool chooseWithMouse(bool tail){
    HWND hwnd=nullptr;
    EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&hwnd));
    if(!hwnd)return false;
    RECT area{};
    GetClientRect(hwnd,&area);
    auto dp=[&](int n){return MulDiv(n,GetDpiForWindow(hwnd),96);};
    int x=dp(tail?211:34),y=tail?area.bottom-dp(18):dp(46);
    if(x>=area.right || y>=area.bottom)return false;
    SendMessageW(hwnd,WM_LBUTTONDOWN,MK_LBUTTON,MAKELPARAM(x,y));
    pump(60);
    return true;
}
int main(int argc,char**){
    setvbuf(stdout,nullptr,_IONBF,0);
    SetConsoleOutputCP(CP_UTF8);
    const bool offline=argc>1;
    CHECK(CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED));
    Channel channel;
    bool cold=false;
#ifndef ECHO_LIVE
    cold=!!GetEnvironmentVariableW(L"ECHO_COLD_REPLAY",nullptr,0);
#endif
#if defined(ECHO_SPACE_DIAGNOSTICS) && defined(ECHO_SOLO_SMOKE)
    const bool auditSpace=!!GetEnvironmentVariableW(L"ECHO_AUDIT_SPACE",nullptr,0);
    cold=cold||auditSpace;
#endif
    if(!offline&&!cold){
        REQUIRE(channel.connect());channel.refreshPolicy();
        REQUIRE(channel.basic==!!GetEnvironmentVariableW(L"ECHO_BASIC_TEST",nullptr,0));
        REQUIRE(channel.send(L"wojt",L""));
        for(int i=0;channel.waiting&&i<500;i++){Sleep(10);channel.poll();}
        REQUIRE(!channel.waiting&&channel.words.size()&&channel.words.front()==L"我今天");
        printf("broker OK\n");
        channel.disconnect();
    }
#ifdef ECHO_LIVE
    ComPtr<ITfInputProcessorProfileMgr> profiles;
    CHECK(CoCreateInstance(CLSID_TF_InputProcessorProfiles,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&profiles)));
    TF_INPUTPROCESSORPROFILE profile{};
    CHECK(profiles->GetProfile(TF_PROFILETYPE_INPUTPROCESSOR,Chinese,EchoClass,EchoProfile,nullptr,&profile));
    printf("installed profile flags %lx\n",profile.dwFlags);
    REQUIRE(profile.dwFlags & TF_IPP_FLAG_ENABLED);
#else
    auto dll=LoadLibraryW(L"EchoTIP.dll");
    REQUIRE(dll);
    auto get=reinterpret_cast<decltype(&DllGetClassObject)>(GetProcAddress(dll,"DllGetClassObject"));
    auto unload=reinterpret_cast<decltype(&DllCanUnloadNow)>(GetProcAddress(dll,"DllCanUnloadNow"));
    REQUIRE(get&&unload);
    ComPtr<IClassFactory> factory;
    CHECK(get(EchoClass,IID_PPV_ARGS(&factory)));
    ComPtr<ITfTextInputProcessor> tip;
    CHECK(factory->CreateInstance(nullptr,IID_PPV_ARGS(&tip)));
    ComPtr<ITfKeyEventSink> keys;
    CHECK(tip.As(&keys));
#endif
    ComPtr<ITfThreadMgrEx> tm;
    CHECK(CoCreateInstance(CLSID_TF_ThreadMgr,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&tm)));
    TfClientId tid=0;
#ifdef ECHO_LIVE
    CHECK(tm->ActivateEx(&tid,0));
    TF_INPUTPROCESSORPROFILE previous{};
    HRESULT prev=profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&previous);
    CHECK(activateForTest(profiles.Get(),previous));
    CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&profile));
    printf("active %08lx, previous %08lx\n",profile.clsid.Data1,previous.clsid.Data1);
    REQUIRE(profile.clsid==EchoClass);
#else
    CHECK(tm->ActivateEx(&tid,TF_TMAE_NOACTIVATETIP));
#endif
    printf("tsf active %lu\n",tid);
    ComPtr<ITfDocumentMgr> doc;
    CHECK(tm->CreateDocumentMgr(&doc));
    ComPtr<Store> store;store.Attach(new Store);
    store->window=CreateWindowExW(WS_EX_APPWINDOW,L"EDIT",L"",WS_POPUP|WS_CAPTION|ES_MULTILINE,0,0,500,500,nullptr,nullptr,GetModuleHandleW(nullptr),nullptr);
    REQUIRE(store->window);
    ComPtr<ITfContext> ctx;
    TfEditCookie cookie{};
    CHECK(doc->CreateContext(tid,0,store.Get(),&ctx,&cookie));
    CHECK(doc->Push(ctx.Get()));
#ifdef ECHO_LIVE
    ShowWindow(store->window,SW_SHOWNORMAL);
    // TSF forwards keys only in the foreground. Wait for normal activation.
    for(int i=0;i<120 && GetForegroundWindow()!=store->window;++i)pump(50);
    REQUIRE(GetForegroundWindow()==store->window);
    SetFocus(store->window);
    pump(60);
#endif
    CHECK(tm->SetFocus(doc.Get()));
#ifdef ECHO_LIVE
    pump(100);
    ComPtr<ITfKeystrokeMgr> keys;
    CHECK(tm.As(&keys));
    CLSID fg{};
    CHECK(keys->GetForeground(&fg));
    printf("key service: %08lx\n",fg.Data1);
    REQUIRE(fg==EchoClass);
    HMODULE installed=GetModuleHandleW(L"EchoTIP.dll");
    REQUIRE(installed);
    wchar_t loaded[MAX_PATH]={};
    REQUIRE(GetModuleFileNameW(installed,loaded,MAX_PATH));
    REQUIRE(wcsstr(loaded,L"\\EchoIME\\0.9.0\\")!=nullptr);
    auto key=[&](WPARAM k){
        // Normalize only this test thread. Do not toggle the physical Caps Lock.
        BYTE localKeys[256]={}; SetKeyboardState(localKeys);
        BOOL eat=FALSE,up=FALSE;
        LPARAM scan=(MapVirtualKeyW(DWORD(k),MAPVK_VK_TO_VSC)<<16)|1;
        HRESULT hr=keys->TestKeyDown(k,scan,&eat);
        if(eat){hr=keys->KeyDown(k,scan,&eat); if(!eat)printf("key refused %Ix hr=%lx\n",k,hr);}
        scan|=0xC0000000UL;
        keys->TestKeyUp(k,scan,&up);
        if(up)keys->KeyUp(k,scan,&up);
        if(FAILED(hr))printf("key %Ix: %lx\n",k,hr);
        return !!eat;
    };
#else
    ComPtr<ITfClientId> clients;
    CHECK(tm.As(&clients));
    TfClientId tipId=0;
    CHECK(clients->GetClientId(EchoClass,&tipId));
    printf("service id %lu\n",tipId);
    LocalKeys dispatch; dispatch.actual=tm.Get(); CHECK(tip->Activate(&dispatch,tipId)); REQUIRE(dispatch.attached.Get()==keys.Get());
    // The synthetic sink is called directly. Verify thread-local modifiers
    // before dispatch; never repeat a tested or committed key.
    unsigned staleState=0;
#ifdef ECHO_SPACE_DIAGNOSTICS
    const bool fixedKeys=!!GetEnvironmentVariableW(L"ECHO_TEST_MODIFIER",nullptr,0);
    if(fixedKeys)printf("TEST synthetic modifiers only\n");
#else
    constexpr bool fixedKeys=false;
#endif
    auto neutral=[&](){
        if(fixedKeys)return true;
        BYTE state[256]={};
        for(int attempt=0;attempt<4;attempt++){
            if(!SetKeyboardState(state))return false;
            if(!((GetKeyState(VK_CONTROL)|GetKeyState(VK_MENU)|GetKeyState(VK_SHIFT)|
                  GetKeyState(VK_LWIN)|GetKeyState(VK_RWIN))&0x8000)
               && !(GetKeyState(VK_CAPITAL)&1))return true;
            ++staleState;
        }
        printf("TEST keyboard state not neutral\n");
        return false;
    };
    auto key=[&](WPARAM k){
        if(!neutral())return false;
        BOOL eat=FALSE;
        // Only synthetic dispatch. Never log entered text or the actual letter.
        auto refused=[&](const char* phase,HRESULT hr){
            const char* kind=k==VK_SPACE?"space":(k>='1'&&k<='6')?"digit":
                (k>='A'&&k<='Z')?"letter":k==VK_TAB?"tab":"other";
            if(!offline)printf("TEST non-consumed phase=%s kind=%s hr=%lx lock=%d reads=%d corrections=%u\n",
                phase,kind,hr,store->locked,store->contextReads,staleState);
        };
        HRESULT hr=keys->OnTestKeyDown(ctx.Get(),k,0,&eat);
        if(FAILED(hr)||!eat){
            refused("test",hr);
            return false;
        }
        if(!neutral())return false;
        hr=keys->OnKeyDown(ctx.Get(),k,0,&eat);
        if(FAILED(hr)||!eat)refused("down",hr);
        if(FAILED(hr))return false;
        BOOL up=FALSE;
        keys->OnTestKeyUp(ctx.Get(),k,0,&up);
        if(up)keys->OnKeyUp(ctx.Get(),k,0,&up);
        return !!eat;
    };
#endif
    auto clearContext=[&](){
#ifdef ECHO_LIVE
        tm->SetFocus(nullptr);
        tm->SetFocus(doc.Get());
#else
        keys->OnSetFocus(FALSE);
#endif
        pump(65);
    };
    auto type=[&](const char* raw){
        for(auto p=raw;*p;p++)if(!key(*p))return false;
        pump(360);return true;
    };
#ifndef ECHO_LIVE
    if(!offline&&GetEnvironmentVariableW(L"ECHO_FIRST_FOCUS",nullptr,0)){
#include "focus_keys.inc"
    }else
#endif
    if(offline){
        REQUIRE(!key('W'));
        REQUIRE(!key(VK_SPACE));
        printf("offline passthrough OK\n");
    }else{
#ifndef ECHO_LIVE
#if defined(ECHO_SPACE_DIAGNOSTICS) && defined(ECHO_SOLO_SMOKE)
        if(GetEnvironmentVariableW(L"ECHO_ACTOR_TABS",nullptr,0)){
            const bool early=!!GetEnvironmentVariableW(L"ECHO_EARLY_ACTOR_TAB",nullptr,0);
            store->value=L"阿澈：";
            store->a=store->b=LONG(store->value.size());
            REQUIRE(type("DENGYIXIA"));
            if(!early)pump(1650);
            REQUIRE(store->value==L"阿澈：");
            REQUIRE(key(VK_TAB)&&store->value==L"阿澈：等一下");
            const auto first=store->value;
            if(early){
                pump(1650);
                REQUIRE(store->value==first);
                printf("ACTOR delayed second Tab\n");
            }
            REQUIRE(key(VK_TAB)&&store->value.size()>first.size());
            REQUIRE(store->value.substr(0,first.size())==first);
            printf("ACTOR suffix");
            for(auto ch:store->value.substr(first.size()))printf(" %04x",unsigned(ch));
            printf("\n");
            REQUIRE(!key(VK_TAB));
            clearContext();
            if(early&&GetEnvironmentVariableW(L"ECHO_ACTOR_CANCEL",nullptr,0)){
                REQUIRE(store->sink);
                for(int change=0;change<4;++change){
                    // The previous round may have inserted a long suffix. Tell
                    // TSF about this external replacement before the next read.
                    const auto oldEnd=LONG(store->value.size());
                    store->value=L"阿澈：";store->a=store->b=LONG(store->value.size());
                    TS_TEXTCHANGE replacement={0,oldEnd,store->b};
                    CHECK(store->sink->OnTextChange(0,&replacement));
                    CHECK(store->sink->OnSelectionChange());
                    REQUIRE(type("DENGYIXIA")&&key(VK_TAB)&&store->value==first);
                    if(change==0){
                        store->a=store->b=0;
                        CHECK(store->sink->OnSelectionChange());
                    }else if(change==1){
                        store->value[0]=L'新';
                        TS_TEXTCHANGE delta={0,1,1};
                        CHECK(store->sink->OnTextChange(0,&delta));
                    }else if(change==2){
                        CHECK(keys->OnSetFocus(FALSE));
                    }else{
                        REQUIRE(key(VK_ESCAPE));
                    }
                    const auto changed=store->value;
                    pump(1150);
                    REQUIRE(!key(VK_TAB)&&store->value==changed);
                    clearContext();
                }
                printf("ACTOR cancelled by selection, text, focus and Escape\n");
            }
        }else if(auditSpace){
            wchar_t delay[8]={};
            REQUIRE(GetEnvironmentVariableW(L"ECHO_AUDIT_SPACE",delay,8)<8);
            const auto ms=wcstoul(delay,nullptr,10);
            REQUIRE(ms==0||ms==90||ms==500);
            const wstring prefix=L"我们周末去看";
            store->value=prefix;
            store->a=store->b=LONG(prefix.size());
            wchar_t lag[8]={};
            const auto nLag=GetEnvironmentVariableW(L"ECHO_TRACE_DY",lag,8);
            LARGE_INTEGER first{},last{},pick{};
            if(nLag){
                REQUIRE(nLag<8);
                const auto startDelay=wcstoul(lag,nullptr,10);
                REQUIRE(startDelay<=500);
                printf("DY READY\n");
                REQUIRE(getchar()=='\n');
                if(startDelay)Sleep(startDelay);
                QueryPerformanceCounter(&first);
            }
            REQUIRE(key('D')&&key('Y'));
            if(nLag)QueryPerformanceCounter(&last);
            if(ms)pump(ms);
            if(nLag)QueryPerformanceCounter(&pick);
            const auto startSpace=std::chrono::steady_clock::now();
            REQUIRE(key(VK_SPACE));
            const auto spaceUs=std::chrono::duration_cast<std::chrono::microseconds>(
                std::chrono::steady_clock::now()-startSpace).count();
            if(nLag)printf("DY CLOCK %lld %lld %lld\n",first.QuadPart,last.QuadPart,pick.QuadPart);
            const auto initial=store->value;
            pump(650);
            REQUIRE(initial==store->value);
            const bool retry=initial==prefix;
            if(retry)REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==prefix+L"打印"||store->value==prefix+L"电影");
            printf("AUDIT ms=%lu retry=%d ranked=%d us=%lld\n",ms,retry,store->value==prefix+L"电影",spaceUs);
        }else
#endif
        if(cold){
            // No preflight input. The model worker is blocked by the test.
            REQUIRE(type("WOJT")&&key(VK_SPACE));
            REQUIRE(store->value==L"我今天");
            clearContext();
            REQUIRE(type("NIJT")&&key('1'));
            REQUIRE(store->value==L"我今天你今天");
            clearContext();
            REQUIRE(type("WOZT")&&chooseWithMouse(false));
            REQUIRE(store->value==L"我今天你今天我昨天");
            clearContext();
            printf("PASS provisional Space, digit and mouse\n");
        }else
        if(GetEnvironmentVariableW(L"ECHO_RECONNECT_REPLAY",nullptr,0)){
            auto step=[](const char* name){
                printf("STEP %s\n",name);
                return getchar()=='\n';
            };
            auto visible=[](){
                HWND panel=nullptr;
                EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                return panel!=nullptr;
            };
            REQUIRE(type("LINXIYAO")&&visible());
            REQUIRE(step("crash-click"));
            REQUIRE(chooseWithMouse(false));
            REQUIRE(store->value.empty()&&!visible());
            REQUIRE(!key(VK_SPACE)&&!key('W'));
            REQUIRE(step("restart"));
            REQUIRE(type("LINXIYAO")&&chooseWithMouse(false));
            REQUIRE(store->value==L"林熙遥");
            clearContext();
            REQUIRE(type("SHI")&&visible());
            REQUIRE(step("crash-timer"));
            pump(200);
            REQUIRE(!visible()&&!key(VK_TAB)&&!key('S'));
            REQUIRE(step("recover"));
            for(auto mode:{"private","exclude"}){
                const auto prior=store->value;
                REQUIRE(type("LINXIYAO")&&visible());
                REQUIRE(step(mode));
                if(mode[0]=='p')pump(150);
                else REQUIRE(chooseWithMouse(false));
                REQUIRE(!visible()&&!key(VK_SPACE)&&!key(VK_TAB));
                REQUIRE(store->value==prior);
                int reads=store->contextReads;
                int texts=store->readSessionTexts;
                REQUIRE(type("LINXIYAO")&&store->contextReads==reads);
                REQUIRE(key(VK_SPACE));
                pump(120);
                REQUIRE(store->value.size()>prior.size()&&store->value.substr(prior.size())!=L"林熙遥");
                REQUIRE(store->readSessionTexts==texts&&!visible());
                auto end=store->value.size();
                reads=store->contextReads;
                REQUIRE(step("normal"));
                REQUIRE(type("LINXIYAO")&&key(VK_SPACE));
                REQUIRE(store->value.substr(end)==L"林熙遥");
                REQUIRE(store->contextReads>reads);
                clearContext();
            }
            printf("PASS disconnect, reconnect and live privacy changes\n");
        }else
        if(GetEnvironmentVariableW(L"ECHO_WAKE_REPLAY",nullptr,0)){
            for(int mode=0;mode<2;++mode){
                REQUIRE(key('S')&&key('H')&&key('U'));
                // Stall this test thread only. Leave the final reply queued.
                Sleep(3750);
                if(mode==0)pump(140);
                BOOL eat=TRUE;
                CHECK(keys->OnTestKeyDown(ctx.Get(),VK_SPACE,0,&eat));
                REQUIRE(!eat);
                pump(120);
                HWND panel=nullptr;
                EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                REQUIRE(!panel&&store->value.empty());
            }
            REQUIRE(type("WOJT"));
            Sleep(3750); // A completed choice must survive a deliberate pause.
            REQUIRE(key(VK_SPACE)&&store->value==L"我今天");
            clearContext();
            REQUIRE(type("SHI")&&key('2'));
            const auto committed=store->value;
            REQUIRE(committed.size()>3);
            BOOL pending=FALSE;
            CHECK(keys->OnTestKeyDown(ctx.Get(),VK_ESCAPE,0,&pending));
            REQUIRE(pending);
            Sleep(3750);
            pump(120);
            BOOL tab=TRUE;
            CHECK(keys->OnTestKeyDown(ctx.Get(),VK_TAB,0,&tab));
            REQUIRE(!tab&&store->value==committed);
            clearContext();
            printf("PASS stale continuation, paused timer, key before timer and completed choice\n");
        }else
        if(GetEnvironmentVariableW(L"ECHO_SPACE_STRESS",nullptr,0)){
            const bool basic=!!GetEnvironmentVariableW(L"ECHO_BASIC_TEST",nullptr,0);
#ifdef ECHO_SPACE_DIAGNOSTICS
            // Prove the sensors report deliberate refusals. Synthetic thread state only.
            auto expectBlock=[&](int modifier){
                BYTE state[256]={};
                if(modifier)state[modifier]=0x80;
                if(fixedKeys){
                    if(!SetEnvironmentVariableW(L"ECHO_TEST_MODIFIER",
                        modifier==VK_CONTROL?L"C":modifier==VK_SHIFT?L"S":L"N"))return false;
                }else if(!modifier){
                    if(!neutral())return false;
                }else if(!SetKeyboardState(state)||!(GetKeyState(modifier)&0x8000))return false;
                BOOL eat=FALSE;
                HRESULT hr=keys->OnTestKeyDown(ctx.Get(),VK_SPACE,0,&eat);
                if(fixedKeys)return SetEnvironmentVariableW(L"ECHO_TEST_MODIFIER",L"N")&&SUCCEEDED(hr)&&!eat;
                ZeroMemory(state,sizeof state);
                return SetKeyboardState(state)&&SUCCEEDED(hr)&&!eat;
            };
            printf("BEGIN simulated refusals\n");
            REQUIRE(key('W'));REQUIRE(expectBlock(VK_CONTROL));
            REQUIRE(key('W'));REQUIRE(expectBlock(VK_SHIFT));
            REQUIRE(key('W'));clearContext();REQUIRE(expectBlock(0));
            // Password protection is checked separately at the end of the test.
            clearContext();
            printf("END simulated refusals\n");
#endif
            // A sentence boundary keeps the independent model from reading
            // the fixture label as the beginning of a sentence.
#ifdef ECHO_SOLO_SMOKE
            const wstring prefix=L"示例。";
#else
            const wstring prefix=L"示例";
#endif
            const DWORD pause[]={35,90,35,360,35};
#ifdef ECHO_SPACE_DIAGNOSTICS
            const bool immediate=!!GetEnvironmentVariableW(L"ECHO_IMMEDIATE_SPACE",nullptr,0);
            if(immediate)printf("TEST immediate space\n");
#else
            constexpr bool immediate=false;
#endif
            int refused=0,missing=0,wrong=0;
            for(int i=0;i<100;++i){
                if(i%10==0)clearContext();
                store->value=prefix;store->a=store->b=LONG(prefix.size());
                const char *py=i%2?"LINXIYAO":"WOJT";
                for(auto p=py;*p;++p){
                    REQUIRE(key(*p));
                    if(!immediate&&i%5==0&&p[1])pump(35);
                }
                if(!immediate)pump(pause[i%5]);
                if(!key(VK_SPACE)){++refused;printf("refused round %d\n",i);clearContext();}
                else if(store->value==prefix){++missing;printf("no insertion round %d\n",i);clearContext();}
                else if((i%2==0 && store->value!=prefix+L"我今天") ||
                        (i%2 && !basic && store->value!=prefix+L"林熙遥") ||
                        (i%2 && basic && store->value.find(L"林熙遥")!=wstring::npos)){
                    ++wrong;printf("wrong insertion round %d\n",i);
                }
            }
            pump(120);
            printf("SPACE total=100 refused=%d missing=%d wrong=%d readLocks=%d\n",refused,missing,wrong,store->readSessionTexts);
            printf("TEST modifier corrections=%u\n",staleState);
            REQUIRE(!refused&&!missing&&!wrong);
            REQUIRE(basic?store->readSessionTexts==0:store->readSessionTexts>0);
        }else
#endif
#ifdef ECHO_SOLO_SMOKE
#ifdef ECHO_SPACE_DIAGNOSTICS
        if(GetEnvironmentVariableW(L"ECHO_MODEL_PAGES",nullptr,0)){
            auto advance=[&](int count){
                for(int p=0;p<count;++p) if(!key(VK_RIGHT))return false;
                return true;
            };
            auto reset=[&](){
                clearContext();
                store->value.clear();store->a=store->b=0;
            };
            reset();
            REQUIRE(type("NBC"));
            if(GetEnvironmentVariableW(L"ECHO_BASIC_TEST",nullptr,0)){
                REQUIRE(key(VK_SPACE)&&store->value==L"南北朝");
                printf("Private dictionary only OK\n");
            }else{
                REQUIRE(advance(3)&&key('2')&&store->value==L"你保存");
                reset();
                REQUIRE(key('N')&&key('B')&&key('C'));
                pump(100);
                REQUIRE(key(VK_BACK)&&key('Z'));
                pump(450);
                REQUIRE(advance(3)&&key('3')&&store->value==L"你帮助");
                pump(150);
                REQUIRE(store->value==L"你帮助");
                reset();
                REQUIRE(type("YU")&&advance(5)&&key('2')&&store->value==L"予");
                reset();
                REQUIRE(type("NBC")&&advance(3)&&key(VK_ESCAPE));
                pump(150);
                REQUIRE(store->value.empty());
                printf("Model page four, replacement, page six and cancel OK\n");
            }
            REQUIRE(store->readSessionTexts==0);
        }else
        if(GetEnvironmentVariableW(L"ECHO_FOURTH_PAGE",nullptr,0)){
            const wchar_t* expected[]={L"你保存",L"你补充",L"你报错",L"你编程"};
            for(int step=0;step<6;++step){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(type("NBC"));
                HWND panel=nullptr;
                EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                REQUIRE(panel);
                auto page=[&](){
                    wchar_t label[32]={};
                    GetWindowTextW(panel,label,32);
                    return _wtoi(label);
                };
                REQUIRE(page()==1);
                for(int p=2;p<=4;++p) REQUIRE(key(VK_RIGHT)&&page()==p);
                REQUIRE(key(VK_RIGHT)&&page()==4);
                REQUIRE(key(VK_LEFT)&&page()==3);
                REQUIRE(key(VK_RIGHT)&&page()==4);
                if(step==5) REQUIRE(key(VK_ESCAPE));
                else REQUIRE(key(step==4?VK_SPACE:'1'+step));
                pump(100);
                REQUIRE(store->value==(step==5?L"":expected[step%4]));
            }
            REQUIRE(store->readSessionTexts==0);
            printf("Fourth page 19-22, bounds, Space and Escape OK\n");
        }else
        if(GetEnvironmentVariableW(L"ECHO_EDIT_REPLAY",nullptr,0)){
            auto visible=[](){
                HWND panel=nullptr;
                EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                return panel!=nullptr;
            };
            ComPtr<ITfDocumentMgr> other;
            CHECK(tm->CreateDocumentMgr(&other));
            ComPtr<Store> second;second.Attach(new Store);
            second->window=store->window;
            ComPtr<ITfContext> alternate;
            TfEditCookie secondCookie{};
            CHECK(other->CreateContext(tid,0,second.Get(),&alternate,&secondCookie));
            CHECK(other->Push(alternate.Get()));
            int failures=0;
            for(int mode=0;mode<3;mode++){
                for(int change=0;change<5;change++){
                    clearContext();
                    store->value=L"原。";store->a=store->b=2;
                    REQUIRE(key('S')&&key('H')&&key('U'));
                    pump(mode?380:100);
                    REQUIRE(visible());
                    if(mode){
                        REQUIRE(key(VK_SPACE)&&store->value==L"原。书");
                        if(mode==2){pump(400);REQUIRE(visible());}
                    }
                    if(change==0){
                        store->a=store->b=0;
                        CHECK(store->sink->OnSelectionChange());
                    }else if(change==1){
                        store->value[0]=L'新';
                        TS_TEXTCHANGE delta={0,1,1};
                        CHECK(store->sink->OnTextChange(0,&delta));
                    }else if(change==2){
                        CHECK(keys->OnSetFocus(FALSE));
                    }else if(change==3){
                        CHECK(tm->SetFocus(other.Get()));
                        ComPtr<ITfDocumentMgr> active;
                        CHECK(tm->GetFocus(&active));
                        REQUIRE(active.Get()==other.Get());
                        // A coarse clock and Sleep(4) can exit without dispatching
                        // the final pending timer. Measure actual focus time.
                        const auto start=std::chrono::steady_clock::now();
                        int timers=0;
                        for(;;){
                            MSG msg{};
                            while(PeekMessageW(&msg,nullptr,0,0,PM_REMOVE)){
                                if(msg.message==WM_TIMER&&msg.wParam==11)++timers;
                                TranslateMessage(&msg);DispatchMessageW(&msg);
                            }
                            if(std::chrono::steady_clock::now()-start>=std::chrono::milliseconds(45))break;
                            MsgWaitForMultipleObjectsEx(0,nullptr,2,QS_ALLINPUT,MWMO_INPUTAVAILABLE);
                        }
                        printf("FOCUS mode=%d timers=%d\n",mode,timers);
                        CHECK(tm->SetFocus(doc.Get()));
                        active.Reset();
                        CHECK(tm->GetFocus(&active));
                        REQUIRE(active.Get()==doc.Get());
                    }else{
                        // A layout-only notification must leave the suggestion usable.
                        CHECK(store->sink->OnLayoutChange(TS_LC_CHANGE,1));
                    }
                    const auto value=store->value;
                    const int reads=store->readSessionTexts;
                    pump(480);
                    REQUIRE(store->readSessionTexts==reads);
                    const bool shown=visible();
                    const bool consumed=key(mode?VK_TAB:'1');
                    const bool ok=change==4?
                        shown&&consumed&&store->value==value+(mode?L"架":L"书"):
                        !shown&&!consumed&&store->value==value;
                    printf("STALE mode=%d change=%d visible=%d consumed=%d ok=%d\n",
                        mode,change,shown,consumed,ok);
                    if(!ok)++failures;
                }
            }
            CHECK(other->Pop(TF_POPF_ALL));
            // Start a fresh composition before the old ranking reaches the client.
            clearContext();
            store->value=L"原。";store->a=store->b=2;
            REQUIRE(key('S')&&key('H')&&key('U'));
            pump(100);
            REQUIRE(visible());
            store->value[0]=L'新';
            TS_TEXTCHANGE delta={0,1,1};
            CHECK(store->sink->OnTextChange(0,&delta));
            REQUIRE(!visible());
            REQUIRE(key('S')&&key('H')&&key('U'));
            pump(650);
            REQUIRE(visible()&&key('2')&&store->value==L"新。树");
            pump(350);
            REQUIRE(store->value==L"新。树");
            clearContext();
            printf("STALE fresh composition OK\n");
            REQUIRE(!failures);
        }else if(GetEnvironmentVariableW(L"ECHO_TAIL_REPLAY",nullptr,0)){
            int failures=0;
            for(int step=0;step<6;++step){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(type("SHU"));
                HWND panel=nullptr;
                EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                REQUIRE(panel);
                auto clickPart=[&](int count){
                    const auto point=SendMessageW(panel,WM_APP+53,0,-count);
                    if(!point)return false;
                    SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,point);
                    return true;
                };
                if(step>=4){
                    auto old=SendMessageW(panel,WM_APP+53,0,-2);
                    REQUIRE(old);
                    if(step==4)REQUIRE(key(VK_ESCAPE));
                    else Sleep(400);
                    SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,old);
                    pump(150);
                    REQUIRE(store->value.empty()&&!key(VK_TAB));
                    printf("TAIL cancelled=%d OK\n",step);
                    continue;
                }
                if(step==0||step==1){
                    REQUIRE(key(VK_TAB)&&store->value==L"书");
                    REQUIRE(key(VK_TAB)&&store->value==L"书架");
                    pump(60);
                    REQUIRE(step==0?key(VK_TAB):clickPart(1));
                }else if(step==2){
                    REQUIRE(clickPart(2)&&store->value==L"书架");
                    REQUIRE(key(VK_TAB));
                }else REQUIRE(clickPart(3));
                REQUIRE(store->value==L"书架上");
                pump(450);
                bool ok=key(VK_TAB)&&store->value==L"书架上面";
                printf("TAIL step=%d next=%d\n",step,ok);
                if(!ok)++failures;
            }
            REQUIRE(!failures);
        }else if(GetEnvironmentVariableW(L"ECHO_FIRST_REPLAY",nullptr,0)){
            int failures=0;
            if(GetEnvironmentVariableW(L"ECHO_PENDING_PAGES",nullptr,0)){
                for(int step=0;step<9;++step){
                    clearContext();
                    store->value.clear();store->a=store->b=0;
                    REQUIRE(key('S')&&key('H')&&key('U'));
                    pump(105);
                    REQUIRE(key(VK_RIGHT)&&key(VK_RIGHT));
                    pump(24);
                    HWND panel=nullptr;
                    EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                    REQUIRE(panel);
                    wchar_t label[32]={};GetWindowTextW(panel,label,32);
                    const bool pending=_wtoi(label)==3 && !SendMessageW(panel,WM_APP+53,0,7);
                    bool ok=false;
                    if(step==4){
                        auto back=SendMessageW(panel,WM_APP+53,0,-100);
                        if(back)SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,back);
                        ok=back&&key('2')&&store->value==L"舒";
                    }else if(step==5||step==6){
                        if(step==5)SendMessageW(panel,WM_MOUSEWHEEL,MAKEWPARAM(0,WHEEL_DELTA),0);
                        else REQUIRE(key(VK_LEFT));
                        pump(20);
                        ok=key(VK_SPACE)&&store->value==L"叔";
                    }else if(step==7){
                        ok=key(VK_ESCAPE);
                    }else{
                        Sleep(350);
                        if(step==2)SendMessageW(panel,WM_TIMER,11,0);
                        const WPARAM pick=step==0?VK_SPACE:step==2?VK_TAB:'2';
                        const bool handled=key(pick);
                        if(step==8)ok=!handled&&store->value.empty();
                        else if(step==3)ok=handled&&store->value==L"束";
                        else{
                            ok=handled&&store->value.empty();
                            pump(90);
                            ok=ok&&store->value.empty()&&key(pick)&&store->value==(step==1?L"舒":L"叔");
                        }
                    }
                    const auto result=store->value;
                    pump(360);
                    ok=ok&&result==store->value&&(step<7||result.empty());
                    printf("PAGE step=%d pending=%d selection=%d\n",step,pending,ok);
                    if(!ok||!pending)++failures;
                }
            }else
            for(int step=0;step<5;step++){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(key('S')&&key('H')&&key('U'));
                if(GetEnvironmentVariableW(L"ECHO_FIRST_MOUSE",nullptr,0)){
                    pump(step?95:500);
                    HWND panel=nullptr;
                    EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                    REQUIRE(panel);
                    const bool second=step==1||step==3;
                    if(second){
                        auto arrow=SendMessageW(panel,WM_APP+53,0,-101);
                        REQUIRE(arrow);
                        SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,arrow);
                        pump(30);
                        if(step==1){
                            SendMessageW(panel,WM_MOUSEWHEEL,MAKEWPARAM(0,WHEEL_DELTA),0);
                            auto next=SendMessageW(panel,WM_APP+53,0,-101);
                            REQUIRE(next);
                            SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,next);
                        }
                    }
                    auto point=SendMessageW(panel,WM_APP+53,0,second?8:2);
                    REQUIRE(point);
                    if(step>=2){
                        Sleep(340);
                        if(step!=4)SendMessageW(panel,WM_TIMER,11,0);
                    }
                    SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,point);
                    const wstring expected=step==4?L"":second?L"舒":step==0?L"树":L"鼠";
                    bool ok=store->value==expected;
                    pump(350);
                    ok=ok&&store->value==expected;
                    printf("FIRST mouse step=%d ok=%d\n",step,ok);
                    if(!ok)++failures;
                    continue;
                }
                if(step)pump(95);
                if(step>=2)Sleep(340);
                if(step==3){
                    // Dispatch the pending result without servicing WM_PAINT.
                    HWND panel=nullptr;
                    EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                    REQUIRE(panel);
                    SendMessageW(panel,WM_TIMER,11,0);
                }
                const bool punct=GetEnvironmentVariableW(L"ECHO_FIRST_PUNCT",nullptr,0)!=0;
                const bool tabPick=GetEnvironmentVariableW(L"ECHO_FIRST_TAB",nullptr,0)!=0;
                const WPARAM pick=tabPick?VK_TAB:punct?VK_OEM_COMMA:GetEnvironmentVariableW(L"ECHO_FIRST_SPACE",nullptr,0)?VK_SPACE:'2';
                bool handled=key(pick);
                bool ok=true;
                if(!step){
                    ok=handled&&store->value.empty();
                    pump(480);
                    ok=ok&&store->value.empty()&&key(pick)&&store->value==(punct?L"树，":L"树");
                }else if(step<4){
                    ok=handled&&store->value==(punct?L"鼠，":L"鼠");
                }else{
                    // Policy reset drops the old candidate, but standalone marks still work.
                    ok=punct?(handled&&store->value==L"，"):(!handled&&store->value.empty());
                }
                const auto initial=store->value;
                pump(350);
                ok=ok&&initial==store->value;
                if(tabPick&&step==0)ok=ok&&key(VK_TAB)&&store->value==L"树林";
                printf("FIRST step=%d ok=%d\n",step,ok);
                if(!ok)++failures;
            }
            REQUIRE(!failures);
        }else if(GetEnvironmentVariableW(L"ECHO_ARROW_STRESS",nullptr,0)){
            printf("BEGIN arrow controls\n");
            REQUIRE(!key(VK_LEFT));
            REQUIRE(key('S'));
            BYTE state[256]={};state[VK_CONTROL]=0x80;
            REQUIRE(SetKeyboardState(state));
            BOOL eaten=FALSE;
            CHECK(keys->OnTestKeyDown(ctx.Get(),VK_RIGHT,0,&eaten));
            REQUIRE(!eaten && neutral());
            printf("END arrow controls\n");
            auto pageNumber=[](){
                HWND panel=nullptr;
                EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                wchar_t counter[32]={};
                if(panel)GetWindowTextW(panel,counter,32);
                return _wtoi(counter);
            };
            if(GetEnvironmentVariableW(L"ECHO_ARROW_IMMEDIATE",nullptr,0)){
                const bool slow=!!GetEnvironmentVariableW(L"ECHO_ARROW_DELAY",nullptr,0);
                const int rounds=slow?3:12;
                int correct=0,wrong=0,deferred=0,late=0;
                for(int round=0;round<rounds;++round){
                    for(auto raw:{"SHU","YU"}){
                        clearContext();
                        const bool first=raw[0]=='S';
                        const int target=first?2:6;
                        const wstring start=first?L"":L"舒";
                        const wstring expected=first?L"舒":L"舒予";
                        store->value=start;store->a=store->b=LONG(start.size());
                        for(auto p=raw;*p;++p)REQUIRE(key(*p));
                        for(int i=1;i<target;++i)REQUIRE(key(VK_RIGHT));
                        REQUIRE(key(first?'3':'2'));
                        const auto initial=store->value;
                        if(initial==expected)++correct;
                        else if(initial==start)++deferred;
                        else ++wrong;
                        pump(slow?500:220);
                        if(store->value!=initial)++late;
                        if(initial==start){
                            REQUIRE(pageNumber()==target);
                            REQUIRE(key(first?'3':'2'));
                            REQUIRE(store->value==expected);
                        }
                    }
                }
                printf("IMMEDIATE delayed=%d correct=%d deferred=%d wrong=%d late=%d\n",slow,correct,deferred,wrong,late);
                REQUIRE(!wrong&&!late);
                REQUIRE(slow?deferred==2*rounds:correct>0);
                if(slow)for(DWORD backlog:{0u,320u}){
                    clearContext();
                    store->value.clear();store->a=store->b=0;
                    REQUIRE(key('S')&&key('H')&&key('U')&&key(VK_RIGHT));
                    pump(90);REQUIRE(pageNumber()==2);
                    // Hold back WM_TIMER so the newer order is queued but unseen.
                    if(backlog)Sleep(backlog);
                    REQUIRE(key('3'));REQUIRE(store->value==L"书");
                    pump(400);REQUIRE(store->value==L"书");
                    printf("IMMEDIATE painted selection backlog=%lu OK\n",backlog);
                }
            }else if(GetEnvironmentVariableW(L"ECHO_ARROW_FAST",nullptr,0)){
                int failures=0;
                for(DWORD delay:{0u,8u,35u,90u}){
                    int refused=0,missed=0,wrong=0;
                    for(int round=0;round<8;++round){
                        clearContext();
                        store->value.clear();store->a=store->b=0;
                        for(auto raw:{"SHU","YU"}){
                            for(auto p=raw;*p;++p)REQUIRE(key(*p));
                            if(delay)pump(delay);
                            const bool first=raw[0]=='S';
                            const int target=first?2:6;
                            for(int i=1;i<target;++i)if(!key(VK_RIGHT))++refused;
                            pump(180);
                            if(pageNumber()!=target)++missed;
                            if(!key(first?'3':'2') || store->value!=(first?L"舒":L"舒予"))++wrong;
                        }
                    }
                    printf("FAST delay=%lu pairs=8 refused=%d missed=%d wrong=%d\n",delay,refused,missed,wrong);
                    failures+=refused+missed+wrong;
                }
                REQUIRE(!failures);
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(key('S')&&key('H')&&key('U'));
                REQUIRE(key(VK_RIGHT)&&key(VK_LEFT));
                pump(200);REQUIRE(pageNumber()==1);
                REQUIRE(key(VK_ESCAPE));
                REQUIRE(key('S')&&key('H')&&key(VK_RIGHT)&&key('U'));
                pump(200);REQUIRE(pageNumber()==1);
                REQUIRE(key(VK_ESCAPE));
                REQUIRE(key('Y')&&key('U')&&key(VK_RIGHT)&&key(VK_ESCAPE));
                pump(200);REQUIRE(pageNumber()==0&&store->value.empty());
                REQUIRE(type("SHU")&&pageNumber()==1);
                REQUIRE(key(VK_ESCAPE));
                printf("FAST reversal, spelling change and escape OK\n");
            }else{
                int rounds=0,arrows=0;
                auto turn=[&](int expected,WPARAM direction){
                    const int initial=pageNumber();
                    bool handled=key(direction);
                    const int actual=pageNumber();
                    if(!handled || actual!=expected){
                        printf("ARROW mismatch round=%d initial=%d target=%d actual=%d handled=%d\n",
                               rounds+1,initial,expected,actual,handled);
                        return false;
                    }
                    ++arrows;
                    return true;
                };
                for(;rounds<32;++rounds){
                    clearContext();
                    store->value.clear();store->a=store->b=0;
                    REQUIRE(type("SHU"));
                    REQUIRE(turn(2,VK_RIGHT));
                    REQUIRE(turn(1,VK_LEFT));
                    REQUIRE(turn(2,VK_RIGHT));
                    REQUIRE(key('3'));REQUIRE(store->value==L"舒");
                    REQUIRE(type("YU"));
                    for(int target=2;target<=6;++target)REQUIRE(turn(target,VK_RIGHT));
                    REQUIRE(turn(5,VK_LEFT));REQUIRE(turn(6,VK_RIGHT));
                    REQUIRE(key('2'));REQUIRE(store->value==L"舒予");
                }
                printf("ARROW rounds=%d verified=%d corrections=%u\n",rounds,arrows,staleState);
            }
            REQUIRE(store->readSessionTexts>0);
        }else
        if(GetEnvironmentVariableW(L"ECHO_RAPID_TEST",nullptr,0)){
            const DWORD delays[]={0,12,45,180};
            int errors=0;
            for(auto delay:delays){
                for(int mode=0;mode<3;mode++){
                    int refused=0,missing=0,wrong=0,recovered=0,early=0;
                    const char* py=mode==2?"WOXIANGHEBEIAFEI":"WOJT";
                    const wchar_t* expected=mode==2?L"我想喝杯咖啡":L"我今天";
                    WPARAM choice=mode==0?VK_SPACE:mode==1?'1':'2';
                    for(int i=0;i<10;i++){
                        clearContext();
                        store->value.clear();store->a=store->b=0;
                        for(auto p=py;*p;++p)REQUIRE(key(*p));
                        if(delay)pump(delay);
                        HWND panel=nullptr;
                        EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
                        REQUIRE(panel);
                        const auto painted=SendMessageW(panel,WM_APP+54,mode,0);
                        if(!key(choice)){++refused;continue;}
                        if(store->value.empty()){
                            ++missing;
                            pump(450);
                            REQUIRE(store->value.empty());
                            if(!key(choice))continue;
                            if(store->value==expected)++recovered;
                        }else if(painted==2 && store->value!=expected)++early;
                        else if(painted==2 || store->value!=expected)++wrong;
                    }
                    printf("RAPID mode=%d delay=%lu total=10 refused=%d empty=%d retryOK=%d paintedDifferent=%d wrong=%d\n",
                        mode,delay,refused,missing,recovered,early,wrong);
                    fflush(stdout);
                    errors+=refused+wrong+missing-recovered;
                }
            }
            REQUIRE(!errors);
        }else
        if(GetEnvironmentVariableW(L"ECHO_DIGIT_STRESS",nullptr,0)){
            // Negative control: the real sink must still pass Shift+2 through.
            REQUIRE(key('W'));
            BYTE shifted[256]={}; shifted[VK_SHIFT]=0x80;
            REQUIRE(SetKeyboardState(shifted));
            BOOL eaten=FALSE;
            CHECK(keys->OnTestKeyDown(ctx.Get(),'2',0,&eaten));
            REQUIRE(!eaten && store->value.empty());
            REQUIRE(neutral());
            printf("SHIFT+2 passthrough OK\n");
            int refused=0,empty=0,wrong=0;
            for(int i=0;i<48;i++){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(type("WOXIANGHEBEIAFEI"));
                if(!key('2'))++refused;
                else if(store->value.empty())++empty;
                else if(store->value!=L"我想喝杯咖啡")++wrong;
                if(i%12==11)printf("DIGIT total=%d refused=%d empty=%d wrong=%d\n",i+1,refused,empty,wrong);
            }
            printf("TEST modifier corrections=%u\n",staleState);
            REQUIRE(!refused&&!empty&&!wrong);
        }else
#endif
        if(GetEnvironmentVariableW(L"ECHO_POPUP_COST",nullptr,0)){
            using Clock=std::chrono::steady_clock;
            HANDLE process=GetCurrentProcess();
            auto cpu=[&](){
                FILETIME start,end,k,u;
                if(!GetProcessTimes(process,&start,&end,&k,&u))return -1.0;
                auto ms=[](FILETIME t){return ((ULONGLONG(t.dwHighDateTime)<<32)|t.dwLowDateTime)/10000.0;};
                return ms(k)+ms(u);
            };
            REQUIRE(key('S')&&key('H')&&key('U'));
            pump(180);
            HWND panel=nullptr;
            EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
            REQUIRE(panel);
            auto sample=[&](const char* state,int duration,const wchar_t* counter){
                auto valid=[&](){
                    if(!counter)return !IsWindowVisible(panel);
                    wchar_t label[32]={};GetWindowTextW(panel,label,32);
                    return IsWindowVisible(panel)&&!wcscmp(label,counter);
                };
                if(!valid())return false;
                printf("BEGIN %s\n",state);fflush(stdout);
                const int reads=store->readSessionTexts;
                int timers=0;
                ULONG64 cycles=0,endCycles=0;
                if(!QueryProcessCycleTime(process,&cycles))return false;
                const auto before=cpu();
                const auto start=Clock::now();
                const auto deadline=start+std::chrono::milliseconds(duration);
                for(;;){
                    MSG msg{};
                    while(PeekMessageW(&msg,nullptr,0,0,PM_REMOVE)){
                        if(msg.hwnd==panel&&msg.message==WM_TIMER&&msg.wParam==11)++timers;
                        TranslateMessage(&msg);DispatchMessageW(&msg);
                    }
                    auto left=std::chrono::duration_cast<std::chrono::milliseconds>(deadline-Clock::now()).count();
                    if(left<=0)break;
                    if(MsgWaitForMultipleObjectsEx(0,nullptr,DWORD(left),QS_ALLINPUT,MWMO_INPUTAVAILABLE)==WAIT_FAILED)return false;
                }
                const double elapsed=std::chrono::duration<double,std::milli>(Clock::now()-start).count();
                const double after=cpu();
                if(before<0||after<before||!QueryProcessCycleTime(process,&endCycles))return false;
                PROCESS_MEMORY_COUNTERS_EX mem{};
                if(!GetProcessMemoryInfo(process,reinterpret_cast<PROCESS_MEMORY_COUNTERS*>(&mem),sizeof(mem)))return false;
                printf("COST %s %.3f %.4f %llu %zu %zu %d %d\n",state,elapsed,after-before,
                    endCycles-cycles,mem.WorkingSetSize,mem.PrivateUsage,timers,store->readSessionTexts-reads);
                fflush(stdout);
                return valid()&&reads==store->readSessionTexts&&(counter||!timers);
            };
            REQUIRE(sample("waiting",1500,L"1 / 2"));
            pump(1050);
            REQUIRE(sample("shown",2500,L"1 / 3"));
            REQUIRE(key(VK_ESCAPE));
            pump(100);
            REQUIRE(sample("hidden",2000,nullptr));
            REQUIRE(store->value.empty());
        }else
        if(GetEnvironmentVariableW(L"ECHO_SOLO_FIELD",nullptr,0)){
            for(auto spelling:{"LM","LEIM","LEIMING"}){
                clearContext();
                store->value=L"姓名：";store->a=store->b=3;
                REQUIRE(type(spelling));REQUIRE(key(VK_SPACE));
                REQUIRE(store->value==L"姓名：雷鸣");
            }
            clearContext();
            store->value=L"备注：";store->a=store->b=3;
            REQUIRE(type("LM"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value.size()>3 && store->value!=L"备注：雷鸣");
            REQUIRE(store->readSessionTexts>0);
            printf("Solo field-only full, mixed, initials and ordinary text OK\n");
        }else if(GetEnvironmentVariableW(L"ECHO_SOLO_DEEP",nullptr,0)){
            for(int i=0;i<2;++i){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(type("SHU")); REQUIRE(key(VK_RIGHT)); REQUIRE(key('3'));
                REQUIRE(store->value==L"舒");
                REQUIRE(type("YU"));
                for(int page=0;page<5;page++) REQUIRE(key(VK_RIGHT));
                REQUIRE(key('2')); REQUIRE(store->value==L"舒予");
                // Two independent confirmations must be at least a second apart.
                pump(450);
            }
            for(auto spelling:{"SHUYU","SY","SHUY"}){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(type(spelling)); REQUIRE(key(VK_SPACE));
                REQUIRE(store->value==L"舒予");
            }
            printf("Solo page six, learned full, initial and mixed spelling OK\n");
        }else if(GetEnvironmentVariableW(L"ECHO_SOLO_EXPRESSIONS",nullptr,0)){
            for(int i=0;i<5;i++){
                clearContext();
                store->value.clear();store->a=store->b=0;
                if(i==0||i==4){
                    REQUIRE(type("XIEXIE")); REQUIRE(key(VK_TAB));
                    REQUIRE(store->value==L"谢谢"); REQUIRE(key(VK_TAB));
                    REQUIRE(store->value==(i==0?L"谢谢你":L"谢谢您"));
                }else{
                    REQUIRE(type("XIEXIENIN")); REQUIRE(key(VK_SPACE));
                    REQUIRE(store->value==L"谢谢您");
                }
                pump(80);
            }
            for(int i=0;i<8;++i){
                clearContext();
                store->value.clear();store->a=store->b=0;
                if(i==3||i==7){
                    REQUIRE(type("SHOUD")); REQUIRE(key(VK_TAB));
                    REQUIRE(store->value==L"收到"); REQUIRE(key(VK_TAB));
                    REQUIRE(store->value==(i==3?L"收到啦":L"收到了"));
                }else if(i<3){
                    REQUIRE(type("SHOUDAOLA")); REQUIRE(key(VK_SPACE));
                    REQUIRE(store->value==L"收到啦");
                }else{
                    REQUIRE(type("SHOUDAOLE")); REQUIRE(key('2'));
                    REQUIRE(store->value==L"收到了");
                }
                pump(80);
            }
            printf("Solo built-in expression preference and second choice OK\n");
        }else if(GetEnvironmentVariableW(L"ECHO_SOLO_SEGMENTS",nullptr,0)){
            for(int i=0;i<7;++i){
                clearContext();
                store->value.clear();store->a=store->b=0;
                REQUIRE(type("WOJT"));
                REQUIRE(key(VK_TAB)); REQUIRE(store->value==L"我今天");
                REQUIRE(key(VK_TAB)); REQUIRE(store->value==L"我今天也是");
                if(i<3){
                    REQUIRE(key(VK_ESCAPE));
                }else if(i<5){
                    REQUIRE(!key(VK_TAB));
                }else{
                    REQUIRE(key(VK_TAB));REQUIRE(store->value==L"我今天也是这样");
                }
                pump(80);
            }
            printf("Solo adaptive: partial x3, short x2, full x2 OK\n");
        }else if(GetEnvironmentVariableW(L"ECHO_SOLO_TIMING",nullptr,0)){
            const char* inputs[]={"WJTBSB","NSMSHHL","WXQCS","WZKDS"};
            const wchar_t* expected[]={L"我今天不上班",L"你什么时候回来",L"我想去超市",L"我在看电视"};
            LARGE_INTEGER hz{};
            QueryPerformanceFrequency(&hz);
            HANDLE timer=CreateWaitableTimerExW(nullptr,nullptr,CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,TIMER_ALL_ACCESS);
            REQUIRE(timer);
            auto pause=[&](DWORD ms){
                LARGE_INTEGER due{};due.QuadPart=-10000LL*ms;
                if(!SetWaitableTimer(timer,&due,0,nullptr,nullptr,FALSE))return false;
                for(;;){
                    DWORD r=MsgWaitForMultipleObjects(1,&timer,FALSE,1000,QS_ALLINPUT);
                    if(r==WAIT_OBJECT_0)return true;
                    if(r!=WAIT_OBJECT_0+1)return false;
                    MSG msg{};
                    while(PeekMessageW(&msg,nullptr,0,0,PM_REMOVE)){
                        TranslateMessage(&msg);DispatchMessageW(&msg);
                    }
                }
            };
            REQUIRE(type("WOJT"));REQUIRE(key(VK_ESCAPE));
            for(int i=0;i<32;++i){
                clearContext();
                store->value.clear();store->a=store->b=0;
                int n=i%4;
                DWORD gap=i<16?0:25, delay=15+5*((i/4+n)%4);
                for(auto p=inputs[n];*p;++p){
                    REQUIRE(key(*p));
                    if(gap&&p[1]){REQUIRE(pause(gap));}
                }
                LARGE_INTEGER start{},press{},done{};
                QueryPerformanceCounter(&start);
                REQUIRE(pause(delay));
                QueryPerformanceCounter(&press);
                bool eaten=key(VK_SPACE);
                QueryPerformanceCounter(&done);
                printf("TIMING %d %lu %lu %.2f %.2f %d %d %d\n",n,gap,delay,
                    1000.0*(press.QuadPart-start.QuadPart)/hz.QuadPart,
                    1000.0*(done.QuadPart-press.QuadPart)/hz.QuadPart,
                    int(eaten),int(!store->value.empty()),int(store->value==expected[n]));
            }
            CloseHandle(timer);
            clearContext();
        }else{
            // Independent engine fixture. Do not alter the dual-model expectations below.
            REQUIRE(type("WOJT")); REQUIRE(key(VK_TAB));
            REQUIRE(store->value==L"我今天");
            REQUIRE(key(VK_TAB)); REQUIRE(store->value==L"我今天也是");
            REQUIRE(key(VK_TAB)); REQUIRE(store->value==L"我今天也是这样");
            REQUIRE(!key(VK_TAB));
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("WOJT")); REQUIRE(key(VK_SPACE));
            pump(380); REQUIRE(key(VK_TAB)); REQUIRE(key(VK_TAB));
            REQUIRE(store->value==L"我今天也是这样");
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("WOJT")); REQUIRE(key(VK_SPACE));
            REQUIRE(key(VK_ESCAPE)); pump(420); REQUIRE(!key(VK_TAB));
            REQUIRE(store->value==L"我今天");
            clearContext();
            REQUIRE(type("SHI")); REQUIRE(key(VK_RIGHT)); REQUIRE(key(VK_LEFT));
            REQUIRE(key(VK_ESCAPE));
            printf("Solo Tab x3, Space then Tab x2, cancellation and paging OK\n");
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("SHUUJUKU"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"数据库");
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("SHURUFS"));REQUIRE(key('4'));
            REQUIRE(store->value==L"输入法");
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("SHUUJUKU"));REQUIRE(key(VK_RETURN));
            REQUIRE(store->value==L"shuujuku");
            clearContext();
            printf("Solo typo fallback, fourth candidate and raw spelling OK\n");
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("XUYAOGENGHUAN"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"需要更换");
            REQUIRE(type("DIANCI"));REQUIRE(key('2'));
            REQUIRE(store->value==L"需要更换电池");
            clearContext();
            printf("Solo contextual typo via second candidate OK\n");
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("WOMENMINGTANZAISHUO"));REQUIRE(key('2'));
            REQUIRE(store->value==L"我们明天再说");
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("WOXIANGQUUCHAOSHI"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"我想去超市");
            clearContext();
            printf("Solo sentence typo via second candidate and fallback OK\n");
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("NIZAIYUANLIDENGWO"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"你在院里等我");
            clearContext();
            store->value.clear();store->a=store->b=0;
            REQUIRE(type("WOXIANGHEBEIAFEI"));REQUIRE(key('2'));
            REQUIRE(store->value==L"我想喝杯咖啡");
            clearContext();
            printf("Solo full sentence homophones and repaired segmentation OK\n");
        }
#else
        if(GetEnvironmentVariableW(L"ECHO_BASIC_TEST",nullptr,0)){
            store->value=L"示例";store->a=store->b=2;
            int before=store->contextReads;
            REQUIRE(type("WOJT"));REQUIRE(store->contextReads==before);
            REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"示例我今天");REQUIRE(!key(VK_TAB));
            pump(150);before=store->contextReads;
            REQUIRE(type("LINXIYAO"));REQUIRE(store->contextReads==before);REQUIRE(key(VK_SPACE));
            REQUIRE(store->value.find(L"林熙遥")==wstring::npos);
            REQUIRE(store->readSessionTexts==0);
            printf("Basic conversion without context, personal dictionary or continuation OK\n");
        }else if(GetEnvironmentVariableW(L"ECHO_CONTEXT_TEST",nullptr,0)){
            store->value=L"情";store->a=store->b=0;
            REQUIRE(type("SHI"));REQUIRE(key(VK_TAB));
            REQUIRE(store->value==L"事情");REQUIRE(!key(VK_TAB));
            clearContext();
            store->value=L"这件";store->a=store->b=2;
            REQUIRE(type("SHI"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"这件事");
            clearContext();
            store->value=L"这件旧情";store->a=2;store->b=3;
            REQUIRE(type("SHI"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"这件事情");
            clearContext();
            store->value=L"";store->a=store->b=0;
            REQUIRE(type("LXY"));REQUIRE(key(VK_SPACE));
            REQUIRE(type("LINXY"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"林熙遥林熙遥");
            clearContext();
            store->value.clear();store->a=store->b=0;
            for(int repeat=0;repeat<2;++repeat){
                for(auto spelling:{"GU","XING","LAN"}){
                    REQUIRE(type(spelling));REQUIRE(key(VK_SPACE));pump(50);
                }
                clearContext();
            }
            REQUIRE(store->value==L"顾星澜顾星澜");
#if defined(ECHO_SPACE_DIAGNOSTICS) && !defined(ECHO_LIVE)
            if(GetEnvironmentVariableW(L"ECHO_TEST_NAME_KEYS",nullptr,0)){
                REQUIRE(fixedKeys);
                const int reads=store->contextReads;
                for(auto mode:{L"C",L"S"}){
                    REQUIRE(SetEnvironmentVariableW(L"ECHO_TEST_MODIFIER",mode));
                    BOOL eat=FALSE;
                    CHECK(keys->OnTestKeyDown(ctx.Get(),'G',0,&eat));
                    REQUIRE(!eat && store->contextReads==reads);
                }
                REQUIRE(SetEnvironmentVariableW(L"ECHO_TEST_MODIFIER",L"N"));
                // Deliberately make this synthetic thread's Win32 state disagree with
                // the diagnostic TSF fixture. No SendInput or key replay.
                BYTE saved[256]={},late[256]={};
                REQUIRE(GetKeyboardState(saved));
                late[VK_CONTROL]=0x80;
                REQUIRE(SetKeyboardState(late));
                const bool conflict=(GetKeyState(VK_CONTROL)&0x8000)!=0;
                const bool accepted=key('G');
                REQUIRE(SetKeyboardState(saved));
                REQUIRE(conflict && accepted);
                REQUIRE(type("XL"));
                REQUIRE(key(VK_SPACE));
                REQUIRE(store->value==L"顾星澜顾星澜顾星澜");
                printf("Name modifier isolation OK\n");
            }else
#endif
            {
                REQUIRE(type("GXL"));REQUIRE(key(VK_SPACE));
            }
            REQUIRE(type("GUXLAN"));REQUIRE(key(VK_SPACE));
            REQUIRE(type("GUXINGLAN"));REQUIRE(key(VK_SPACE));
            REQUIRE(store->value==L"顾星澜顾星澜顾星澜顾星澜顾星澜");
            printf("Automatic spelling memory from two repeated character sequences OK\n");
            REQUIRE(store->readSessionTexts>0);
            printf("TSF prefix, suffix, selection replacement, initials and mixed name OK\n");
        }else{
        // Simulate a chat box near the taskbar, then a transient bad caret report.
        RECT work{};
        REQUIRE(SystemParametersInfoW(SPI_GETWORKAREA,0,&work,0));
        LONG bottom=work.bottom-MulDiv(84,GetDpiForWindow(store->window),96);
        store->caret={64,bottom-24,64,bottom};
        REQUIRE(key('W'));
        HWND candidate=nullptr;
        EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&candidate));
        REQUIRE(candidate);
        RECT first{},later{};
        REQUIRE(GetWindowRect(candidate,&first));
        auto stable=[&](){
            return IsWindowVisible(candidate)&&GetWindowRect(candidate,&later)
                &&later.top==first.top&&later.bottom<=work.bottom;
        };
        pump(240);
        REQUIRE(stable());
        store->caret={64,64,64,88};
        REQUIRE(type("OJT"));REQUIRE(stable());
        REQUIRE(key(VK_BACK));REQUIRE(stable());
        REQUIRE(key('T'));pump(350);REQUIRE(stable());
        REQUIRE(key(VK_RIGHT));REQUIRE(stable());
        REQUIRE(key(VK_LEFT));REQUIRE(stable());
        REQUIRE(first.top<bottom-24);
        REQUIRE(key(VK_ESCAPE));
        REQUIRE(type("WOJT"));
        REQUIRE(GetWindowRect(candidate,&later)&&later.top!=first.top);
        printf("stable popup near screen edge, re-anchor on next composition OK\n");
        REQUIRE(key(VK_SPACE));
        REQUIRE(store->value==L"我今天");
        REQUIRE(IsWindowVisible(candidate));REQUIRE(key(VK_ESCAPE));REQUIRE(!key(VK_TAB));
        REQUIRE(key(VK_OEM_COMMA));
        REQUIRE(type("WOXIANGCHIFAN"));REQUIRE(key('1'));
        REQUIRE(store->value==L"我今天，我想吃饭");
        REQUIRE(key('N'));REQUIRE(key(VK_ESCAPE));REQUIRE(!key(VK_TAB));
        REQUIRE(key('T'));REQUIRE(key('A'));REQUIRE(key(VK_BACK));REQUIRE(key(VK_RETURN));
        REQUIRE(store->value==L"我今天，我想吃饭t");
        printf("native commit, punctuation, edit, escape OK\n");
        REQUIRE(key('K'));clearContext();REQUIRE(!key(VK_SPACE));
        REQUIRE(type("QINGDAJIAANSHUNXU"));REQUIRE(key(VK_SPACE));
        REQUIRE(type("YIYI"));
        REQUIRE(key(VK_TAB));REQUIRE(key(VK_TAB));REQUIRE(key(VK_TAB));
        REQUIRE(store->value.find(L"请大家按顺序一一回答问题")!=wstring::npos);
        printf("focus reset, Tab x3 OK\n");
        clearContext();
        REQUIRE(type("LINXIYAO"));REQUIRE(key(VK_SPACE));
        REQUIRE(store->value.find(L"林熙遥")!=wstring::npos);
        clearContext();
        REQUIRE(type("YIYI"));REQUIRE(key(VK_SPACE));
        REQUIRE(store->value.find(L"异议")!=wstring::npos);
        printf("personal name and correction feedback OK\n");
        clearContext();
        REQUIRE(type("QINGDAJIAANSHUNXU"));REQUIRE(chooseWithMouse(false));
        REQUIRE(store->value.find(L"异议请大家按顺序")!=wstring::npos);
        REQUIRE(type("YIYI"));REQUIRE(chooseWithMouse(true));
        const wstring tail=L"请大家按顺序一一回答问题";
        REQUIRE(store->value.substr(store->value.size()-tail.size())==tail);
        printf("candidate and third-part mouse acceptance OK\n");
        clearContext();
        REQUIRE(type("QINGDAJIAANSHUNXU"));REQUIRE(key(VK_SPACE));
        REQUIRE(type("YIYI"));REQUIRE(key('1'));
        REQUIRE(IsWindowVisible(candidate));
        REQUIRE(key(VK_TAB));REQUIRE(key(VK_TAB));pump(380);
        REQUIRE(store->value.substr(store->value.size()-tail.size())==tail);
        REQUIRE(key('N'));REQUIRE(key(VK_ESCAPE));pump(100);
        REQUIRE(!IsWindowVisible(candidate));REQUIRE(!key(VK_TAB));
        printf("post-commit Tab suffix, Esc and stale response rejection OK\n");
        clearContext();
        REQUIRE(type("SHI"));REQUIRE(key('2'));pump(400);
        REQUIRE(store->value.back()==L'时');
        REQUIRE(IsWindowVisible(candidate));REQUIRE(key(VK_TAB));
        REQUIRE(store->value.substr(store->value.size()-4)==L"时间一长");
        clearContext();pump(150);
        REQUIRE(!IsWindowVisible(candidate));REQUIRE(!key(VK_TAB));
        printf("second candidate continuation and focus cancellation OK\n");
        REQUIRE(!key(VK_LEFT)); REQUIRE(!key(VK_RIGHT));
        REQUIRE(type("SHI"));
        HWND panel=nullptr;
        EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&panel));
        REQUIRE(panel);
        auto currentPage=[&](){wchar_t s[32]={}; GetWindowTextW(panel,s,32);return _wtoi(s);};
        REQUIRE(currentPage()==1);
        REQUIRE(key(VK_LEFT)&&currentPage()==1);
        REQUIRE(key(VK_RIGHT)&&currentPage()==2);
        SendMessageW(panel,WM_MOUSEWHEEL,MAKEWPARAM(0,WHEEL_DELTA),0);
        REQUIRE(currentPage()==1);
        RECT box{}; GetClientRect(panel,&box);
        int dp=GetDpiForWindow(panel);
        SendMessageW(panel,WM_LBUTTONDOWN,MK_LBUTTON,MAKELPARAM(box.right-MulDiv(26,dp,96),MulDiv(18,dp,96)));
        REQUIRE(currentPage()==2);
        REQUIRE(key(VK_LEFT)&&currentPage()==1);
        REQUIRE(key(VK_OEM_PLUS)&&currentPage()==2);REQUIRE(key(VK_OEM_MINUS)&&currentPage()==1);REQUIRE(key(VK_ESCAPE));
        }
#endif
        int prevReads=store->contextReads;
        SendMessageW(store->window,EM_SETPASSWORDCHAR,L'*',0);
        SetWindowLongPtrW(store->window,GWL_STYLE,GetWindowLongPtrW(store->window,GWL_STYLE)|ES_PASSWORD);
        REQUIRE(!key('N'));
        REQUIRE(store->contextReads==prevReads);
        printf("paging and password exclusion OK\n");
    }
#ifdef ECHO_LIVE
    keys.Reset();
    if(prev==S_OK && previous.clsid!=EchoClass){
        CHECK(profiles->ActivateProfile(previous.dwProfileType,previous.langid,previous.clsid,previous.guidProfile,previous.hkl,TF_IPPMF_FORPROCESS|TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE));
        pump(100);
        CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&profile));
        REQUIRE(profile.clsid==previous.clsid && profile.guidProfile==previous.guidProfile);
        printf("previous input profile restored\n");
    }
    profiles.Reset();
#else
    CHECK(tip->Deactivate());
    keys.Reset();tip.Reset();factory.Reset();
#endif
    tm->SetFocus(nullptr);
    doc->Pop(TF_POPF_ALL);
    ctx.Reset();doc.Reset();
    DestroyWindow(store->window);store.Reset();
    tm->Deactivate();tm.Reset();
#ifndef ECHO_LIVE
    REQUIRE(unload()==S_OK);
    FreeLibrary(dll);
#endif
    CoUninitialize();
#ifndef ECHO_LIVE
    printf("clean unload OK\n");
#else
    printf("installed service test OK\n");
#endif
    return 0;
}
