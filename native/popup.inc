    // All geometry and input handling are confined to this thread's non-activating window.
    struct Hit { RECT area; int id; };
    struct Glyph { RECT area; wstring text; COLORREF color; int style; };
    vector<Hit> hits,paintedHits;
    bool layoutPainted=false;
    vector<Glyph> texts;
    HFONT fonts[3]{};
    int dpi=0,point=0,face=-1,windowW=0,windowH=0,separator=0;
    RECT badge{};
    wstring lastCounter;
    COLORREF paper=0,edge=0;
    int unit(int v)const{return MulDiv(v,dpi,96);}
    void releaseFonts(){
        for(auto& f:fonts){if(f)DeleteObject(f);f=nullptr;}
    }
    void ensureFonts(){
        int actual=int(GetDpiForWindow(popup));
        if(actual<72)actual=96;
        if(actual==dpi&&point==channel.points&&face==channel.face&&fonts[0])return;
        releaseFonts();
        dpi=actual; point=channel.points;face=channel.face;
        const wchar_t* families[]={L"Microsoft YaHei UI",L"Microsoft YaHei",L"SimSun"};
        for(int i=0;i<3;++i){
            fonts[i]=CreateFontW(-MulDiv(point-(i==2?2:0),dpi,72),0,0,0,i==1?FW_SEMIBOLD:FW_NORMAL,
                0,0,0,DEFAULT_CHARSET,0,0,CLEARTYPE_QUALITY,0,i==2?L"Segoe UI":families[face]);
        }
    }
    int widthOf(HDC dc,const wstring& s,int style){
        auto old=SelectObject(dc,fonts[style]);
        SIZE sz{};
        GetTextExtentPoint32W(dc,s.c_str(),int(s.size()),&sz);
        SelectObject(dc,old);
        return sz.cx;
    }
    static constexpr int prevPage=-100,nextPage=-101;
    bool fallbackUnpainted=false;
    bool waitingPage() const {
        return channel.waiting && page>0 && size_t(page)*6>=channel.words.size();
    }
    void resolvePage(bool fromReply=false){
        // While ranking, expose the requested page, not a different page's slots.
        const int last=channel.words.empty()?0:int((channel.words.size()-1)/6);
        if(!channel.waiting && page>last){
            if(fromReply)fallbackUnpainted=true;
            page=last;
        }
    }
    void turn(int delta,bool mouse=false){
        if(raw.empty())return;
        const int previous=page;
        // The broker exposes at most 60 candidates in groups of six.
        page=std::clamp(page+delta,0,9);
        resolvePage();
        if(page!=previous){
            draw();
            // A second pointer event can arrive before the next WM_PAINT.
            if(mouse&&popup)UpdateWindow(popup);
        }
    }
    void layout(int maxW){
        ensureFonts();
        bool dark=channel.theme==1;
        if(channel.theme==2){
            DWORD light=1,n=sizeof(light);
            RegGetValueW(HKEY_CURRENT_USER,L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
                         L"AppsUseLightTheme",RRF_RT_REG_DWORD,nullptr,&light,&n);
            dark=light==0;
        }
        paper=dark?RGB(32,35,41):RGB(255,255,255);
        edge=dark?RGB(70,77,89):RGB(209,218,228);
        const auto ink=dark?RGB(244,247,252):RGB(25,36,52);
        const auto blue=dark?RGB(135,181,255):RGB(25,93,204);
        const auto muted=dark?RGB(185,196,211):RGB(86,102,123);
        HDC dc=GetDC(popup);
        texts.clear(); hits.clear();separator=0;badge={};
        int pad=unit(13),line=MulDiv(point,dpi,72)+unit(11),gap=unit(17);
        int x=pad,y=unit(6),right=unit(135);
        const int last=maxW-pad;
        auto add=[&](const wstring& s,COLORREF color,int style,int limit){
            int w=std::max(1,std::min(widthOf(dc,s,style)+unit(2),limit));
            texts.push_back({{x,y,x+w,y+line},s,color,style});
            x+=w;right=std::max(right,x);
        };
        const int top=y;
        wstring counter;
        if(!raw.empty()){
            const int pages=int((channel.words.size()+5)/6);
            if(waitingPage())counter=std::to_wstring(page+1)+L" / …";
            else if(pages>1)counter=std::to_wstring(page+1)+L" / "+std::to_wstring(pages);
            int reserve=counter.empty()?0:gap+2*line+widthOf(dc,counter,2)+unit(4);
            add(channel.label.empty()?raw:channel.label,muted,0,last-pad-reserve);
            right=std::max(right,x+reserve);
            x=pad;y+=line;
            if(waitingPage())add(L"正在查找候选…",muted,0,last-pad);
            else if(channel.words.empty())add(channel.waiting?L"…":L"Enter  原样输入",muted,0,last-pad);
            for(size_t i=page*6;i<channel.words.size()&&i<page*6+6u;i++){
                bool first=i%6==0;
                int style=first?1:0;
                if(x>pad&&x+widthOf(dc,channel.words[i],style)+unit(24)>last){x=pad;y+=line;}
                int start=x;
                add(std::to_wstring(i%6+1),first?blue:muted,2,unit(20));
                x+=unit(4);
                add(channel.words[i],first?blue:ink,style,last-x);
                hits.push_back({{start-unit(4),y,x+unit(4),y+line},int(i)+1});
                x+=gap;
            }
            y+=line;
        }
        if(!channel.parts.empty()&&!page){
            if(!raw.empty()){separator=y+unit(5);y+=unit(10);}
            x=pad+unit(6);
            add(L"Tab",blue,2,unit(50));
            badge={pad,y+unit(2),x+unit(6),y+line-unit(2)};
            hits.push_back({badge,-1});
            x+=gap;
            for(size_t i=0;i<channel.parts.size();i++){
                if(x+widthOf(dc,channel.parts[i],0)+unit(25)>last){x=pad;y+=line;}
                if(i&&x>pad){add(L"│",muted,2,unit(16));x+=unit(9);}
                int start=x;
                add(channel.parts[i],i?ink:blue,0,last-x);
                hits.push_back({{start-unit(3),y,x+unit(3),y+line},-int(i)-1});
                x+=unit(10);
            }
            y+=line;
        }
        if(!counter.empty()){
            int endY=y; y=top;
            x=right-2*line-widthOf(dc,counter,2)-unit(4);
            auto arrow=[&](const wstring& s,int id,bool enabled){
                if(enabled)hits.push_back({{x,y,x+line,y+line},id});
                int left=x+(line-widthOf(dc,s,1))/2;
                texts.push_back({{left,y,x+line,y+line},s,enabled?blue:edge,1});
                x+=line;
            };
            arrow(L"‹",prevPage,page>0);
            add(counter,muted,2,unit(90));
            arrow(L"›",nextPage,(page+1)*6u<channel.words.size());
            y=endY;
        }
        if(counter!=lastCounter){
            lastCounter=counter;
            SetWindowTextW(popup,counter.c_str());
        }
        ReleaseDC(popup,dc);
        windowW=std::min(maxW,right+pad);
        windowH=y+unit(7);
    }
    // Keep only the six visible choices for this composition. A timer can
    // deliver another ranking after layout but before the next WM_PAINT.
    vector<wstring> paintedWords;
    DWORD paintedSerial=0;
    wchar_t paintedStage=0;
    int paintedPage=0;
    bool hasPaintedPage() const {
        return !paintedWords.empty() && paintedSerial==channel.serial &&
            paintedPage==page && popup && IsWindowVisible(popup);
    }
    void paint(){
        PAINTSTRUCT ps{};
        HDC screen=BeginPaint(popup,&ps);
        RECT bounds{};GetClientRect(popup,&bounds);
        HDC dc=CreateCompatibleDC(screen);
        auto bitmap=CreateCompatibleBitmap(screen,bounds.right,bounds.bottom);
        auto prev=SelectObject(dc,bitmap);
        HBRUSH bg=CreateSolidBrush(paper),border=CreateSolidBrush(edge);
        FillRect(dc,&bounds,bg);FrameRect(dc,&bounds,border);
        if(separator){
            RECT r{unit(12),separator,bounds.right-unit(12),separator+1};
            FillRect(dc,&r,border);
        }
        if(badge.right)FrameRect(dc,&badge,border);
        SetBkMode(dc,TRANSPARENT);
        for(auto& glyph:texts){
            auto old=SelectObject(dc,fonts[glyph.style]);
            SetTextColor(dc,glyph.color);
            RECT r=glyph.area;
            DrawTextW(dc,glyph.text.c_str(),-1,&r,DT_NOPREFIX|DT_SINGLELINE|DT_VCENTER|DT_END_ELLIPSIS);
            SelectObject(dc,old);
        }
        const bool painted=!!BitBlt(screen,0,0,bounds.right,bounds.bottom,dc,0,0,SRCCOPY);
        SelectObject(dc,prev);DeleteObject(bitmap);DeleteDC(dc);
        DeleteObject(bg);DeleteObject(border);
        EndPaint(popup,&ps);
        layoutPainted=painted;
        if(painted)fallbackUnpainted=false;
        if(painted)paintedHits=hits;
        else paintedHits.clear();
        const size_t start=page*6u;
        if(painted&&!raw.empty()&&start<channel.words.size()){
            const size_t end=std::min(start+6,channel.words.size());
            paintedWords.assign(channel.words.begin()+start,channel.words.begin()+end);
            paintedSerial=channel.serial;
            paintedStage=channel.stage;
            paintedPage=page;
#if defined(ECHO_SPACE_DIAGNOSTICS) && defined(ECHO_SOLO_SMOKE)
            if(raw==L"dy"&&GetEnvironmentVariableW(L"ECHO_TRACE_DY",nullptr,0)){
                LARGE_INTEGER now{};
                QueryPerformanceCounter(&now);
                const int code=paintedWords.front()==L"电影"?1:paintedWords.front()==L"打印"?2:0;
                printf("DY PAINT %lld %d %c\n",now.QuadPart,code,int(paintedStage));
            }
#endif
        }else paintedWords.clear();
    }
    void click(POINT pt){
        if(discardStaleFrame())return;
        int idHit=0;
        // The next layout can be ready before WM_PAINT shows it. Only use
        // coordinates from the frame the user clicked.
        for(const auto& hit:paintedHits)if(PtInRect(&hit.area,pt)){idHit=hit.id;break;}
        if(!idHit||!context||!mgr||!popup||!IsWindowVisible(popup))return;
        if(!hasDocumentFocus()){releaseFocus();return;}
        auto top=context;
        if(idHit==prevPage||idHit==nextPage){
            if(hasPaintedPage()||(layoutPainted&&waitingPage()&&idHit==prevPage))
                turn(idHit==prevPage?-1:1,true);
            return;
        }
        if(idHit>0){
            if(!hasPaintedPage()||raw.empty())return;
            const size_t idx=size_t(idHit-1);
            if(idx/6!=size_t(paintedPage)||idx%6>=paintedWords.size())return;
            const auto text=paintedWords[idx%6];
            const auto stage=paintedStage;
            if(!edit(top.Get(),text)){reset();return;}
            channel.committed(idx?1:0,text,text.size());
            channel.selected(idx,stage);
            continueFrom(top.Get(),text,true);
        }else{
            if(layoutPainted)acceptParts(top.Get(),size_t(-idHit));
        }
    }
    // Keep the first caret and top edge until this composition (including Tab tails) ends.
    bool positioned=false;
    POINT origin{};
    LONG fixedTop=0,aboveLimit=0;
    void draw(){
        layoutPainted=false;
        if(raw.empty()||paintedSerial!=channel.serial||paintedPage!=page){
            paintedWords.clear();
            paintedHits.clear();
        }
        if(raw.empty()&&channel.parts.empty()){
            if(!channel.waiting)hide();
            return;
        }
        if(!popup){
            popup=CreateWindowExW(WS_EX_NOACTIVATE|WS_EX_TOOLWINDOW|WS_EX_TOPMOST,
                L"STATIC",L"",WS_POPUP|SS_NOTIFY,0,0,1,1,nullptr,nullptr,module,nullptr);
            if(!popup)return;
            SetWindowLongPtrW(popup,GWLP_USERDATA,reinterpret_cast<LONG_PTR>(this));
            original=reinterpret_cast<WNDPROC>(SetWindowLongPtrW(popup,GWLP_WNDPROC,reinterpret_cast<LONG_PTR>(&WindowProc)));
        }
        if(!positioned){
            origin={anchor.left,anchor.bottom+3};
            aboveLimit=anchor.top-3;
            if((!anchor.bottom&&!anchor.left)||anchor.bottom<anchor.top){
                if(GetFocus()&&GetCaretPos(&origin)){
                    ClientToScreen(GetFocus(),&origin);
                    origin.y+=24;
                }else GetCursorPos(&origin);
                aboveLimit=origin.y-28;
            }
        }
        MONITORINFO info{};info.cbSize=sizeof(info);
        if(!GetMonitorInfoW(MonitorFromPoint(origin,MONITOR_DEFAULTTONEAREST),&info))return;
        auto area=info.rcWork;
        layout(int(area.right-area.left));
        if(!positioned){
            // The initial pending frame lacks the prediction row. Reserve it before
            // choosing a side, otherwise the async result can flip the panel.
            int full=std::max(windowH,3*(MulDiv(point,dpi,72)+unit(11))+unit(23));
            fixedTop=origin.y+full<=area.bottom?origin.y:aboveLimit-full;
            positioned=true;
        }
        // A rare multi-line overflow can push up once; never bounce back on shrink.
        LONG limit=fixedTop<origin.y?std::min(aboveLimit,area.bottom):area.bottom;
        fixedTop=std::max(area.top,std::min(fixedTop,limit-windowH));
        LONG left=std::clamp(origin.x,area.left,area.right-windowW);
        SetWindowPos(popup,HWND_TOPMOST,left,fixedTop,windowW,windowH,SWP_NOACTIVATE|SWP_SHOWWINDOW);
        if(!page&&channel.parts.size()>(raw.empty()?0u:1u)&&IsWindowVisible(popup))channel.offer();
        InvalidateRect(popup,nullptr,FALSE);
        // Keep a slower focus check until hide() cancels the timer.
        SetTimer(popup,11,channel.waiting?16:32,nullptr);
    }
