// Metadata-only helper. Runs outside the keystroke thread so a stalled UIA
// provider cannot delay conversion. Never request the editor or chat transcript.
using System;
using System.Text;
using System.Text.RegularExpressions;
using System.Runtime.InteropServices;
using System.Windows.Automation;
using A = System.Windows.Automation.AutomationElement;
using S = System.Windows.Automation.TreeScope;
class SceneReader {
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd,StringBuilder title,int n);
    static A First(A el,AutomationProperty key,object value) {
        return el==null?null:el.FindFirst(S.Descendants,new PropertyCondition(key,value));
    }
    static string Read(IntPtr h,string kind) {
        var w=A.FromHandle(h);
        var title=new StringBuilder(512);
        GetWindowText(h,title,512);
        if(kind=="chrome") {
            if(Regex.IsMatch(title.ToString(),@"无痕|無痕|隐身|Incognito",RegexOptions.IgnoreCase))return "";
            var bar=First(w,A.ClassNameProperty,"OmniboxViewViews");
            object pattern;
            if(bar==null || bar.Current.HasKeyboardFocus || bar.Current.IsPassword ||
               bar.Current.ControlType!=ControlType.Edit || !bar.TryGetCurrentPattern(ValuePattern.Pattern,out pattern))return "";
            return ((ValuePattern)pattern).Current.Value;
        }
        if(kind=="codex"){
            var root=First(w,A.AutomationIdProperty,"root");
            if(root==null)return "";
            foreach(A child in root.FindAll(S.Children,Condition.TrueCondition)){
                if(!child.Current.ClassName.StartsWith("shell-header-controls"))continue;
                var toolbar=First(child,A.ControlTypeProperty,ControlType.ToolBar);
                if(toolbar==null||!Regex.IsMatch(toolbar.Current.Name,@"^(Chat toolbar|聊天工具栏|对话工具栏|会话工具栏|聊天工具列)$",RegexOptions.IgnoreCase))return "";
                var first=toolbar.FindFirst(S.Children,new PropertyCondition(A.ControlTypeProperty,ControlType.Button));
                if(first!=null && first.Current.AutomationId.StartsWith("radix-"))return first.Current.Name;
            }
        }
        if(kind=="qq"){
            var header=First(w,A.ClassNameProperty,"chat-header__contact-name");
            if(header!=null && !header.Current.IsOffscreen &&
               (header.Current.ControlType==ControlType.Button || header.Current.ControlType==ControlType.Text))
                return header.Current.Name;
            var m=Regex.Match(title.ToString(),@"^(.{1,80}) - (?:腾讯)?QQ$");
            if(m.Success)return m.Groups[1].Value;
            foreach(string id in new[]{"ChatTitle","ChatHeaderTitle","ConversationTitle"}){
                var label=First(w,A.AutomationIdProperty,id);
                if(label!=null && label.Current.ControlType==ControlType.Text && !label.Current.IsOffscreen)
                    return label.Current.Name;
            }
        }
        return "";
    }
    static void Main(){
        string input;
        while((input=Console.ReadLine())!=null){
            string result="";
            try{
                var parts=input.Split(' ');
                var h=new IntPtr(long.Parse(parts[0]));
                if(h!=IntPtr.Zero && h==GetForegroundWindow()){
                    result=Read(h,parts[1]);
                    if(h!=GetForegroundWindow()||result.Length>4096)result="";
                }
            }catch(Exception){result="";}
            Console.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(result)));
        }
    }
}
