// Windows rejects AdviseKeyEventSink for unregistered test profiles. Only keyboard dispatch
// is substituted; the TSF document, edit session and insertion object are real.
struct LocalKeys final:ITfThreadMgr,ITfKeystrokeMgr {
    ULONG refs=1;
    ComPtr<ITfKeyEventSink> attached;
    ULONG STDMETHODCALLTYPE AddRef() override{return ++refs;}
    ULONG STDMETHODCALLTYPE Release() override{return --refs;}
    METHOD QueryInterface(REFIID i,void**v) override{
#if defined(ECHO_SPACE_DIAGNOSTICS) && defined(ECHO_SOLO_SMOKE)
        // For document-focus tests, subscribe to the real TSF manager's events.
        if(i==__uuidof(ITfSource)&&actual&&GetEnvironmentVariableW(L"ECHO_EDIT_REPLAY",nullptr,0))
            return actual->QueryInterface(i,v);
#endif
        if(i==__uuidof(ITfKeystrokeMgr))*v=static_cast<ITfKeystrokeMgr*>(this);
        else if(i==__uuidof(ITfThreadMgr)||i==IID_IUnknown)*v=static_cast<ITfThreadMgr*>(this);
        else{*v=nullptr;return E_NOINTERFACE;}
        AddRef();return S_OK;
    }
    METHOD AdviseKeyEventSink(TfClientId,ITfKeyEventSink* s,BOOL) override{attached=s;return S_OK;}
    METHOD UnadviseKeyEventSink(TfClientId) override{attached.Reset();return S_OK;}
#define STUB(name,args) METHOD name args override{return E_NOTIMPL;}
    STUB(Activate,(TfClientId*))
    STUB(Deactivate,())
    STUB(CreateDocumentMgr,(ITfDocumentMgr**))
    STUB(EnumDocumentMgrs,(IEnumTfDocumentMgrs**))
    ITfThreadMgr* actual=nullptr;
    METHOD GetFocus(ITfDocumentMgr** doc) override{return actual->GetFocus(doc);}
    STUB(SetFocus,(ITfDocumentMgr*))
    STUB(AssociateFocus,(HWND,ITfDocumentMgr*,ITfDocumentMgr**))
    STUB(IsThreadFocus,(BOOL*))
    STUB(GetFunctionProvider,(REFCLSID,ITfFunctionProvider**))
    STUB(EnumFunctionProviders,(IEnumTfFunctionProviders**))
    STUB(GetGlobalCompartment,(ITfCompartmentMgr**))
    STUB(GetForeground,(CLSID*))
    STUB(TestKeyDown,(WPARAM,LPARAM,BOOL*))
    STUB(TestKeyUp,(WPARAM,LPARAM,BOOL*))
    STUB(KeyDown,(WPARAM,LPARAM,BOOL*))
    STUB(KeyUp,(WPARAM,LPARAM,BOOL*))
    STUB(GetPreservedKey,(ITfContext*,const TF_PRESERVEDKEY*,GUID*))
    STUB(IsPreservedKey,(REFGUID,const TF_PRESERVEDKEY*,BOOL*))
    STUB(PreserveKey,(TfClientId,REFGUID,const TF_PRESERVEDKEY*,const WCHAR*,ULONG))
    STUB(UnpreserveKey,(REFGUID,const TF_PRESERVEDKEY*))
    STUB(SetPreservedKeyDescription,(REFGUID,const WCHAR*,ULONG))
    STUB(GetPreservedKeyDescription,(REFGUID,BSTR*))
    STUB(SimulatePreservedKey,(ITfContext*,REFGUID,BOOL*))
};
