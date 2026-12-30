#pragma once
// Activate only in this test process. The user profile and session defaults stay intact.
inline HRESULT activateForTest(ITfInputProcessorProfileMgr* profiles,const TF_INPUTPROCESSORPROFILE& initial) {
    const DWORD flags=TF_IPPMF_FORPROCESS|TF_IPPMF_DONTCARECURRENTINPUTLANGUAGE;
    if(initial.clsid==EchoClass && initial.guidProfile==EchoProfile)return S_OK;
    HRESULT hr=profiles->ActivateProfile(TF_PROFILETYPE_INPUTPROCESSOR,Chinese,EchoClass,EchoProfile,nullptr,flags);
    pump(250);
    return hr;
}
