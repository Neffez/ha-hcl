export const STYLE = `
:host{--ink:var(--primary-text-color,#1c1620);--soft:var(--secondary-text-color,#645b69);--line:var(--divider-color,#ddd5de);--bg:var(--card-background-color,#fff);--page:var(--primary-background-color,#fafafa);--acc:var(--error-color,#c2331f);
  display:block;min-height:100vh;background:var(--page);color:var(--ink);font:16px/1.5 var(--ha-font-family-body,Roboto,system-ui,sans-serif);-webkit-font-smoothing:antialiased}
:host([dark]){color-scheme:dark}:host(:not([dark])){color-scheme:light}
*{box-sizing:border-box;min-width:0}[hidden]{display:none!important}
.band{padding:20px max(16px,3vw)}.in{max-width:1240px;margin:auto}
header{position:sticky;top:0;z-index:3;display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:calc(8px + env(safe-area-inset-top,0px)) max(12px,3vw) 8px;background:var(--app-header-background-color,var(--bg));color:var(--app-header-text-color,var(--ink));border-bottom:1px solid var(--line)}
header h1{font-size:20px;line-height:1.2;font-weight:500;margin:0 auto 0 4px}
h2{font-size:22px;line-height:1.2;font-weight:500;margin:0 0 4px}h3{font-size:17px;font-weight:500;margin:0}
p{margin:0;max-width:70ch}.soft{color:var(--soft)}.small{font-size:14px}.alert{color:var(--acc);font-weight:500}
label,legend{font-size:14px;color:var(--soft);display:block}fieldset{border:0;margin:0;padding:0}
input,select,button,textarea{font:inherit;color:inherit}
input[type=time],input[type=date],input[type=number],input[type=text],select,textarea{font-size:16px;height:44px;width:100%;padding:0 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
input[type=range]{width:100%;height:44px;margin:0;accent-color:var(--acc)}input[type=checkbox],input[type=radio]{flex:none;width:20px;height:20px;margin:0;accent-color:var(--primary-color,#03a9f4)}
button{cursor:pointer;min-height:44px;padding:0 14px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
button.main{background:var(--primary-color,#03a9f4);border-color:transparent;color:var(--text-primary-color,#fff);font-weight:500}
button.icon{width:44px;padding:0;font-size:22px;line-height:1}
#work{scroll-margin-top:120px}
button.link{border:0;background:none;color:inherit;text-decoration:underline;padding:0 6px}
button[aria-pressed=true]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
button:disabled{opacity:.45;cursor:default}
:focus-visible{outline:3px solid var(--primary-color,#03a9f4);outline-offset:2px}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:end}
.check{display:flex;gap:10px;align-items:center;min-height:44px;color:var(--ink);font-size:16px}
#house{display:flex;flex-wrap:wrap;gap:12px 20px;margin-top:12px;align-items:end}#house>div{flex:1 1 130px;max-width:190px}
.night{--bg:#1d1522;--ink:#f4eef2;--soft:#b9adbd;--line:#5a4963;--acc:#ff8a6e;background:#1d1522;color:var(--ink);color-scheme:dark}
.night.two{--bg:#251b2b;background:#251b2b}
.bar{display:flex;flex-wrap:wrap;gap:12px;align-items:end;justify-content:space-between}.bar>div:first-child{flex:0 1 340px}
#zone{font-size:20px;height:50px}
#edit{display:grid;grid-template-columns:minmax(0,1fr) 290px;gap:20px 36px;margin-top:8px}
.head{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center;justify-content:space-between;margin:14px 0 2px}
.head .row label{white-space:nowrap}.head select{width:auto;max-width:210px;height:44px;font-size:15px}
.val{font-variant-numeric:tabular-nums;font-size:15px;min-height:1.5em}
svg{display:block;width:100%;overflow:visible;touch-action:pan-y;user-select:none;-webkit-user-select:none}
svg.brightness{height:290px}svg.other{height:220px}
svg text{font-size:13px;fill:var(--soft)}
.pt{cursor:grab;touch-action:none;outline:none}.pt:active{cursor:grabbing}.pt:focus-visible .ring{stroke:var(--acc);stroke-width:3}
.key{display:flex;flex-wrap:wrap;gap:4px 18px;margin-top:12px}.key b{display:inline-block;width:24px;height:4px;border-radius:2px;background:linear-gradient(90deg,#ff9a3c,#fff);vertical-align:middle;margin-right:6px}.key b.old{height:0;border-top:2px dashed var(--soft);background:none}
.side{display:grid;gap:14px;align-content:start;background:#2a2031;border-radius:10px;padding:18px}
.limits{display:grid;gap:12px;margin-top:20px}
.grid,.lamp{display:grid;grid-template-columns:170px minmax(0,1fr) 118px;column-gap:14px;align-items:center}
.lamp{width:100%;min-height:30px;height:30px;padding:0;border:0;border-radius:4px;background:none;text-align:left;font-size:15px;color:inherit}
.lamp:hover .strip{outline:1px solid #ffffff66}.lamp[aria-pressed=true]{background:none;color:inherit;font-weight:700}.lamp[aria-pressed=true] .strip{outline:2px solid #fff}
.lamp .name{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.lamp output{font-variant-numeric:tabular-nums;font-size:14px;white-space:nowrap}
.strip{height:22px;border-radius:3px;position:relative}
.strip::after{content:"";position:absolute;inset:-4px auto -4px calc(var(--x)*1%);width:2px;margin-left:-1px;background:#fff;box-shadow:0 0 0 1px #0008}
.ticks{position:relative;height:20px;font-size:13px;color:var(--soft)}.ticks span{position:absolute;transform:translateX(-50%)}
.group{font-size:14px;color:var(--soft);margin:10px 0 2px}
dialog{width:min(560px,calc(100vw - 24px));max-height:calc(100dvh - 32px);border:0;border-radius:14px;padding:22px;background:var(--bg);color:var(--ink);overflow:auto}
dialog::backdrop{background:#000a}dialog form{display:grid;gap:16px}
dialog ul{list-style:none;margin:6px 0;padding:0}dialog li{display:flex;gap:10px;align-items:center;justify-content:space-between;border-bottom:1px solid var(--line);padding:4px 0;overflow-wrap:anywhere}
textarea{height:300px;padding:10px;font:13px/1.5 ui-monospace,Menlo,monospace}
.end{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end}.end .away{margin-right:auto}
@media(max-width:860px){#edit{grid-template-columns:minmax(0,1fr)}}
@media(max-width:600px){header h1{font-size:18px;flex:1 1 calc(100% - 60px)}#state{flex:1 1 100px;order:1}header #undo{margin-left:auto}.grid{display:block}.lamp{grid-template-columns:minmax(0,1fr) auto;height:48px;row-gap:2px}.strip{grid-column:1/-1;grid-row:2;height:20px}svg.brightness{height:250px}}
`;
