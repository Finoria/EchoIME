#include "common.h"
#include <new>

static HMODULE module;
static std::atomic<long> objects{0};
BOOL WINAPI DllMain(HINSTANCE h,DWORD reason,void*){
    if(reason==DLL_PROCESS_ATTACH)module=h;
    return TRUE;
}
struct Lifetime {
    ULONG refs=1;
    Lifetime(){++objects;}
    ~Lifetime(){--objects;}
};
#define REFS ULONG STDMETHODCALLTYPE AddRef() override {return ++refs;} \
    ULONG STDMETHODCALLTYPE Release() override {auto n=--refs;if(!n)delete this;return n;}

static bool unsafeControl(HWND hwnd){
    if(!hwnd)return false;
    wchar_t cls[80]={};
    GetClassNameW(hwnd,cls,80);
    if(!_wcsicmp(cls,L"Edit")||!_wcsnicmp(cls,L"RichEdit",8))
        return !!(GetWindowLongPtrW(hwnd,GWL_STYLE)&ES_PASSWORD) ||
               (GetWindowThreadProcessId(hwnd,nullptr)==GetCurrentThreadId() && SendMessageW(hwnd,EM_GETPASSWORDCHAR,0,0)!=0);
    return false;
}

// Read bounded clones of the active selection only after TSF scope checks.
// Never change the real selection or read through a selected block.
static bool surround(TfEditCookie ec,ITfRange* selection,bool left,wstring& result){
    ComPtr<ITfRange> range;
    if(FAILED(selection->Clone(&range))||!range)return false;
    if(FAILED(range->Collapse(ec,left?TF_ANCHOR_START:TF_ANCHOR_END)))return false;
    LONG shifted=0;
    const LONG limit=left?64:12;
    HRESULT hr=left?range->ShiftStart(ec,-limit,&shifted,nullptr):range->ShiftEnd(ec,limit,&shifted,nullptr);
    if(FAILED(hr))return false;
    if(!shifted)return true;
    wchar_t buffer[64]={}; ULONG n=0;
    if(FAILED(range->GetText(ec,0,buffer,limit,&n))||n>ULONG(limit))return false;
    for(ULONG i=0;i<n;i++){
        wchar_t ch=buffer[left?n-1-i:i];
        if(ch<32||ch==0x2028||ch==0x2029||ch==0xfffc||ch==0x7f)break;
        if(ch>=0xd800&&ch<=0xdfff)break;
        result.push_back(ch);
    }
    if(left)std::reverse(result.begin(),result.end());
    return true;
}
struct Edit final : ITfEditSession,Lifetime {
    ComPtr<ITfContext> ctx;
    wstring insert;
    RECT rect{};
    bool allow=false,readContext=false;
    wstring nearby;
    Edit(ITfContext *c,const wstring& text):ctx(c),insert(text){}
    REFS
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid,void** out) override{
        if(!out)return E_POINTER;
        *out=nullptr;
        if(riid!=IID_IUnknown&&riid!=__uuidof(ITfEditSession))return E_NOINTERFACE;
        *out=static_cast<ITfEditSession*>(this);AddRef();return S_OK;
    }
    HRESULT STDMETHODCALLTYPE DoEditSession(TfEditCookie ec) override {
        TF_STATUS status{};
        if(FAILED(ctx->GetStatus(&status))||(status.dwDynamicFlags&(TF_SD_READONLY|TF_SD_LOADING)))return E_ACCESSDENIED;
        ComPtr<ITfContextView> view;
        if(FAILED(ctx->GetActiveView(&view))||!view)return E_FAIL;
        HWND hwnd=nullptr;
        view->GetWnd(&hwnd);
        if(unsafeControl(GetFocus())||unsafeControl(hwnd))return E_ACCESSDENIED;
        TF_SELECTION s{};
        ULONG count=0;
        if(FAILED(ctx->GetSelection(ec,TF_DEFAULT_SELECTION,1,&s,&count))||!count||!s.range)return E_FAIL;
        ComPtr<ITfRange> range;range.Attach(s.range);
        ComPtr<ITfReadOnlyProperty> prop;
        if(SUCCEEDED(ctx->GetAppProperty(GUID_PROP_INPUTSCOPE,&prop))&&prop){
            VARIANT val;VariantInit(&val);
            bool blocked=false;
            if(SUCCEEDED(prop->GetValue(ec,range.Get(),&val))&&val.vt==VT_UNKNOWN&&val.punkVal){
                ComPtr<ITfInputScope> scope;
                if(SUCCEEDED(val.punkVal->QueryInterface(IID_PPV_ARGS(&scope)))){
                    InputScope* modes=nullptr;UINT n=0;
                    if(SUCCEEDED(scope->GetInputScopes(&modes,&n))){
                        for(UINT i=0;i<n;i++){
                            auto mode=modes[i];
                            if(mode==IS_PASSWORD||mode==IS_PRIVATE||mode==IS_NUMERIC_PASSWORD||
                               mode==IS_NUMERIC_PIN||mode==IS_ALPHANUMERIC_PIN||mode==IS_ALPHANUMERIC_PIN_SET)blocked=true;
                        }
                    }
                    CoTaskMemFree(modes);
                }
            }
            VariantClear(&val);
            if(blocked)return E_ACCESSDENIED;
        }
        BOOL clipped=FALSE;
        view->GetTextExt(ec,range.Get(),&rect,&clipped);
        allow=true;
        if(insert.empty()){
            if(readContext){
                wstring left,right;
                if(surround(ec,range.Get(),true,left)&&surround(ec,range.Get(),false,right)){
                    auto line=left+right;
                    if(line.find_first_of(L"0123456789@:/\\")!=wstring::npos ||
                       line.find(L"密码")!=wstring::npos || line.find(L"验证码")!=wstring::npos ||
                       line.find(L"口令")!=wstring::npos || line.find(L"密钥")!=wstring::npos ||
                       line.find(L"账号")!=wstring::npos || line.find(L"身份证")!=wstring::npos)
                        nearby=L"\n!";
                    else nearby=L"\n"+left+L"\n"+right;
                }
            }
            return S_OK;
        }
        ComPtr<ITfInsertAtSelection> target;
        HRESULT hr=ctx.As(&target);
        if(FAILED(hr))return hr;
        ComPtr<ITfRange> placed;
        hr=target->InsertTextAtSelection(ec,0,insert.data(),static_cast<LONG>(insert.size()),&placed);
        if(SUCCEEDED(hr)&&placed){
            placed->Collapse(ec,TF_ANCHOR_END);
            TF_SELECTION next={placed.Get(),{TF_AE_NONE,FALSE}};
            ctx->SetSelection(ec,1,&next);
        }
        return hr;
    }
};

