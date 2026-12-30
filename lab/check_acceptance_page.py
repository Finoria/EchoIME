"""Run the local acceptance page with synthetic progress in disposable Chrome profiles."""

import os
import subprocess
import tempfile
from html import escape
from pathlib import Path

CHECKS = r"""
function verify(ok,name){if(!ok)throw Error(name)}
function rate(id,n){$(id).querySelector('[data-v="'+n+'"]').click()}
function input(id,val,event="input"){$(id).value=val;$(id).dispatchEvent(new Event(event))}
function none(){return !Object.keys(states).length}
function noOverflow(){return document.documentElement.scrollWidth<=innerWidth}
try{
 verify(ids.length===83&&main.length===66&&extra.length===15&&native.length===2,"groups");
 verify(groups.flatMap(g=>g[4]).length===ids.length&&new Set(quick).size===8&&quick.every(id=>main.includes(id)),"IDs");
 verify(old.A14===1&&old.B8===2&&old.C3===3&&old.D1===1&&none(),"legacy separated");
 verify(!idMissing()&&shown().length===8,"initial");
 function idMissing(){return ids.some(id=>!cases[id].name||!cases[id].how||!cases[id].expected)}
 for(const group of sections){
   go(group.key);
   verify(shown().length===group.ids.length&&noOverflow(),"layout "+group.key);
   verify($("component").hidden===(group.key!=="native"),"gate visibility");
   for(const id of group.ids){
     const card=$(id);
     verify(card.querySelectorAll("[data-v]").length===4&&card.querySelector("textarea"),"controls "+id);
     verify(!card.querySelector("script"),"script in cards");
   }
 }
 for(const status of ["","old","Conflict","Fresh","Unknown"]){
   input("version",status,"change");rate("D1",1);
   verify(!states.D1&&gated("D1")&&$("guidance").textContent,"gate "+status);
 }
 input("version","Shared","change");rate("D1",1);rate("D2",2);
 verify(states.D1===1&&states.D2===2&&tally(main).done===0,"separate totals");
 input("version","Conflict","change");
 go("all");rate("D1",2);
 verify(states.D1===1&&shown().length===83&&noOverflow(),"locked all");
 const files=Array.from($("list").querySelectorAll("a[download]"));
 verify(new Set(files.map(a=>a.download)).size===Object.keys(kit).length,"fixture links");
 for(const a of files){
   const data=Object.values(kit).find(([n])=>n===a.download);
   verify(data&&decodeURIComponent(a.href.split(",").slice(1).join(","))===data[1],"fixture "+a.download);
 }
 go("quick");rate("A1",1); rate("E5",2);rate("B3",3);
 verify(!$("note-E5").parentElement.hidden,"issue editor");
 input("note-E5","复查 <b>兼容</b> & Ctrl+Enter");
 verify(!localStorage.getItem(key).includes("复查"),"opt-in notes");
 $("remember").click();
 verify(JSON.parse(localStorage.getItem(key)).notes.E5===notes.E5,"saved comment");
 go("wording");
 verify($("E5").dataset.state==="2"&&$("note-E5").value===notes.E5&&!$("E5").querySelector(".notes b"),"shared safe text");
 verify(tally(main).done===2&&tally(main).counts[3]===1,"skip not passed");
 input("find","Ctrl+Enter");verify(shown().length>=3,"search in all");
 input("find","B8");verify(shown().length===1&&shown()[0].id==="B8","search stable ID");
 input("find","D1");rate("D1",2);verify(states.D1===1,"locked search");
 input("find","never-found");verify(!$("empty").hidden&&!shown().length,"empty");
 go("all");input("filter","memo","change");verify(shown().length===1,"memo filter");
 input("filter","2","change");verify(shown().length===2,"issues filter");
 go("start");input("filter","0","change");rate("A16",1);verify(!$("A16")&&shown().length===6,"filter advance");
 go("problems");$("report").click();
 verify($("dialog").open&&noOverflow(),"dialog");
 function report(){return $("reportText").value}
 verify(report().includes(notes.E5)&&report().includes("A1　三段")&&report().includes("D2")&&report().includes("Conflict"),"summary all groups");
 $("withNotes").click();verify(!report().includes(notes.E5),"notes redacted");
 $("issues").click();verify(report().includes("E5")&&!report().includes("A1　"),"only problems");
 const backup=JSON.stringify(snapshot(true));
 window.confirm=()=>false;
 importRecord(JSON.stringify({version:"r167",states:{},notes:{},remember:true}));
 verify(states.A1===1,"cancel import");
 for(const content of ["null","{}",'{"version":"r167","states":{"X7":1},"notes":{},"remember":true}',backup.replace('"E5":2','"E5":8')]){
   let bad=false;try{importRecord(content)}catch{bad=true}
   verify(bad&&states.A1===1,"reject bad input");
 }
 $("close").click();$("reset").click();verify(states.A1===1,"cancel reset");
 window.confirm=()=>true;$("reset").click();
 verify(none()&&!$("version").value&&JSON.parse(localStorage.getItem(oldKey)).D1===1,"safe reset");
 importRecord(backup);
 verify(states.A1===1&&notes.E5.includes("复查")&&!$("remember").checked&&!localStorage.getItem(key).includes("复查"),"restore and privacy");
 verify(states.D1===1&&gated("D1"),"gate after import");
 document.title="PASS acceptance";
}catch(err){document.title="FAIL "+err.message}
"""


def main():
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    html = (
        Path(__file__)
        .resolve()
        .parents[1]
        .joinpath("acceptance.html")
        .read_text("utf8")
    )
    seed = """localStorage.setItem("echo-accept-1",JSON.stringify({A14:1,B8:2,C3:3,D1:1}));"""
    for width in (320, 390, 768, 1024, 1366):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            page = root / "synthetic.html"
            # Desktop Chrome may impose a minimum outer width even headless.
            # Check the actual viewport inside a frame of exactly the requested size.
            tested = html.replace("<script>", "<script>" + seed).replace(
                "</script>",
                CHECKS
                + f';if(innerWidth!=={width})document.title="FAIL width "+innerWidth;'
                + "parent.document.title=document.title;</script>",
            )
            page.write_text(
                "<!doctype html><meta charset=utf-8><title>Not run</title>"
                f'<iframe width="{width}" height="900" style="border:none" srcdoc="{escape(tested)}"></iframe>',
                encoding="utf8",
            )
            result = subprocess.run(
                [
                    chrome,
                    "--headless",
                    "--disable-background-networking",
                    "--no-first-run",
                    "--disable-sync",
                    "--disable-extensions",
                    "--no-default-browser-check",
                    "--user-data-dir=" + str(root / "profile"),
                    f"--window-size={max(650, width + 50)},950",
                    "--dump-dom",
                    page.as_uri(),
                ],
                capture_output=True,
                timeout=40,
                check=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            title = (
                result.stdout.decode("utf8").split("<title>")[1].split("</title>")[0]
            )
            print(width, title)
            if title != "PASS acceptance":
                raise RuntimeError(title)


if __name__ == "__main__":
    main()
