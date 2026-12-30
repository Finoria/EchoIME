#pragma once

// Anchor a live spelling to a collapsed TSF selection. Store only its position
// and window, never an ITfRange that could follow edits or user text.
struct CompositionCaret {
    LONG offset=-1;
    HWND window=nullptr;

    static LONG position(const TF_SELECTION& selection){
        if(!selection.range||selection.style.fInterimChar)return -1;
        ComPtr<ITfRangeACP> acp;
        LONG start=-1,length=-1;
        if(FAILED(selection.range->QueryInterface(IID_PPV_ARGS(&acp)))||!acp||
           acp->GetExtent(&start,&length)!=S_OK||length!=0)return -1;
        return start;
    }
    bool unchanged(ITfThreadMgr* mgr,ITfContext* ctx,TfEditCookie ec) const {
        if(offset<0||!window||!mgr||!ctx)return false;
        ComPtr<ITfDocumentMgr> doc;
        ComPtr<ITfContext> top;
        ComPtr<ITfContextView> view;
        HWND hwnd=nullptr;
        if(FAILED(mgr->GetFocus(&doc))||!doc||FAILED(doc->GetTop(&top))||top.Get()!=ctx||
           FAILED(ctx->GetActiveView(&view))||!view)return false;
        view->GetWnd(&hwnd);
        if((hwnd?hwnd:GetFocus())!=window||unsafeControl(window)||unsafeControl(GetFocus()))return false;
        TF_SELECTION current{};
        ULONG count=0;
        HRESULT hr=ctx->GetSelection(ec,TF_DEFAULT_SELECTION,1,&current,&count);
        ComPtr<ITfRange> owned;
        owned.Attach(current.range);
        return hr==S_OK&&count==1&&position(current)==offset;
    }
};

// Hosts can re-announce the same caret when an edit field gets focus.
// Even at the same position, a real text update invalidates the composition.
static bool invalidatesInput(ITfEditRecord* rec,ITfThreadMgr* mgr,ITfContext* ctx,
                             TfEditCookie ec,const CompositionCaret* caret){
    BOOL changed=FALSE;
    if(!rec||rec->GetSelectionStatus(&changed)!=S_OK)return true;
    if(changed&&!caret)return true;
    ComPtr<IEnumTfRanges> updates;
    ComPtr<ITfRange> first;
    ULONG fetched=0;
    if(rec->GetTextAndPropertyUpdates(TF_GTP_INCL_TEXT,nullptr,0,&updates)!=S_OK||
       !updates||updates->Next(1,&first,&fetched)!=S_FALSE||fetched)return true;
    return changed&&!caret->unchanged(mgr,ctx,ec);
}
