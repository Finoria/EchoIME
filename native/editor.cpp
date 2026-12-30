// Runs entirely in this process. No system-wide key injection, no clipboard and no message to another app.
#include "common.h"
#include <richedit.h>
#include <cstdio>
#define CHECK(x) do { HRESULT hr_=(x); if(FAILED(hr_)){printf("line %d HRESULT=%08lx %s\n",__LINE__,hr_,#x);return 1;} } while(0)
#define REQUIRE(x) do {if(!(x)){printf("line %d failed: %s, last=%lu\n",__LINE__,#x,GetLastError());return 1;}}while(0)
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
int main(int argc,char** argv){
    const bool manual=argc>1 && !strcmp(argv[1],"--manual");
    setvbuf(stdout,nullptr,_IONBF,0);
    CHECK(OleInitialize(nullptr));
    REQUIRE(LoadLibraryW(L"msftedit.dll"));
    ComPtr<ITfThreadMgr> tm;
    CHECK(CoCreateInstance(CLSID_TF_ThreadMgr,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&tm)));
    TfClientId tid=0;
    CHECK(tm->Activate(&tid));
    ComPtr<ITfInputProcessorProfileMgr> profiles;
    CHECK(CoCreateInstance(CLSID_TF_InputProcessorProfiles,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&profiles)));
    TF_INPUTPROCESSORPROFILE prev{};
    CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&prev));
    CHECK(activateForTest(profiles.Get(),prev));
    auto module=GetModuleHandleW(nullptr);
    auto frame=CreateWindowExW(WS_EX_APPWINDOW,L"STATIC",L"Echo · RichEdit 验证",WS_OVERLAPPEDWINDOW,50,70,550,160,nullptr,nullptr,module,nullptr);
    REQUIRE(frame);
    auto box=CreateWindowExW(0,MSFTEDIT_CLASS,L"",WS_CHILD|WS_VISIBLE|ES_MULTILINE|WS_TABSTOP,12,12,500,96,frame,nullptr,module,nullptr);
    REQUIRE(box);
    SendMessageW(box,EM_SETEDITSTYLE,SES_USECTF,SES_USECTF);
    ShowWindow(frame,SW_SHOWNORMAL);
    // TSF forwards keys only in the foreground. Wait for normal activation.
    for(int i=0;i<120 && GetForegroundWindow()!=frame;++i)pump(50);
    REQUIRE(GetForegroundWindow()==frame);
    SetFocus(box);
    pump(180); SetFocus(box); pump(100);
    if(manual){
        SetWindowTextW(frame,L"Echo RichEdit Test");ShowWindow(frame,SW_SHOW);SetFocus(box);
        const auto begin=GetTickCount64();
        while(IsWindow(frame) && GetTickCount64()-begin<150000) pump(20);
        if(IsWindow(frame))DestroyWindow(frame);
        profiles.Reset();tm->Deactivate();tm.Reset();OleUninitialize();return 0;
    }
    ComPtr<ITfDocumentMgr> doc;
    CHECK(tm->GetFocus(&doc));
    REQUIRE(doc);
    ComPtr<ITfContext> context;
    CHECK(doc->GetTop(&context));
    REQUIRE(context);
    ComPtr<ITfKeystrokeMgr> keys;
    CHECK(tm.As(&keys));
    CLSID fg{};
    CHECK(keys->GetForeground(&fg));
    TF_INPUTPROCESSORPROFILE now1{};
    CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&now1));
    printf("profile=%08lx foreground=%08lx dll=%p focus=%d\n",now1.clsid.Data1,fg.Data1,GetModuleHandleW(L"EchoTIP.dll"), GetFocus()==box);
    printf("foreground frame %d\n",GetForegroundWindow()==frame);
    REQUIRE(fg==EchoClass);
    printf("RichEdit active, Echo selected\n");
    auto key=[&](WPARAM k){
        // Normalize only this test thread. Do not toggle the physical Caps Lock.
        BYTE localKeys[256]={}; SetKeyboardState(localKeys);
        BOOL eat=FALSE,up=FALSE;
        LPARAM scan=(MapVirtualKeyW(DWORD(k),MAPVK_VK_TO_VSC)<<16)|1;
        HRESULT hr=keys->TestKeyDown(k,scan,&eat);
        if(eat)hr=keys->KeyDown(k,scan,&eat);
        scan|=0xC0000000UL;
        keys->TestKeyUp(k,scan,&up);
        if(up)keys->KeyUp(k,scan,&up);
        if(FAILED(hr))printf("key %Ix: %lx\n",k,hr);
        pump(10);
        return !!eat;
    };
    auto type=[&](const char* raw){
        for(auto p=raw;*p;p++)if(!key(*p))return false;
        pump(400);return true;
    };
    auto value=[&](){
        wchar_t text[512]={};
        GetWindowTextW(box,text,512);
        return wstring(text);
    };
    REQUIRE(type("WOJT")); REQUIRE(key(VK_SPACE));
    REQUIRE(value()==L"我今天");
    REQUIRE(key(VK_OEM_COMMA)); REQUIRE(type("WOXIANGCHIFAN")); REQUIRE(key('1'));
    REQUIRE(value()==L"我今天，我想吃饭");
    printf("RichEdit: mixed spelling, full sentence, punctuation and digit accepted\n");
    key(VK_SHIFT);REQUIRE(!key('W'));key(VK_SHIFT);
    REQUIRE(type("NIHAO"));REQUIRE(key(VK_ESCAPE)); REQUIRE(!key(VK_TAB));
    REQUIRE(value()==L"我今天，我想吃饭");
    printf("RichEdit: Shift toggle, Esc and ordinary Tab OK\n");
    if(argc>1 && !strcmp(argv[1],"--switch")){
        constexpr DWORD flags=TF_IPPMF_FORPROCESS|TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE;
        CLSID cassotis{};GUID chineseProfile{};
        CHECK(CLSIDFromString(L"{38D40A05-DCDB-49FB-81A4-C8745882DC21}",&cassotis));
        CHECK(CLSIDFromString(L"{2FEB7222-A077-4B3A-9946-165A89BA27A6}",&chineseProfile));
        TF_INPUTPROCESSORPROFILE active{};
        CHECK(profiles->GetProfile(TF_PROFILETYPE_INPUTPROCESSOR,Chinese,cassotis,chineseProfile,nullptr,&active));
        REQUIRE(active.dwFlags & TF_IPP_FLAG_ENABLED);
        CHECK(profiles->ActivateProfile(TF_PROFILETYPE_INPUTPROCESSOR,Chinese,cassotis,chineseProfile,nullptr,flags));
        pump(300);
        CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&active));
        REQUIRE(active.clsid==cassotis && active.guidProfile==chineseProfile);
        CHECK(keys->GetForeground(&fg));
        printf("Cassotis selected, keyboard service %08lx\n",fg.Data1);
        CHECK(activateForTest(profiles.Get(),active));
        CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&active));
        REQUIRE(active.clsid==EchoClass && active.guidProfile==EchoProfile);
        CHECK(keys->GetForeground(&fg));
        printf("Echo restored, keyboard service %08lx\n",fg.Data1);
        REQUIRE(value()==L"我今天，我想吃饭");
    }
    if(prev.clsid!=EchoClass){
        CHECK(profiles->ActivateProfile(prev.dwProfileType,prev.langid,prev.clsid,prev.guidProfile,prev.hkl,TF_IPPMF_FORPROCESS|TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE));
        pump(120);
        TF_INPUTPROCESSORPROFILE now{};
        CHECK(profiles->GetActiveProfile(GUID_TFCAT_TIP_KEYBOARD,&now));
        REQUIRE(now.clsid==prev.clsid&&now.guidProfile==prev.guidProfile);
        printf("RichEdit: original profile restored\n");
    }
    context.Reset();doc.Reset();keys.Reset();profiles.Reset();
    DestroyWindow(frame);
    tm->Deactivate();tm.Reset();
    OleUninitialize();return 0;
}
