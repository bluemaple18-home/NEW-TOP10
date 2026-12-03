"""原 AppleScript CLI 的實際 guard 產物；錯誤身分或草稿不能觸及 payload。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import shlex
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = os.environ.get("NODE_BIN", "/Users/mattkuo/.nvm/versions/node/v24.12.0/bin/node")


@pytest.mark.parametrize("provider", ["chatgpt", "gemini"])
@pytest.mark.parametrize(
    "case",
    ["ok", "wrong_account", "missing_account", "wrong_url", "wrong_title", "wrong_draft",
     "verify_draft", "verify_wrong_draft", "verify_disabled_button", "verify_aria_disabled_button"],
)
def test_applescript_identity_blocks_before_payload(tmp_path, provider, case):
    source = (ROOT / "scripts" / f"review_{provider}_chrome.sh").read_text()
    section = source.split("wrap_identity_js() {", 1)[1].split("\nrun_chrome_js()", 1)[0]
    builder = shlex.split(section.split('"$(python_bin)" -c ', 1)[1])[0]
    path = tmp_path / "probe.js"
    prefix = "/* TOP10_VERIFY_DRAFT */\n" if case.startswith("verify_") else ""
    submit_body = source.split("write_submit_js() {", 1)[1].split("<<'JS'\n", 1)[1].split("\nJS\n", 1)[0]
    path.write_text(prefix + submit_body)
    account = "Fixture User Plus" if provider == "chatgpt" else "fixture@example.invalid"
    prompt = "whole draft __BODY__ __COMPARE_DRAFT__ __VALUES__"
    with patch.object(sys, "argv", ["guard", str(path), provider, "https://example.invalid/dialog", account, "Fixture title", prompt]):
        exec(compile(builder, "actual-cli-guard-builder", "exec"), {})
    fixture = {"provider": provider, "case": case, "account": account, "prompt": prompt}
    driver = r'''
const vm=require('node:vm'),fs=require('node:fs');
const f=JSON.parse(process.argv[2]);let calls=0;
const node=(text,attrs={})=>({innerText:text,value:undefined,href:attrs.href,
 getAttribute:k=>attrs[k]??null,getBoundingClientRect:()=>({width:10,height:10}),
 dispatchEvent:()=>{},click:()=>{calls++;}});
const actual=f.case==='wrong_account'?'wrong@example.invalid':f.account;
const menu=node(actual);
const link=node('',{href:'https://accounts.google.com/SignOutOptions','aria-label':`Google 帳戶 (${actual})`});
const editor=node(['wrong_draft','verify_wrong_draft'].includes(f.case)?'truncated':f.prompt);
const button=node('Send',{'aria-label':'Send message','aria-disabled':String(f.case==='verify_aria_disabled_button')});
button.disabled=f.case==='verify_disabled_button';
const document={title:f.case==='wrong_title'?'wrong':'Fixture title',body:{innerText:f.account},
 querySelector:()=>button,
 querySelectorAll:s=>{
  if(f.case==='missing_account'&&['[role=menuitem]','a[href]','button[aria-label]'].includes(s))return [];
  if(s==='[role=menuitem]')return [menu];
  if(s==='a[href]')return [link];
  if(s==='[contenteditable=true],textarea')return [editor];
  if(s==='button')return [button];
  return [];
 }};
const sandbox={URL,document,location:{href:f.case==='wrong_url'?'https://wrong.invalid/':'https://example.invalid/dialog'},
 getComputedStyle:()=>({display:'block',visibility:'visible'}),sendButton:{click:()=>{calls++;}},
 KeyboardEvent:class{},PointerEvent:class{},MouseEvent:class{}};
const result=JSON.parse(vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),sandbox));
process.stdout.write(JSON.stringify({result,calls}));
'''
    result = subprocess.run([NODE, "-e", driver, str(path), json.dumps(fixture)], text=True, capture_output=True, check=True)
    data = json.loads(result.stdout)
    assert data["calls"] == (1 if case == "ok" else 0), data
    assert data["result"]["ok"] is (case in {"ok", "verify_draft"}), data
    if case == "verify_draft":
        assert data["result"]["mode"] == "verify_draft", data
    elif case in {"verify_disabled_button", "verify_aria_disabled_button"}:
        assert data["result"]["reason"] == "send_button_not_found", data
    elif case != "ok":
        assert data["result"]["guard_blocked"] is True, data


@pytest.mark.parametrize("provider", ["chatgpt", "gemini"])
@pytest.mark.parametrize("case", ["same-draft", "wrong-draft", "missing-account"])
def test_send_checks_frozen_draft_before_reserving_submit(tmp_path, provider, case):
    """使用實際 send 入口與 prompt 產物，僅替換瀏覽器傳輸與後續收件。"""
    adapter = ROOT / "scripts" / f"review_{provider}_chrome.sh"
    source = adapter.read_text()
    source = source.replace(
        'SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"',
        f"SCRIPT_DIR={shlex.quote(str(adapter.parent))}",
        1,
    )
    input_packet = tmp_path / "packet.json"
    packet = {
        "packet_date": "2026-12-02",
        "market": "TW",
        "market_overview": {"note": "保留空格  和\n換行"},
        "outcome_status": "pending",
        "recommendations": [],
    }
    input_packet.write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
    harness = r"""
