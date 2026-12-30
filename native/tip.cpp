#include "common.h"
#include <new>
#ifdef ECHO_SPACE_DIAGNOSTICS
#include <cstdio>
#define SPACE_REASON(reason) do { rejection=reason; } while(false)
#else
#define SPACE_REASON(reason) ((void)0)
#endif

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

#include "composition_caret.h"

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
    CompositionCaret caret;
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
            caret={CompositionCaret::position(s),hwnd?hwnd:GetFocus()};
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
    CompositionCaret caret;
    int page=0,wheel=0;
    bool chinese=true,shift=false,writing=false,advised=false;
    ULONGLONG since=0;
    bool deferredDictionary=false;
    bool swallowed[256]{};

    static LRESULT CALLBACK WindowProc(HWND h,UINT msg,WPARAM w,LPARAM l){
        auto self=reinterpret_cast<Tip*>(GetWindowLongPtrW(h,GWLP_USERDATA));
        if(!self)return DefWindowProcW(h,msg,w,l);
#if defined(ECHO_SPACE_DIAGNOSTICS) && defined(ECHO_SOLO_SMOKE)
        // Compare only the two fixed test fixtures. Never expose candidate text.
        if(msg==WM_APP+54){
            const size_t slot=w==2?1:0;
            if(!self->hasPaintedPage()||slot>=self->paintedWords.size())return 0;
            return self->paintedWords[slot]==(slot?L"我想喝杯咖啡":L"我今天")?1:2;
        }
        // The synthetic client uses this window's own DPI-adjusted geometry.
        if(msg==WM_APP+53){
            for(const auto& hit:self->hits)if(hit.id==int(l)){
                const RECT& r=hit.area;
                return MAKELPARAM((r.left+r.right)/2,(r.top+r.bottom)/2);
            }
            return 0;
        }
#endif
        if(msg==WM_TIMER && w==11){
            try{
                // Some hosts change the active document without a focus callback.
                // Check only while the candidate window is active or awaiting a reply.
                if(self->channel.waiting||IsWindowVisible(h)){
                    if(!self->hasDocumentFocus())self->releaseFocus();
                    else self->tick();
                }
            }catch(...){self->reset();}
            return 0;
        }
        if(msg==WM_ERASEBKGND)return 1;
        if(msg==WM_PAINT){self->paint();return 0;}
        if(msg==WM_NCHITTEST)return HTCLIENT;
        if(msg==WM_MOUSEWHEEL && !self->raw.empty() && (self->channel.words.size()>6||self->waitingPage())){
            try{
                if(self->discardStaleFrame())return 0;
                self->wheel+=GET_WHEEL_DELTA_WPARAM(w);
                int steps=self->wheel/WHEEL_DELTA;
                self->wheel%=WHEEL_DELTA;
                if(steps)self->turn(-steps,true);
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
        paintedHits.clear();
        if(popup){KillTimer(popup,11);ShowWindow(popup,SW_HIDE);}
    }
#ifdef ECHO_SPACE_DIAGNOSTICS
    const char* rejection="none";
    unsigned resetLine=0;
    void reset(bool all=true,unsigned line=__builtin_LINE()){
        if(!raw.empty())resetLine=line;
#else
    void reset(bool all=true){
#endif
        deferredDictionary=fallbackUnpainted=false;
        caret={};
        hide();paintedWords.clear();raw.clear();accepted.clear();page=0;channel.clear();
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
    bool hasDocumentFocus() const {
        ComPtr<ITfDocumentMgr> doc;
        ComPtr<ITfContext> top;
        return mgr&&context&&SUCCEEDED(mgr->GetFocus(&doc))&&doc&&
            SUCCEEDED(doc->GetTop(&top))&&top&&top.Get()==context.Get();
    }
#include "popup.inc"
    bool policyChanged(){
        if(!channel.refreshPolicy())return false;
        reset();return true;
    }
    bool expirePending(){
        // After a stalled UI thread, a queued final reply would clear waiting.
        // Check its deadline before polling or acting on a provisional list.
        if(!channel.waiting||GetTickCount64()-since<=3500)return false;
        reset();channel.disconnect();
        return true;
    }
    // Never reconnect a painted choice to a replacement service. Only a
    // fresh keyboard request may establish a new session.
    bool discardStaleFrame(){
        if(!channel.connected()){
            reset();channel.disconnect();return true;
        }
        return expirePending()||policyChanged();
    }
    void tick(bool keepVisible=false){
        if(!channel.waiting||keepVisible){
            discardStaleFrame();return;
        }
        if(expirePending()||policyChanged())return;
        if(channel.poll()||deferredDictionary){
            if(channel.pipe==INVALID_HANDLE_VALUE){reset();return;}
            // The provisional list often changes on the next timer tick. Give
            // ranking a short head start without delaying a ranked response,
            // blocking the UI thread or discarding the slow-model fallback.
            deferredDictionary=channel.stage==L'D' && !raw.empty() &&
                !page && GetTickCount64()-since<48;
            if(deferredDictionary)return;
            if(!accepted.empty()){
                if(!channel.parts.empty()&&channel.parts.front()==accepted)
                    channel.parts.erase(channel.parts.begin());
                else channel.parts.clear();
                channel.words.clear();
                if(!channel.waiting)accepted.clear();
            }
            resolvePage(true);
            draw();
        }
    }
    bool edit(ITfContext* ctx,const wstring& text,wstring* nearby=nullptr){
        if(!ctx||!id)return false;
        ComPtr<Edit> task;task.Attach(new Edit(ctx,text));
        task->readContext=nearby&&channel.wantsContext();
        HRESULT result=E_FAIL;
        writing=true;
        HRESULT hr=ctx->RequestEditSession(id,task.Get(),TF_ES_SYNC|(text.empty()?TF_ES_READ:TF_ES_READWRITE),&result);
        writing=false;
#ifdef ECHO_SPACE_DIAGNOSTICS
        if(FAILED(hr)||FAILED(result)||!task->allow){
            rejection=task->allow?"edit-failed":"edit-denied";
            printf("EDIT failure hr=%lx result=%lx allowed=%d\n",hr,result,int(task->allow));
        }
#endif
        if(FAILED(hr)||FAILED(result)||!task->allow)return false;
        anchor=task->rect;
        caret=task->caret;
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
        paintedWords.clear();raw.clear();page=wheel=0;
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
    // Tab takes one segment. A pointer can take all segments up to the
    // clicked one. Both paths must report the same first-word selection.
    bool acceptParts(ITfContext* ctx,size_t count){
        if(!count||count>channel.parts.size())return false;
        const bool tail=raw.empty();
        const auto serial=channel.serial;
        const auto prefix=tail?0:channel.parts.front().size();
        const bool first=!tail&&!channel.words.empty()&&channel.words.front()==channel.parts.front();
        wstring text;
        for(size_t i=0;i<count;++i)text+=channel.parts[i];
        if(!edit(ctx,text)){reset();return false;}
        // Editing may synchronously change focus or revoke the old request.
        if(policyChanged()||serial!=channel.serial||count>channel.parts.size())return true;
        channel.committed(tail?2:0,text,prefix);
        if(first)channel.selected(0);
        channel.parts.erase(channel.parts.begin(),channel.parts.begin()+count);
        channel.words.clear();raw.clear();accepted.clear();
        if(channel.parts.empty()&&(tail||count>1))continueFrom(ctx,text,false);
        else draw();
        return true;
    }
    bool request(ITfContext* ctx){
        paintedWords.clear();page=wheel=0;accepted.clear();
        wstring nearby;
        if(!edit(ctx,L"",&nearby)||!channel.send(raw,history+nearby)){reset();return false;}
        deferredDictionary=fallbackUnpainted=false;since=GetTickCount64();draw();return true;
    }
    static SHORT modifierState(int vk){
#ifdef ECHO_SPACE_DIAGNOSTICS
        // Only the isolated stress harness sets this process-local fixture.
        wchar_t mode[2]={};
        if(GetEnvironmentVariableW(L"ECHO_TEST_MODIFIER",mode,2)==1){
            if(mode[0]==L'N')return 0;
            if(mode[0]==L'C')return vk==VK_CONTROL?SHORT(-32768):0;
            if(mode[0]==L'S')return vk==VK_SHIFT?SHORT(-32768):0;
        }
#endif
        return GetKeyState(vk);
    }
    static bool pressed(int vk){return (modifierState(vk)&0x8000)!=0;}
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
        if(auto hwnd=GetFocus();hwnd && GetPropW(GetAncestor(hwnd,GA_ROOT),L"EchoRawPinyin")){SPACE_REASON("preview");return false;}
        if(!chinese){SPACE_REASON("english");return false;}
        if(pressed(VK_CONTROL)){SPACE_REASON("ctrl");return false;}
        if(pressed(VK_MENU)){SPACE_REASON("alt");return false;}
        if(pressed(VK_LWIN)||pressed(VK_RWIN)){SPACE_REASON("win");return false;}
        if(modifierState(VK_CAPITAL)&1){SPACE_REASON("caps");return false;}
        if(!mark(k).empty())return true;
        if(pressed(VK_SHIFT)){SPACE_REASON("shift");return false;}
        if(k>='A'&&k<='Z')return true;
        if(k==VK_ESCAPE&&!accepted.empty())return true;
        if(k==VK_TAB||k==VK_ESCAPE)return !raw.empty()||!channel.parts.empty();
        if(raw.empty()){SPACE_REASON("no-composition");return false;}
        return k==VK_LEFT||k==VK_RIGHT||k==VK_BACK||k==VK_RETURN||k==VK_SPACE||k==VK_OEM_7||k==VK_OEM_MINUS||
            k==VK_OEM_PLUS||k==VK_PRIOR||k==VK_NEXT||(k>='1'&&k<='6');
    }
    bool down(ITfContext* ctx,WPARAM k){
        select(ctx);
        expirePending();
        if(k==VK_SHIFT){shift=true;return false;}
        shift=false;
        if(!handles(k)){reset();return false;}
        // Punctuation also commits the visible first choice. Never replace it
        // with a queued ranking, or treat shifted punctuation as a digit.
        const wstring punctuation=mark(k);
        const bool digit=punctuation.empty()&&k>='1'&&k<='6';
        const bool pick=digit||k==VK_SPACE||(!raw.empty()&&(k==VK_TAB||!punctuation.empty()));
        const size_t slot=digit?size_t(k-'1'):0u;
        tick(pick&&hasPaintedPage());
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
        // A missing page may have been clamped by tick() or by a prior timer.
        // Never apply a pending selection to the unseen fallback.
        if(fallbackUnpainted&&(pick||k==VK_TAB))return true;
        // A final reply may have replaced the segments before WM_PAINT. While
        // the previous list remains visible, Tab selects its first word.
        // After that word is committed, consecutive Tabs can consume tails
        // immediately, without waiting for a repaint between segments.
        if(k==VK_TAB&&!page&&!channel.parts.empty()&&
           (!hasPaintedPage()||layoutPainted))return acceptParts(ctx,1);
        wstring chosen;
        size_t index=0;
        wchar_t displayedStage=0;
        if(pick&&hasPaintedPage()&&!raw.empty()){
            if(slot>=paintedWords.size())return true;
            index=paintedPage*6u+slot;
            chosen=paintedWords[slot];
            displayedStage=paintedStage;
        }else if(!raw.empty()){
            // Bound the wait on an immediate selection. Never insert a late answer automatically.
            // A selection key can arrive before the provisional dictionary
            // page has ever been painted. Do not commit that unseen order.
            const auto pendingPage=[&](){
                return waitingPage() || fallbackUnpainted ||
                    (pick && channel.stage==L'D' && !hasPaintedPage());
            };
            for(unsigned i=0;channel.waiting&&i<10&&(channel.words.empty()||pendingPage());i++){
                Sleep(2);tick();
            }
            if(pendingPage()||raw.empty()){
#ifdef ECHO_SPACE_DIAGNOSTICS
                printf("COMMIT deferred waiting=%d initial=%d composing=%d pagePending=%d\n",
                    channel.waiting,channel.stage==L'D',!raw.empty(),waitingPage());
#endif
                return true;
            }
            index=page*6+slot;
            if(index>=channel.words.size()){
#ifdef ECHO_SPACE_DIAGNOSTICS
                printf("COMMIT skipped waiting=%d candidates=%zu page=%d\n",channel.waiting,channel.words.size(),page);
#endif
                return true;
            }
            chosen=channel.words[index];
        }
        if(chosen.empty()&&punctuation.empty())return false;
        if(!edit(ctx,chosen+punctuation)){reset();return false;}
        if(!chosen.empty()){channel.committed(index?1:0,chosen,chosen.size());channel.selected(index,displayedStage);}
        if(!chosen.empty()&&punctuation.empty()&&channel.follow){
            continueFrom(ctx,chosen,true);
        }else if(k==VK_TAB&&channel.waiting&&page==0){
            accepted=chosen;paintedWords.clear();raw.clear();channel.words.clear();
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
#ifdef ECHO_SPACE_DIAGNOSTICS
        const bool changed=c!=context.Get();
        const bool composing=!raw.empty();
        // Snapshot before handles() or select() can clear the composition.
        const int priorPage=page+1;
        const size_t priorCount=channel.words.size();
        const bool priorWaiting=channel.waiting;
        rejection="exception";
#endif
        try{
            if(c!=context.Get())select(c);
            expirePending();
            if(key!=VK_SHIFT)shift=false;
            if(key==VK_SHIFT)shift=true;
            else if(handles(key)){
                const bool unsafe=unsafeControl(GetFocus());
                *eat=!unsafe&&channel.connect();
                if(!*eat){
#ifdef ECHO_SPACE_DIAGNOSTICS
                    rejection=unsafe?"protected":"pipe";
#endif
                    reset();
                }else if(policyChanged()){
                    *eat=handles(key);
#ifdef ECHO_SPACE_DIAGNOSTICS
                    // Keep the second check's actual rejection (e.g. Ctrl).
                    if(!*eat){
                        printf("POLICY recheck reason=%s\n",rejection);
                        if(!strcmp(rejection,"no-composition"))rejection="policy";
                    }
#endif
                }
            }
            else reset();
        }catch(...){reset();}
#ifdef ECHO_SPACE_DIAGNOSTICS
        if((key==VK_LEFT || key==VK_RIGHT) && !*eat){
            printf("ARROW test direction=%s reason=%s composing=%d changed=%d resetLine=%u waiting=%d page=%d count=%zu\n",
                   key==VK_LEFT?"left":"right",rejection,composing,changed,resetLine,priorWaiting,priorPage,priorCount);
            fflush(stdout);
        }
        if(key>='A' && key<='Z' && !*eat)
            printf("LETTER test reason=%s composing=%d changed=%d resetLine=%u\n",rejection,composing,changed,resetLine);
        if(key>='1' && key<='6' && !*eat)
            printf("DIGIT test reason=%s composing=%d changed=%d resetLine=%u\n",rejection,composing,changed,resetLine);
        if(key==VK_SPACE && !*eat){
            printf("SPACE reason=%s composing=%d contextChanged=%d resetLine=%u\n",
                   rejection,composing,changed,resetLine);
            fflush(stdout);
        }
#endif
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnTestKeyUp(ITfContext*,WPARAM key,LPARAM,BOOL* eat) override{
        *eat=(key==VK_SHIFT&&shift)||(key<256&&swallowed[key]);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnKeyDown(ITfContext* c,WPARAM key,LPARAM,BOOL* eat) override{
        *eat=FALSE;
#ifdef ECHO_SPACE_DIAGNOSTICS
        rejection="down-not-handled";
#endif
        try{*eat=down(c,key);}catch(...){SPACE_REASON("exception");reset();}
#ifdef ECHO_SPACE_DIAGNOSTICS
        if((key==VK_LEFT || key==VK_RIGHT) && !*eat){
            printf("ARROW down direction=%s reason=%s resetLine=%u waiting=%d page=%d count=%zu\n",
                   key==VK_LEFT?"left":"right",rejection,resetLine,channel.waiting,page+1,channel.words.size());
            fflush(stdout);
        }
        if(!*eat && (key==VK_SPACE || (key>='A'&&key<='Z')))
            printf("%s down reason=%s resetLine=%u\n",key==VK_SPACE?"SPACE":"LETTER",rejection,resetLine);
        if(key>='1' && key<='6' && !*eat)
            printf("DIGIT down reason=%s resetLine=%u\n",rejection,resetLine);
#endif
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
    HRESULT STDMETHODCALLTYPE OnEndEdit(ITfContext* ctx,TfEditCookie ec,ITfEditRecord* rec) override{
        if(writing||ctx!=context.Get())return S_OK;
        if(raw.empty()&&accepted.empty()&&history.empty()&&channel.parts.empty()&&!channel.waiting)
            return S_OK;
        if(invalidatesInput(rec,mgr.Get(),ctx,ec,raw.empty()?nullptr:&caret))reset();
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