class Tip final: public ITfTextInputProcessorEx,public ITfKeyEventSink,public ITfThreadMgrEventSink,public ITfTextEditSink,public Lifetime {
    ComPtr<ITfThreadMgr> mgr;
    ComPtr<ITfContext> context;
    TfClientId id=TF_CLIENTID_NULL;
    DWORD mgrSink=TF_INVALID_COOKIE,editSink=TF_INVALID_COOKIE;
    Channel channel;
    HWND popup=nullptr;
    WNDPROC original=nullptr;
    RECT anchor{};
    wstring raw,history,accepted;
    int page=0,wheel=0;
    bool chinese=true,shift=false,writing=false,advised=false;
    ULONGLONG since=0;
    bool swallowed[256]{};

    static LRESULT CALLBACK WindowProc(HWND h,UINT msg,WPARAM w,LPARAM l){
        auto self=reinterpret_cast<Tip*>(GetWindowLongPtrW(h,GWLP_USERDATA));
        if(!self)return DefWindowProcW(h,msg,w,l);
        if(msg==WM_TIMER && w==11){
            try{self->tick();}catch(...){self->reset();}
            return 0;
        }
        if(msg==WM_ERASEBKGND)return 1;
        if(msg==WM_PAINT){self->paint();return 0;}
        if(msg==WM_NCHITTEST)return HTCLIENT;
        if(msg==WM_MOUSEWHEEL && !self->raw.empty() && self->channel.words.size()>6){
            try{
                self->wheel+=GET_WHEEL_DELTA_WPARAM(w);
                int steps=self->wheel/WHEEL_DELTA;
                self->wheel%=WHEEL_DELTA;
                if(steps)self->turn(-steps);
            }catch(...){self->reset();}
            return 0;
        }
        if(msg==WM_LBUTTONDOWN){
            self->AddRef();
            try{self->click({short(LOWORD(l)),short(HIWORD(l))});}catch(...){self->reset();}
            self->Release();
            return 0;
        }
        if(msg==WM_MOUSEACTIVATE)return MA_NOACTIVATE;
        return CallWindowProcW(self->original,h,msg,w,l);
    }
    void hide(){
        positioned=false;
        if(popup){KillTimer(popup,11);ShowWindow(popup,SW_HIDE);}
    }
    void reset(bool all=true){
        hide();raw.clear();accepted.clear();page=0;channel.clear();
        if(all){history.clear();shift=false;}
    }
    static void unadvise(IUnknown* obj,DWORD& cookie){
        if(!obj||cookie==TF_INVALID_COOKIE)return;
        ComPtr<ITfSource> source;
        if(SUCCEEDED(obj->QueryInterface(IID_PPV_ARGS(&source))))source->UnadviseSink(cookie);
        cookie=TF_INVALID_COOKIE;
    }
    void releaseFocus(){
        reset();channel.disconnect();
        unadvise(context.Get(),editSink);
        context.Reset();
        ZeroMemory(swallowed,sizeof swallowed);
    }
    void select(ITfContext* ctx){
        if(context.Get()==ctx)return;
        releaseFocus();
        context=ctx;
        ComPtr<ITfSource> src;
        if(context && SUCCEEDED(context.As(&src)))
            src->AdviseSink(__uuidof(ITfTextEditSink),static_cast<ITfTextEditSink*>(this),&editSink);
    }
#include "popup.inc"
    bool policyChanged(){
        if(!channel.refreshPolicy())return false;
        reset();return true;
    }
    void tick(){
        if(policyChanged())return;
        if(!channel.waiting)return;
        if(channel.poll()){
            if(!accepted.empty()){
                if(!channel.parts.empty()&&channel.parts.front()==accepted)
                    channel.parts.erase(channel.parts.begin());
                else channel.parts.clear();
                channel.words.clear();
                if(!channel.waiting)accepted.clear();
            }
            if(page*6u>=channel.words.size())page=0;
            draw();
        }
        if(channel.waiting&&GetTickCount64()-since>3500){reset();channel.disconnect();}
    }
    bool edit(ITfContext* ctx,const wstring& text,wstring* nearby=nullptr){
        if(!ctx||!id)return false;
        ComPtr<Edit> task;task.Attach(new Edit(ctx,text));
        task->readContext=nearby&&channel.wantsContext();
        HRESULT result=E_FAIL;
        writing=true;
        HRESULT hr=ctx->RequestEditSession(id,task.Get(),TF_ES_SYNC|(text.empty()?TF_ES_READ:TF_ES_READWRITE),&result);
        writing=false;
        if(FAILED(hr)||FAILED(result)||!task->allow)return false;
        anchor=task->rect;
        if(nearby)*nearby=std::move(task->nearby);
        if(!text.empty()&&!channel.basic){
            history+=text;
            if(history.size()>64)history.erase(0,history.size()-64);
        }
        return true;
    }
    // The edit has already succeeded. Only show suffixes, never reinsert the word.
    void continueFrom(ITfContext* ctx,const wstring& word,bool reuse){
        if(!channel.follow||word.empty()||word.size()>64){reset(false);return;}
        raw.clear();page=wheel=0;
        if(reuse&&!channel.parts.empty()&&channel.parts.front()==word){
            channel.parts.erase(channel.parts.begin());
            channel.words.clear();accepted.clear();
            draw();return;
        }
        wstring nearby;
        if(!edit(ctx,L"",&nearby)||nearby==L"\n!"||(!nearby.empty()&&nearby.back()!=L'\n')||
           !channel.send(L"~"+std::to_wstring(word.size()),history+nearby)){
            reset(false);return;
        }
        accepted=word;since=GetTickCount64();
        hits.clear();
        if(popup){
            ShowWindow(popup,SW_HIDE);
            SetTimer(popup,11,16,nullptr);
        }
    }
    bool request(ITfContext* ctx){
        page=wheel=0;accepted.clear();
        wstring nearby;
        if(!edit(ctx,L"",&nearby)||!channel.send(raw,history+nearby)){reset();return false;}
        since=GetTickCount64();draw();return true;
    }
    static bool pressed(int vk){return (GetKeyState(vk)&0x8000)!=0;}
    static wstring mark(WPARAM k){
        if(pressed(VK_SHIFT)){
            if(k=='1')return L"！";
            if(k==VK_OEM_2)return L"？";
            if(k==VK_OEM_1)return L"：";
            if(k=='9')return L"（";
            if(k=='0')return L"）";
            return L"";
        }
        switch(k){
            case VK_OEM_COMMA:return L"，";
            case VK_OEM_PERIOD:return L"。";
            case VK_OEM_1:return L"；";
            case VK_OEM_5:return L"、";
        }
        return L"";
    }
    bool handles(WPARAM k){
        if(k==VK_SHIFT)return false;
        if(auto hwnd=GetFocus();hwnd && GetPropW(GetAncestor(hwnd,GA_ROOT),L"EchoRawPinyin"))return false;
        if(!chinese||pressed(VK_CONTROL)||pressed(VK_MENU)||pressed(VK_LWIN)||pressed(VK_RWIN)||(GetKeyState(VK_CAPITAL)&1))return false;
        if(!mark(k).empty())return true;
        if(pressed(VK_SHIFT))return false;
        if(k>='A'&&k<='Z')return true;
        if(k==VK_ESCAPE&&!accepted.empty())return true;
        if(k==VK_TAB||k==VK_ESCAPE)return !raw.empty()||!channel.parts.empty();
        if(raw.empty())return false;
        return k==VK_LEFT||k==VK_RIGHT||k==VK_BACK||k==VK_RETURN||k==VK_SPACE||k==VK_OEM_7||k==VK_OEM_MINUS||
            k==VK_OEM_PLUS||k==VK_PRIOR||k==VK_NEXT||(k>='1'&&k<='6');
    }
    bool down(ITfContext* ctx,WPARAM k){
        select(ctx);
        if(k==VK_SHIFT){shift=true;return false;}
        shift=false;
        if(!handles(k)){reset();return false;}
        tick();
        if(k==VK_ESCAPE){reset(false);return true;}
        if(k>='A'&&k<='Z'){
            if(raw.size()>=80)return true;
            if(raw.empty())positioned=false;
            raw+=wchar_t(k-'A'+'a');
            return request(ctx);
        }
        if(k==VK_OEM_7){
            if(!raw.empty()&&raw.size()<80&&raw.back()!=L'\'')raw+=L'\'';
            return request(ctx);
        }
        if(k==VK_BACK){
            if(raw.empty())return false;
            raw.pop_back();
            if(raw.empty()){reset(false);return true;}
            return request(ctx);
        }
        if(k==VK_LEFT||k==VK_RIGHT||k==VK_OEM_MINUS||k==VK_PRIOR||k==VK_OEM_PLUS||k==VK_NEXT){
            turn((k==VK_LEFT||k==VK_OEM_MINUS||k==VK_PRIOR)?-1:1);
            return true;
        }
        if(k==VK_RETURN){
            bool ok=edit(ctx,raw);
            reset(false);return ok;
        }
        if(k==VK_TAB&&!page&&!channel.parts.empty()){
            auto segment=channel.parts.front();
            bool tail=raw.empty();
            if(!edit(ctx,segment)){reset();return false;}
            channel.committed(tail?2:0,segment,tail?0:segment.size());
            if(!raw.empty()&&!channel.words.empty()&&channel.words.front()==channel.parts.front())
                channel.selected(0);
            channel.parts.erase(channel.parts.begin());
            channel.words.clear();raw.clear();accepted.clear();
            if(tail&&channel.parts.empty())continueFrom(ctx,segment,false);
            else draw();
            return true;
        }
        wstring punctuation=mark(k),chosen;
        size_t index=0;
        if(!raw.empty()){
            // Bound the wait on an immediate selection. Never insert a late answer automatically.
            for(unsigned i=0;channel.words.empty()&&channel.waiting&&i<10;i++){Sleep(2);tick();}
            index=page*6+((k>='1'&&k<='6'&&punctuation.empty())?size_t(k-'1'):0u);
            if(index>=channel.words.size())return true;
            chosen=channel.words[index];
        }
        if(chosen.empty()&&punctuation.empty())return false;
        if(!edit(ctx,chosen+punctuation)){reset();return false;}
        if(!chosen.empty()){channel.committed(index?1:0,chosen,chosen.size());channel.selected(index);}
        if(!chosen.empty()&&punctuation.empty()&&channel.follow){
            continueFrom(ctx,chosen,true);
        }else if(k==VK_TAB&&channel.waiting&&page==0){
            accepted=chosen;raw.clear();channel.words.clear();
            if(popup)ShowWindow(popup,SW_HIDE);
        }else reset(false);
        return true;
    }
public:
    REFS
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid,void** out) override{
        if(!out)return E_POINTER;
        *out=nullptr;
        if(iid==IID_IUnknown||iid==__uuidof(ITfTextInputProcessor)||iid==__uuidof(ITfTextInputProcessorEx))
            *out=static_cast<ITfTextInputProcessorEx*>(this);
        else if(iid==__uuidof(ITfKeyEventSink))*out=static_cast<ITfKeyEventSink*>(this);
        else if(iid==__uuidof(ITfThreadMgrEventSink))*out=static_cast<ITfThreadMgrEventSink*>(this);
        else if(iid==__uuidof(ITfTextEditSink))*out=static_cast<ITfTextEditSink*>(this);
        else return E_NOINTERFACE;
        AddRef();return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Activate(ITfThreadMgr* m,TfClientId client) override{return ActivateEx(m,client,0);}
    HRESULT STDMETHODCALLTYPE ActivateEx(ITfThreadMgr* m,TfClientId client,DWORD flags) override{
        if(!m||mgr)return E_INVALIDARG;
        if(flags&TF_TMAE_SECUREMODE)return E_ACCESSDENIED;
        mgr=m;id=client;
        ComPtr<ITfKeystrokeMgr> keys;
        HRESULT hr=mgr.As(&keys);
        if(SUCCEEDED(hr))hr=keys->AdviseKeyEventSink(id,this,TRUE);
        if(FAILED(hr)){mgr.Reset();return hr;}
        advised=true;
        ComPtr<ITfSource> source;
        if(SUCCEEDED(mgr.As(&source)))source->AdviseSink(__uuidof(ITfThreadMgrEventSink),static_cast<ITfThreadMgrEventSink*>(this),&mgrSink);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Deactivate() override{
        releaseFocus();
        unadvise(mgr.Get(),mgrSink);
        ComPtr<ITfKeystrokeMgr> keys;
        if(advised&&mgr&&SUCCEEDED(mgr.As(&keys)))keys->UnadviseKeyEventSink(id);
        advised=false;
        mgr.Reset();id=TF_CLIENTID_NULL;
        if(popup){DestroyWindow(popup);popup=nullptr;}
        releaseFonts();
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnSetFocus(BOOL focus) override{if(!focus)releaseFocus();return S_OK;}
    HRESULT STDMETHODCALLTYPE OnTestKeyDown(ITfContext* c,WPARAM key,LPARAM,BOOL* eat) override{
        *eat=FALSE;
        try{
            if(c!=context.Get())select(c);
            if(key!=VK_SHIFT)shift=false;
            if(key==VK_SHIFT)shift=true;
            else if(handles(key)){
                *eat=!unsafeControl(GetFocus())&&channel.connect();
                if(!*eat)reset();
                else if(policyChanged())*eat=handles(key);
            }
            else reset();
        }catch(...){reset();}
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnTestKeyUp(ITfContext*,WPARAM key,LPARAM,BOOL* eat) override{
        *eat=(key==VK_SHIFT&&shift)||(key<256&&swallowed[key]);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnKeyDown(ITfContext* c,WPARAM key,LPARAM,BOOL* eat) override{
        *eat=FALSE;
        try{*eat=down(c,key);}catch(...){reset();}
        if(key<256)swallowed[key]=!!*eat;
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnKeyUp(ITfContext*,WPARAM key,LPARAM,BOOL* eat) override{
        *eat=FALSE;
        if(key==VK_SHIFT&&shift){reset();chinese=!chinese;*eat=TRUE;}
        if(key<256&&swallowed[key]){swallowed[key]=false;*eat=TRUE;}
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnPreservedKey(ITfContext*,REFGUID,BOOL* e) override{*e=FALSE;return S_OK;}
    HRESULT STDMETHODCALLTYPE OnSetFocus(ITfDocumentMgr*,ITfDocumentMgr*) override{releaseFocus();return S_OK;}
    HRESULT STDMETHODCALLTYPE OnInitDocumentMgr(ITfDocumentMgr*) override{return S_OK;}
    HRESULT STDMETHODCALLTYPE OnUninitDocumentMgr(ITfDocumentMgr*) override{return S_OK;}
    HRESULT STDMETHODCALLTYPE OnPushContext(ITfContext*) override{releaseFocus();return S_OK;}
    HRESULT STDMETHODCALLTYPE OnPopContext(ITfContext*) override{releaseFocus();return S_OK;}
    HRESULT STDMETHODCALLTYPE OnEndEdit(ITfContext*,TfEditCookie,ITfEditRecord* rec) override{
        BOOL changed=FALSE;
        if(!writing&&rec&&SUCCEEDED(rec->GetSelectionStatus(&changed))&&changed)reset();
        return S_OK;
    }
};

class Factory final:public IClassFactory,public Lifetime {
public:
    REFS
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid,void** out) override{
        if(!out)return E_POINTER;
        *out=nullptr;
        if(iid!=IID_IUnknown&&iid!=IID_IClassFactory)return E_NOINTERFACE;
        *out=static_cast<IClassFactory*>(this);AddRef();return S_OK;
    }
    HRESULT STDMETHODCALLTYPE CreateInstance(IUnknown* outer,REFIID iid,void** out) override{
        if(outer)return CLASS_E_NOAGGREGATION;
        try{
            auto obj=new Tip;
            HRESULT hr=obj->QueryInterface(iid,out);obj->Release();return hr;
        }catch(...){return E_OUTOFMEMORY;}
    }
    HRESULT STDMETHODCALLTYPE LockServer(BOOL lock) override{objects+=(lock?1:-1);return S_OK;}
};
extern "C" HRESULT WINAPI DllGetClassObject(REFCLSID cls,REFIID iid,void** out){
    if(cls!=EchoClass)return CLASS_E_CLASSNOTAVAILABLE;
    auto f=new(std::nothrow) Factory;
    if(!f)return E_OUTOFMEMORY;
    HRESULT hr=f->QueryInterface(iid,out);f->Release();return hr;
}
extern "C" HRESULT WINAPI DllCanUnloadNow(){return objects==0?S_OK:S_FALSE;}
#include "register.inc"