python_bin() { printf '%s\n' "$PYTHON_FIXTURE"; }
verify_sendable_packet() { :; }
sleep() { :; }
write_collect_js() { exit 83; }
run_chrome_js_once() {
  "$PYTHON_FIXTURE" - "$JS_FILE" "$OUT_DIR" "$AS_PROVIDER" <<'PY'
import base64
import json
import re
import sys
from pathlib import Path

script, output = map(Path, sys.argv[1:3])
provider = sys.argv[3]
text = script.read_text()
status = output / "2026-12-02" / f"{provider}_collect_status_2026-12-02.json"
stages = output / "stages"
context = json.loads(re.search(r" const g=(.+);", text).group(1))
with stages.open("a") as log:
    if "/* TOP10_VERIFY_DRAFT */" in text:
        assert not status.exists()
        assert context["prompt"] == (output / "filled_prompt").read_text()
        log.write("draft\n")
        if (output / "reject-draft").exists():
            result = {"ok": False, "guard_blocked": True, "reason": "composer_full_text_mismatch"}
        else:
            result = {"ok": True, "mode": "verify_draft", "guards_verified": True}
    elif "sendButton.click()" in text:
        assert json.loads(status.read_text())["submit_pending"] is True
        assert context["prompt"] == (output / "filled_prompt").read_text()
        log.write("submit\n")
        result = {"ok": True, "submitted": True, "guards_verified": True}
    else:
        assert not status.exists()
        encoded = re.search(r'atob\("([A-Za-z0-9+/=]+)"\)', text).group(1)
        (output / "filled_prompt").write_bytes(base64.b64decode(encoded, validate=True))
        log.write("fill\n")
        result = {"ok": True, "mode": "fill", "guards_verified": True}
print(json.dumps(result))
PY
}
"""
    before, separator, entrypoint = source.rpartition('\ncase "$MODE" in\n')
    assert separator
    candidate = tmp_path / "adapter.sh"
    candidate.write_text(before + harness + separator + entrypoint)
    output = tmp_path / "evidence"
    output.mkdir()
    if case == "wrong-draft":
        (output / "reject-draft").touch()
    missing_account = case == "missing-account"
    process = subprocess.run(
        ["/bin/bash", str(candidate), "send", "--date", packet["packet_date"], "--packet", str(input_packet)],
        env={
            "PATH": os.environ["PATH"],
            "PYTHON_FIXTURE": sys.executable,
            "TOP10_EXTERNAL_REVIEW_OUTPUT_ROOT": str(output),
            "TOP10_CHATGPT_EXPECTED_ACCOUNT": "" if missing_account else "Fixture User Plus",
            "TOP10_GEMINI_EXPECTED_ACCOUNT": "" if missing_account else "fixture@example.invalid",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    draft_matches = case == "same-draft"
    assert process.returncode == (83 if draft_matches else 64), process.stderr
    if missing_account:
        assert "expected_account_required" in process.stderr
        assert not (output / "stages").exists()
        assert not (output / packet["packet_date"]).exists()
        return
    assert (output / "stages").read_text().splitlines() == (
        ["fill", "draft", "submit"] if draft_matches else ["fill", "draft"]
    )
    status = output / packet["packet_date"] / f"{provider}_collect_status_{packet['packet_date']}.json"
    assert status.exists() is draft_matches
    prompt = (output / "filled_prompt").read_text()
    assert not prompt.endswith("\n")
    if provider == "chatgpt":
        assert "\n" not in prompt
    assert prompt.endswith(json.dumps(packet, ensure_ascii=False, separators=(",", ":")))


@pytest.mark.parametrize("user_date", ["2026-11-23", "2026-11-24"])
@pytest.mark.parametrize(
    "footer",
    [
        "ChatGPT 可能會出錯。請查證重要資訊。最新回覆即時",
        "ChatGPT 可能會出錯。請查證重要資訊。最新回覆提高結構化成品的準確性升級您的方案，"
        "使用最先進的 Pro 推理模型，產出更清晰且更周全涵蓋邊緣案例的結果。重新訂閱 Pro即時",
    ],
)
def test_current_speaker_headings_preserve_user_correlation(tmp_path, user_date, footer):
    """新版說話者標題可回收；另一日的 user 不得借用看似正確的回答。"""
    source = (ROOT / "scripts/review_chatgpt_chrome.sh").read_text()
    body = source.split("write_collect_js() {", 1)[1].split("<<'JS'\n", 1)[1].split("\nJS\n", 1)[0]
    body = body.replace("__TOP10_REVIEW_DATE__", "2026-11-23").replace("__TOP10_MIN_CHARS__", "500")
    path = tmp_path / "collector.js"
    path.write_text(body)
    response = json.dumps({"review_date": "2026-11-23", "analysis": "x" * 650})
    fixture = {"user": f'review_date={user_date}, provider=chatgpt, market=TW\n{{"packet_date": "{user_date}"}}', "response": response + footer + "\n"}
    driver = r'''
const fs=require('node:fs'),vm=require('node:vm');
const f=JSON.parse(process.argv[2]);
const headings=[{innerText:'你說：'},{innerText:'ChatGPT 說：'}];
const main={};
const document={title:'台股波段推薦分析',body:{innerText:f.user+f.response},
 querySelectorAll:s=>s==='h1,h2,h3,h4,h5,h6'?headings:[],querySelector:()=>main,
 createRange:()=>{let index;return {setStartAfter:h=>{index=headings.indexOf(h)},setEndBefore:()=>{},setEndAfter:()=>{},cloneContents:()=>({textContent:index===0?f.user:f.response})}}};
const data=JSON.parse(vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),{document,location:{href:'https://chatgpt.com/dialog'},getComputedStyle:()=>({})}));
process.stdout.write(JSON.stringify(data));
'''
    result = subprocess.run([NODE, "-e", driver, str(path), json.dumps(fixture)], text=True, capture_output=True, check=True)
    data = json.loads(result.stdout)
    assert data["ok"] is (user_date == "2026-11-23"), data
    assert data["raw_response"] == (response if user_date == "2026-11-23" else ""), data


@pytest.mark.parametrize("same_day_response", [True, False])
def test_gemini_does_not_collect_a_previous_turn_or_the_draft(tmp_path, same_day_response):
    """只接受本次同日 user 之後的回覆，舊回覆與編輯器文字都不可採用。"""
    source = (ROOT / "scripts/review_gemini_chrome.sh").read_text()
    body = source.split("write_collect_js() {", 1)[1].split("<<'JS'\n", 1)[1].split("\nJS\n", 1)[0]
    body = body.replace("__TOP10_REVIEW_DATE__", "2026-12-02").replace("__COLLECT_RESPONSE_CONTAINS_B64__", "")
    path = tmp_path / "collector.js"
    path.write_text(body)
    prior = '{"review_date":"2026-12-01","analysis":"prior"}'
    fresh = '{"review_date":"2026-12-02","analysis":"fresh"}'
    current_turn = '你說了\nreview_date=2026-12-02, provider=gemini, market=TW。 {"packet_date":"2026-12-02"}'
    transcript = (
        '你說了\nreview_date=2026-12-01, provider=gemini, market=TW。 {"packet_date":"2026-12-01"}'
        + "\nGemini 說了\n" + prior + "\n" + current_turn
    )
    if same_day_response:
        transcript += "\nGemini 說了\n" + fresh + "\n\nHydrogen"
    driver = r'''
const fs=require('node:fs'),vm=require('node:vm');
const transcript=process.argv[2];
const document={title:'fixture',body:{innerText:transcript},querySelectorAll:()=>[]};
const sandbox={document,location:{href:'https://example.invalid/dialog'},TextDecoder,atob};
process.stdout.write(vm.runInNewContext(fs.readFileSync(process.argv[1],'utf8'),sandbox));
'''
    result = subprocess.run([NODE, "-e", driver, str(path), transcript], capture_output=True, text=True, check=True)
    payload = json.loads(result.stdout)
    assert payload["ok"] is same_day_response
    assert payload["raw_response"] == (fresh if same_day_response else "")
