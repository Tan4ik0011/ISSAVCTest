"""Offline UI regressions: no server, model or native runner is contacted."""

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[1] / "index.html"


class Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items = []

    def handle_starttag(self, tag, attrs):
        self.items.append((tag, dict(attrs)))


def test_exactly_two_main_pages_and_workbench_is_initial_page():
    parser = Elements()
    parser.feed(FRONTEND.read_text(encoding="utf-8"))
    ids = [attrs["id"] for _, attrs in parser.items if "id" in attrs]
    assert len(ids) == len(set(ids))
    tabs = [a for _, a in parser.items if a.get("role") == "tab"]
    assert {a["id"] for a in tabs} == {"workbench-tab", "tsvc-tab"}
    panels = [a for _, a in parser.items if a.get("role") == "tabpanel"]
    assert len(panels) == 2
    by_id = {a["id"]: a for _, a in parser.items if "id" in a}
    assert "hidden" in by_id["tsvc-panel"]
    assert "hidden" not in by_id["workbench-panel"]
    assert by_id["workbench-tab"]["aria-selected"] == "true"
    assert by_id["source"]["aria-label"]
    assert by_id["candidate"]["aria-label"]
    assert by_id["analysis-summary"]["aria-live"] == "polite"


def run_ui(expression):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for offline frontend verification")
    # Execute the actual shipped script with a small DOM and inert startup reads.
    harness = r"""
const fs=require('node:fs'), vm=require('node:vm'), {webcrypto}=require('node:crypto');
const html=fs.readFileSync(process.argv[1],'utf8'), registry=new Map();
class Element {
  constructor(tag='div'){this.tagName=tag;this.children=[];this.value='';this.textContent='';this.style={};this.dataset={};this.attributes={};this.hidden=false;this.disabled=false;}
  set id(v){this._id=v;registry.set(v,this);} get id(){return this._id;}
  append(...items){for(const x of items){x.parentElement=this;this.children.push(x);}}
  replaceChildren(...items){this.children=[];this.textContent='';this.append(...items);}
  setAttribute(k,v){this.attributes[k]=String(v);}
  getAttribute(k){return this.attributes[k];}
  addEventListener(){} after(){} focus(){this.focused=true;} click(){} scrollIntoView(){}
  get options(){return this.children;} querySelectorAll(){return [];}
  createTHead(){const x=new Element();this.append(x);return x;}
  createTBody(){return this.createTHead();}
  insertRow(){return this.createTHead();} insertCell(){return this.createTHead();}
}
for(const m of html.matchAll(/<([a-z][\w-]*)\b([^>]*)>/gi)){
 const id=m[2].match(/\bid="([^"]+)"/);if(!id)continue;
 const e=new Element(m[1]);e.id=id[1];e.parentElement=new Element();
 e.value=m[2].match(/\bvalue="([^"]*)"/)?.[1]||'';e.hidden=/\bhidden\b/.test(m[2]);
}
registry.get('study-mode').value='strict';registry.get('evidence-profile').value='standard';
registry.get('generation-strategy')?.value;
const ctx=vm.createContext({
 document:{getElementById:id=>registry.get(id),createElement:t=>new Element(t),
 querySelectorAll:()=>[]},crypto:webcrypto,Uint8Array,URLSearchParams,Date,console,
 location:{search:''},window:{},
 localStorage:{getItem:()=>null,setItem(){},removeItem(){}},
 setInterval(){},setTimeout(){},fetch:()=>new Promise(()=>{}),Blob,URL,Event:class{}
});
vm.runInContext(html.split('<script>')[1].split('</script>')[0],ctx);
Promise.resolve(vm.runInContext(process.argv[2],ctx)).then(x=>console.log(JSON.stringify(x))).catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run(
        [node, "-e", harness, str(FRONTEND), expression],
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=10,
    )
    return json.loads(result.stdout)


def test_loop_recommendations_and_metrics_do_not_mix_other_loops():
    result = run_ui("""scopedAnalysis({metrics:[
      {name:'Bytes/iter',line:3,value:'24'},{name:'Bytes/iter',line:12,value:'80'}
    ],issues:[
      {line:4,severity:'LOW',title:'local low'},
      {line:5,severity:'HIGH',title:'local high'},
      {line:13,severity:'HIGH',title:'other loop'},
      {line:0,severity:'HIGH',title:'whole source'}
    ]}, {line:3,end_line:6})""")
    assert [m["value"] for m in result["metrics"]] == ["24"]
    assert [i["title"] for i in result["issues"]] == ["local high", "local low"]
    assert [i["title"] for i in result["globalIssues"]] == ["whole source"]


def test_standalone_analysis_uses_ast_body_extent_for_recommendations():
    result = run_ui("""(()=>{
      const analysis={loop_evidence:{loops:[{id:'loop_1',line:3,end_line:7}]},
        issues:[{line:5,title:'inside body'},{line:9,title:'other body'}]};
      const loops=analysisLoops(analysis);
      return {loops,issues:scopedAnalysis(analysis,loops[0]).issues};
    })()""")
    assert result['loops'][0]['end_line'] == 7
    assert [issue['title'] for issue in result['issues']] == ['inside body']


def test_primary_coverage_and_speed_are_separate_from_control_and_acceptance():
    result = run_ui("""studyOverview({total:151,attempted:151,accepted:30,
      accepted_new_simd:3,original_storage_confirmed_speed:6,primary_requests:326,
      experiment_control:{paused:true},cases:[
        {primary_requests:2,finished:false},{primary_requests:0,finished:false},
        {primary_requests:3,finished:true}]})""")
    assert result["coverage"] == 2
    assert result["accepted"] == 30
    assert result["speed"] == 6
    assert result["newSimd"] == 3
    assert result["finished"] == 1
    assert result["complete"] is False
    assert result["paused"] is True


def test_static_analysis_response_cannot_restore_metrics_after_source_edit():
    result = run_ui("""(async()=>{
      let answer;fetch=()=>new Promise(resolve=>{answer=resolve});
      source.value='void original(){}';const pending=analyzeSource();
      source.value='void changed(){}';source.oninput();
      answer({ok:true,json:async()=>({metrics:[
        {name:'Bytes/iter',value:'999',line:1}],issues:[]})});
      await pending;return {analysis:standaloneAnalysis,source:source.value,
        requests:session};})()""")
    assert result["analysis"] is None
    assert result["source"] == "void changed(){}"
    assert result["requests"] is None


def test_new_adaptive_session_explicitly_uses_v42_search_policy():
    html = FRONTEND.read_text(encoding="utf-8")
    assert re.search(r"search_policy\s*:\s*[^,}]*contract_family_routes_v1", html)


def test_manual_candidate_edit_invalidates_visible_verification_cards():
    result = run_ui("""(()=>{
      session={id:'offline',attempts:[{number:1,revisions:[{number:1,
        code:'old code',sha256:'old'}],checked_revision:1,feedback:{
        validation_passed:true,compiler_feedback:{packed_compute_operation_count:2},
        decision:{eligible:true}}}]};selected=1;
      renderCandidateSummary();const before=$('candidate-metrics').children[0]
        .children[1].textContent;candidate.value='edited code';candidate.oninput();
      return {before,after:$('candidate-metrics').children[0]
        .children[1].textContent,dirty};})()""")
    assert result == {"before": "Пройдено", "after": "Нет проверки", "dirty": True}


def test_keyboard_navigation_switches_only_the_two_pages():
    result = run_ui("""(()=>{
      $('workbench-tab').onkeydown({key:'ArrowRight',preventDefault(){}});
      const selected=$('tsvc-tab').getAttribute('aria-selected');
      $('tsvc-tab').onkeydown({key:'Home',preventDefault(){}});
      return {selected,workbenchHidden:$('workbench-panel').hidden,
        studyHidden:$('tsvc-panel').hidden,workbenchFocus:$('workbench-tab').focused};
    })()""")
    assert result == {
        "selected": "true", "workbenchHidden": False,
        "studyHidden": True, "workbenchFocus": True,
    }


def test_strategy_response_cannot_restore_session_after_source_edit():
    result = run_ui("""(async()=>{
      session={id:'old-session',attempts:[]};source.value='original';
      let answer;fetch=()=>new Promise(resolve=>{answer=resolve});
      const pending=$('apply-strategy').onclick();
      source.value='edited';source.oninput();
      answer({ok:true,json:async()=>({id:'old-session',source:'original',attempts:[]})});
      await pending;return {source:source.value,session};
    })()""")
    assert result == {"source": "edited", "session": None}


@pytest.mark.parametrize("existing_session", [False, True])
def test_tsvc_read_cannot_replace_source_after_typing(existing_session):
    script = """(async()=>{
      studyData={cases:[{id:'s1',session_id:SESSION_ID}]};
      $('tsvc-case').value='s1';source.value='original';
      let answer;fetch=()=>new Promise(resolve=>{answer=resolve});
      const pending=$('load-tsvc').onclick();
      source.value='edited';source.oninput();
      answer({ok:true,json:async()=>({id:'history',source:'old source',
        code:'old source',attempts:[]})});
      await pending;return {source:source.value,session};
    })()""".replace("SESSION_ID", "'history'" if existing_session else "null")
    assert run_ui(script) == {"source": "edited", "session": None}


@pytest.mark.parametrize("selector", ["study-mode", "tsvc-case"])
def test_tsvc_read_is_bound_to_clicked_mode_and_case(selector):
    script = """(async()=>{
      studyData={cases:[{id:'s1',session_id:'history'}]};
      $('tsvc-case').value='s1';source.value='original';
      let answer;fetch=()=>new Promise(resolve=>{answer=resolve});
      const pending=$('load-tsvc').onclick();$('SELECTOR').value='different';
      answer({ok:true,json:async()=>({id:'history',source:'old source',attempts:[]})});
      await pending;return {source:source.value,session};
    })()""".replace("SELECTOR", selector)
    assert run_ui(script) == {"source": "original", "session": None}


def test_ablation_read_cannot_restore_an_old_session_after_source_edit():
    result = run_ui("""(async()=>{
      studyData={ablation:{runs:[{id:'arm',session_id:'history'}]}};
      $('ablation-session').value='arm';source.value='original';
      let answer;fetch=()=>new Promise(resolve=>{answer=resolve});
      const pending=$('open-ablation').onclick();
      source.value='edited';source.oninput();
      answer({ok:true,json:async()=>({id:'history',source:'old source',attempts:[]})});
      await pending;return {source:source.value,session};
    })()""")
    assert result == {"source": "edited", "session": None}


@pytest.mark.parametrize("selector", ["study-mode", "ablation-session"])
def test_ablation_read_is_bound_to_clicked_mode_and_arm(selector):
    script = """(async()=>{
      studyData={ablation:{runs:[{id:'arm',session_id:'history'}]}};
      $('ablation-session').value='arm';source.value='original';
      let answer;fetch=()=>new Promise(resolve=>{answer=resolve});
      const pending=$('open-ablation').onclick();$('SELECTOR').value='different';
      answer({ok:true,json:async()=>({id:'history',source:'old source',attempts:[]})});
      await pending;return {source:source.value,session};
    })()""".replace("SELECTOR", selector)
    assert run_ui(script) == {"source": "original", "session": None}


def test_explicit_stop_or_pause_takes_precedence_over_old_heartbeat():
    result = run_ui("""(()=>({
      stopped:controllerRunText({status:'stopped',updated_at:1}),
      paused:controllerRunText({status:'paused',updated_at:1}),
      explicitPause:controllerRunText({status:'running',experiment_paused:true,
        updated_at:1}),
      stale:controllerRunText({status:'running',updated_at:1}),
      label:controllerHealthLabel({status:'stopped',updated_at:1}),
    }))()""")
    assert result["stopped"] == "Контроллер остановлен."
    assert result["paused"] == result["explicitPause"] == "Прогон на паузе."
    assert "потеряна" in result["stale"]
    assert result["label"] == "остановлен"


def test_timing_rows_require_current_verified_finite_measurements():
    result = run_ui("""(()=>{
      const report={validation_passed:true,results:[
        {config:'GCC',valid:true,speedup:1.1,speedup_ci_low:1.02,
          speedup_ci_high:1.2,sample_count:31},
        {config:'Clang',valid:false,speedup:9,speedup_ci_low:8,speedup_ci_high:10},
        {config:'missing',valid:true,speedup:2,speedup_ci_low:null,
          speedup_ci_high:3},
        {config:'nonfinite',valid:true,speedup:Infinity,speedup_ci_low:1,
          speedup_ci_high:Infinity}]};
      return {valid:timingRows(report),failed:timingRows({...report,
        validation_passed:false})};
    })()""")
    assert len(result["valid"]) == 1
    assert result["valid"][0]["compiler"] == "GCC"
    assert result["valid"][0]["low"] == 1.02
    assert result["failed"] == []


def test_manual_edit_clears_timing_visualization():
    result = run_ui("""(()=>{
      session={id:'offline',attempts:[{number:1,revisions:[{number:1,
        code:'old code',sha256:'old'}],checked_revision:1,feedback:{
        validation_passed:true,results:[{config:'GCC',valid:true,speedup:1.1,
          speedup_ci_low:1.02,speedup_ci_high:1.2,sample_count:31}]
      }}]};selected=1;renderCandidateSummary();
      const before=$('timing-visual').children.length;
      candidate.value='edited code';candidate.oninput();
      return {before,after:$('timing-visual').children.length,
        message:$('timing-visual').textContent,dirty};
    })()""")
    assert result["before"] > 0
    assert result["after"] == 0
    assert "проверенной ревизии" in result["message"]
    assert result["dirty"] is True


def test_identical_recommendation_and_detail_render_once_without_repeated_caution():
    result = run_ui("""(()=>{
      const text='Перестройте доступ к памяти.';
      const card=recommendationCard({title:'Память',detail:text,
        recommendation:text,severity:'MEDIUM',line:3},0);
      return card.children.filter(child=>child.tagName==='p')
        .map(child=>child.textContent);
    })()""")
    assert result == ["Что попробовать: Перестройте доступ к памяти."]


def test_compiler_observations_are_compact_scoped_and_keep_all_vector_widths():
    result = run_ui("""(()=>{
      const issues=[{line:3,category_id:'RPT03',severity:'INFO',
        title:'GCC: цикл векторизован',detail:'loop vectorized using 32 byte vectors'},
        {line:3,category_id:'RPT03',severity:'INFO',
        title:'GCC: цикл векторизован',detail:'loop vectorized using 16 byte vectors'},
        {line:5,category_id:'RPT03',severity:'INFO',
        title:'Clang: цикл векторизован',detail:'vectorized loop (width: 4)'},
        {line:12,category_id:'RPT03',severity:'INFO',
        title:'Other loop',detail:'not this loop'},
        {line:4,severity:'MEDIUM',title:'Access',recommendation:'Improve stride'}];
      const scoped=scopedAnalysis({issues},{line:3,end_line:7});
      const root=document.createElement('div');renderRecommendationList(root,
        scoped.issues,'No recommendations');
      const details=root.children.find(child=>child.className==='compiler-observations');
      return {cards:root.children.filter(child=>child.tagName==='article').length,
        collapsed:details.open!==true,
        remarks:details.children.filter(child=>child.tagName==='p')
          .map(child=>child.children.at(-1).textContent)};
    })()""")
    assert result == {
        "cards": 1, "collapsed": True,
        "remarks": ["loop vectorized using 32 byte vectors",
                    "loop vectorized using 16 byte vectors",
                    "vectorized loop (width: 4)"],
    }


def test_recommendation_limit_keeps_every_high_priority_error_visible():
    result = run_ui("""(()=>{
      const issues=Array.from({length:4},(_,i)=>({title:'error '+i,
        severity:i===3?'ERROR':'HIGH',line:3,detail:'problem '+i}));
      issues.push({title:'less urgent',severity:'LOW',line:3});
      const root=document.createElement('div');renderRecommendationList(root,
        issues,'No recommendations');
      return {visible:root.children.filter(child=>child.tagName==='article').length,
        remainder:root.children.find(child=>child.className==='more-recommendations')
          .children.filter(child=>child.tagName==='article').length};
    })()""")
    assert result == {"visible": 4, "remainder": 1}


def test_technical_run_metadata_is_collapsed_initially():
    parser = Elements()
    parser.feed(FRONTEND.read_text(encoding="utf-8"))
    technical = next(attrs for _, attrs in parser.items
                     if attrs.get("id") == "study-technical-details")
    assert "open" not in technical
    assert run_ui("$('study-technical-details').open") is False


def test_initial_mode_selects_last_active_server_mode_once():
    result = run_ui("""(()=>{
      const changed=selectInitialStudyMode({experiment_control:{
        active_mode:'tolerance'}},'strict');
      const selected=$('study-mode').value;
      const again=selectInitialStudyMode({experiment_control:{
        active_mode:'strict'}},'tolerance');
      return {changed,selected,again,final:$('study-mode').value};
    })()""")
    assert result == {
        "changed": True, "selected": "tolerance", "again": False,
        "final": "tolerance",
    }


def test_manual_mode_choice_before_first_response_overrides_server_active_mode():
    result = run_ui("""(()=>{
      $('study-mode').value='strict';$('study-mode').onchange();
      const changed=selectInitialStudyMode({experiment_control:{
        active_mode:'tolerance'}},'strict');
      return {changed,mode:$('study-mode').value};
    })()""")
    assert result == {"changed": False, "mode": "strict"}


def test_stopped_banner_keeps_old_cursor_and_age_only_in_technical_details():
    result = run_ui("""(()=>{
      const data={experiment_control:{paused:true},controller:{status:'stopped',
        phase:'user_stop_for_five_step_upgrade',updated_at:1,
        search_allocation:{stage:'resume_visit',selected_case:'s999'}}};
      renderControllerHealth(data);
      return {activity:studyActivityText(data),hidden:$('controller-health').hidden,
        caption:$('controller-health').textContent,
        detail:$('study-controller-details').textContent};
    })()""")
    assert result["activity"] == "Остановлен пользователем; история сохранена."
    assert result["hidden"] is True
    assert result["caption"] == ""
    assert "s999" in result["detail"]
    assert "heartbeat_age_seconds" in result["detail"]


def test_run_provenance_uses_recorded_snapshot_hashes():
    result = run_ui("""(()=>{
      studyData={total:151,cases:[],implementation_sha256:'implementation',
        controller_sha256:'controller',recorded_ui_sha256:'recorded-ui'};
      renderStudyOverview();return JSON.parse($('study-provenance').textContent);
    })()""")
    assert result["implementation_sha256"] == "implementation"
    assert result["controller_sha256"] == "controller"
    assert result["recorded_ui_sha256"] == "recorded-ui"
