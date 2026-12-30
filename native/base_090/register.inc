static constexpr wchar_t key[]=L"SOFTWARE\\Classes\\CLSID\\{CBDF6A87-045A-443A-9242-75B1944E87DA}";
static HRESULT registration(bool install){
    wchar_t path[1024]={};
    DWORD len=GetModuleFileNameW(module,path,1024);
    if(!len||len>=1024)return E_FAIL;
    HRESULT hr=S_OK;
    if(install){
        HKEY root=nullptr;
        LONG err=RegCreateKeyExW(HKEY_LOCAL_MACHINE,key,0,nullptr,0,KEY_WRITE,nullptr,&root,nullptr);
        if(err)return HRESULT_FROM_WIN32(err);
        const wchar_t model[]=L"Apartment",title[]=L"Echo IME";
        err=RegSetValueExW(root,nullptr,0,REG_SZ,(BYTE*)title,sizeof(title));
        if(!err)err=RegSetKeyValueW(root,L"InprocServer32",nullptr,REG_SZ,path,(len+1)*sizeof(wchar_t));
        if(!err)err=RegSetKeyValueW(root,L"InprocServer32",L"ThreadingModel",REG_SZ,model,sizeof(model));
        RegCloseKey(root);
        if(err)return HRESULT_FROM_WIN32(err);
    }
#ifdef _WIN64
    ComPtr<ITfInputProcessorProfileMgr> profiles;
    ComPtr<ITfCategoryMgr> cats;
    hr=CoCreateInstance(CLSID_TF_InputProcessorProfiles,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&profiles));
    if(SUCCEEDED(hr))hr=CoCreateInstance(CLSID_TF_CategoryMgr,nullptr,CLSCTX_INPROC_SERVER,IID_PPV_ARGS(&cats));
    if(SUCCEEDED(hr)){
        if(install){
            const wchar_t desc[]=L"Echo 回声拼音";
            hr=profiles->RegisterProfile(EchoClass,Chinese,EchoProfile,desc,ARRAYSIZE(desc)-1,path,len,0,nullptr,0,FALSE,0);
            if(SUCCEEDED(hr))hr=cats->RegisterCategory(EchoClass,GUID_TFCAT_TIP_KEYBOARD,EchoClass);
        }else{
            hr=profiles->UnregisterProfile(EchoClass,Chinese,EchoProfile,0);
            cats->UnregisterCategory(EchoClass,GUID_TFCAT_TIP_KEYBOARD,EchoClass);
        }
    }
#endif
    if(!install||FAILED(hr)){
        LONG err=RegDeleteTreeW(HKEY_LOCAL_MACHINE,key);
        if(err&&err!=ERROR_FILE_NOT_FOUND)return HRESULT_FROM_WIN32(err);
    }
    return hr;
}
static HRESULT change(bool install){
    HRESULT init=CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
    HRESULT result=registration(install);
    if(SUCCEEDED(init))CoUninitialize();
    return result;
}
extern "C" HRESULT WINAPI DllRegisterServer(){return change(true);}
extern "C" HRESULT WINAPI DllUnregisterServer(){return change(false);}
