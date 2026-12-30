// This fixture uses only the current test document and fixed Latin input.
// Return commits raw spelling, independent of model loading or ranking.
ComPtr<ITfDocumentMgr> other;
CHECK(tm->CreateDocumentMgr(&other));
ComPtr<Store> second;second.Attach(new Store);
second->window=store->window;
ComPtr<ITfContext> alternate;
TfEditCookie otherCookie{};
CHECK(other->CreateContext(tid,0,second.Get(),&alternate,&otherCookie));
CHECK(other->Push(alternate.Get()));
auto visible=[](){
    HWND h=nullptr;
    EnumThreadWindows(GetCurrentThreadId(),findPopup,reinterpret_cast<LPARAM>(&h));
    return !!h;
};
wchar_t wait[12]={};
REQUIRE(GetEnvironmentVariableW(L"ECHO_FIRST_FOCUS",wait,12)<12);
DWORD idle=std::min<DWORD>(130000,wcstoul(wait,nullptr,10));
enum Scenario { Duplicate, Layout, NoEvent, AtStart, Multi, Moved, Selected,
    Lost, TextAndCaret, TextOnly, DifferentDoc, Nonempty, NewFocus, End };
int errors=0;
for(int which=0;which<End;++which){
    clearContext();
    CHECK(tm->SetFocus(other.Get()));
    if(which==Duplicate&&idle){printf("Idle %lu ms\n",idle);pump(idle);}
    CHECK(tm->SetFocus(doc.Get()));
    CHECK(keys->OnSetFocus(TRUE));
    const LONG prev=LONG(store->value.size());
    store->value=L"ab";
    store->a=store->b=which==AtStart?0:2;
    if(which==Nonempty)store->a=1;
    TS_TEXTCHANGE init={0,prev,2};
    CHECK(store->sink->OnTextChange(0,&init));
    CHECK(store->sink->OnSelectionChange());
    REQUIRE(key('N')&&visible());
    if(which==Multi)REQUIRE(key('I'));
    const auto reads=store->readSessionTexts;
    if(which==Layout)CHECK(store->sink->OnLayoutChange(TS_LC_CHANGE,1));
    else if(which==Lost){
        CHECK(keys->OnSetFocus(FALSE));
        CHECK(keys->OnSetFocus(TRUE));
    }else if(which==DifferentDoc){
        CHECK(tm->SetFocus(other.Get()));
        CHECK(store->sink->OnSelectionChange());
        CHECK(tm->SetFocus(doc.Get()));
    }else if(which==NewFocus){
        CHECK(tm->SetFocus(other.Get()));
        CHECK(keys->OnSetFocus(FALSE));
        CHECK(tm->SetFocus(doc.Get()));
        CHECK(keys->OnSetFocus(TRUE));
    }else if(which!=NoEvent){
        if(which==Moved)store->a=store->b=0;
        if(which==Selected)store->a=1;
        if(which==TextOnly||which==TextAndCaret){
            store->value[0]=L'c';
            TS_TEXTCHANGE delta={0,1,1};
            CHECK(store->sink->OnTextChange(0,&delta));
        }
        if(which!=TextOnly)CHECK(store->sink->OnSelectionChange());
        if(which==Multi)CHECK(store->sink->OnSelectionChange());
    }
    if(which!=AtStart)pump(48);
    REQUIRE(store->readSessionTexts==reads);
    const bool shown=visible();
    const bool keep=which<=Multi;
    auto expected=store->value;
    expected.replace(store->a,store->b-store->a,keep?(which==Multi?L"nia":L"ni"):L"i");
    REQUIRE(key(which==Multi?'A':'I')&&key(VK_RETURN));
    bool ok=shown==keep&&store->value==expected&&second->value.empty();
    if(!ok)++errors;
    printf("FOCUS case=%d keep=%d visible=%d spelling=%d\n",which,int(keep),int(shown),int(store->value==expected));
}
clearContext();
other->Pop(TF_POPF_ALL);
alternate.Reset();other.Reset();second.Reset();
REQUIRE(!errors);
printf("PASS duplicate selection, focus, text and caret changes\n");
