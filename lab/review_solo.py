"""Generate a self-contained, local, version-blind completion review."""

import json
import os
from pathlib import Path

from lab.build_solo import DATA

PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Echo · 续写盲评</title>
<style>
body{background:#eef3ef;color:#152f32;margin:0;font:16px/1.7 "Microsoft YaHei",sans-serif}
main{max-width:640px;margin:9vh auto;padding:30px}small,mark{color:#057469}
section{background:white;border-radius:20px;padding:28px;margin:20px 0}
h2{font-weight:500;min-height:90px}mark{background:#dcf7ed;border-radius:5px}
button{font:inherit;cursor:pointer;border:none;border-radius:10px;padding:12px 18px;margin:4px;background:#e5efec;color:inherit}
button:first-child{background:#087669;color:white}button:disabled{opacity:.4}
progress{width:100%;accent-color:#087669}p{white-space:pre-line}
</style><main><small>ECHO　/　独立版实验</small><h1>你会用这段续写吗？</h1>
<div id="count"></div><progress id="bar"></progress>
<section><h2><span id="base"></span><mark id="tail"></mark></h2>
<div id="votes"><button onclick="vote(1)">1　会用</button>
<button onclick="vote(0)">2　宁可不提示</button>
<button onclick="vote(-1)">3　不确定</button></div>
<p id="note"></p><details id="details" hidden><summary>查看全部逐题评分</summary>
<p id="ratings"></p></details><button id="back" onclick="answers.pop();draw()">上一步</button></section>
只含预设例句。评分仅留在当前页面，刷新即清空。</main>
<script>
const rows=DATA_ROWS, answers=[], el=id=>document.getElementById(id);
for(let i=rows.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[rows[i],rows[j]]=[rows[j],rows[i]]}
function vote(x){if(answers.length<rows.length){answers.push(x);draw()}}
document.addEventListener('keydown',e=>{if(!e.repeat && ['1','2','3'].includes(e.key))vote([1,0,-1][Number(e.key)-1])});
function draw(){
 const i=answers.length,r=rows[i];
 el('count').textContent='已评 '+i+' / '+rows.length;
 el('bar').max=rows.length;el('bar').value=i;
 el('back').disabled=!i;el('votes').hidden=!r;
 el('base').textContent=r?r[0]:'评审完成';el('tail').textContent=r?r[1]:'';
 el('details').hidden=!!r;
 if(r){el('details').open=false;el('ratings').textContent='';el('note').textContent='绿色部分是按 Tab 可以追加的文字。只判断这次提示是否有用。';return}
 el('ratings').textContent=rows.map(([base,tail,keep],j)=>
   '第'+(j+1)+'题　'+(keep?'保留':'隐藏')+' · '+['不确定','宁可不提示','会用'][answers[j]+1]+
   '\\n'+base+'〔'+tail+'〕').join('\\n\\n');
 const count=(v,kept)=>answers.filter((a,j)=>a===v&&rows[j][2]===kept).length;
 el('note').textContent=[true,false].map(k=>(k?'新版保留':'新版隐藏')+'的建议中，'+count(1,k)+' 条会用，'+count(0,k)+' 条宁可不提示，'+count(-1,k)+' 条不确定。').join('\\n')+
 '\\n\\n这些都是旧版会显示的建议。新版隐藏但你会用的建议有 '+count(1,false)+' 条。';
 for(const [keep,voteValue,title] of [[false,1,'被隐藏但你会用'],[true,0,'保留但你宁可不提示']]){
   const lines=[];
   rows.forEach(([base,tail,kept],j)=>{
     if(kept===keep && answers[j]===voteValue) lines.push('第'+(j+1)+'题　'+base+'〔'+tail+'〕');
   });
   if(lines.length) el('note').textContent+='\\n\\n'+title+'（〔 〕内为续写）\\n'+lines.join('\\n');
 }
}
draw()</script></html>"""


def collect(engine):
    rows = []
    for name in ("cases", "holdout", "fresh", "tails"):
        kept = 0
        start = len(rows)
        for line in (
            Path(__file__).with_name(name + ".txt").read_text("utf8").splitlines()
        ):
            fields = line.split()
            ctx, word = fields[:2] if name == "tails" else fields[1:3]
            old = engine.complete(ctx, word, filtered=False)
            if len(old) < 2:
                continue
            show = len(engine.complete(ctx, word)) > 1
            kept += show
            rows.append([ctx + word, "".join(old[1:]), show])
        print(name, len(rows) - start, kept)
    return rows


if __name__ == "__main__":
    os.environ["ProgramW6432"] = str(DATA / "empty-program-files")
    from lab.solo import Solo

    engine = Solo()
    try:
        rows = collect(engine)
        data = json.dumps(rows, ensure_ascii=False).replace("<", r"\u003c")
        Path(__file__).resolve().parents[2].joinpath("Echo 续写盲评.html").write_text(
            PAGE.replace("DATA_ROWS", data), "utf8"
        )
    finally:
        engine.close()
