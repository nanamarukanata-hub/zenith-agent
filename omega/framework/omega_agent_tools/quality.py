"""Reproducible synthetic quality and usage measurements, not a model leaderboard."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path
from . import providers

CASES={
 "fiction-ja": "三人称・常体の小説を300〜500字で書く。修理した時計を近所の人に返す技師の場面。視点を固定し、知覚・判断・行動が自然につながるように。台詞と地の文の重複を避け、返却時点で終える。説明・評価は不要。",
 "fiction-en": "Write 120–180 words of close-third-person fiction: an engineer returns a repaired clock to a neighbor. Use character-specific perception, varied rhythm, implication and sensory detail. End at the handover; no commentary.",
 "reasoning": "Starting at integer 0, one move either doubles the integer or adds 1. Find the minimum moves to reach 17. Return JSON only: {\"moves\": integer, \"path\": [integers]}.",
 "design": "Specify an accessible ticket-booking UI for choosing a date, seats and confirmation. Cover hierarchy, responsive layout at 360px and desktop, keyboard focus, contrast, error and success states. Include concrete dimensions and color contrast targets. Return a design specification only, no claims of rendering.",
}
RUBRICS={
 "fiction-ja":["視点・因果の一貫性","地の文と台詞の自然さ","語彙と文末の変化","人物固有の認識と描写","範囲・終点の遵守"],
 "fiction-en":["viewpoint and causality","natural prose and dialogue","rhythm and diction","specific sensory perception","scope and stopping point"],
 "design":["task hierarchy","responsive layout","keyboard and contrast accessibility","error and confirmation states","concrete implementable specification"],
}
SUITE="zenith-quality-v1"

def status():
    from shutil import which
    from .orchestrator import BINARIES
    return {"suite":SUITE,"providers":providers.catalog(),"native":{k:bool(which(v)) for k,v in BINARIES.items()},
            "note":"Credential presence and executable availability are not authenticated connection results. No API requests made."}

def reasoning_score(output):
    try:
        d=json.loads(output.strip());p=d["path"]
        if type(d["moves"]) is not int or d["moves"]!=6 or not isinstance(p,list) or len(p)!=7 or any(type(i) is not int for i in p):return 0
        return int(p[0]==0 and p[-1]==17 and all(b==a+1 or b==2*a for a,b in zip(p,p[1:])))
    except (ValueError,KeyError,TypeError):return 0

def _targets(targets,billing):
    rows=[]
    for t in targets:
        provider,sep,model=t.partition("=")
        if not sep or not provider:raise ValueError("Target must be provider=model")
        model=providers.model_for(provider,model or None,billing)
        if (provider,model) in rows:raise ValueError("Duplicate target")
        rows.append((provider,model))
    if not 1<=len(rows)<=6:raise ValueError("Choose one to six distinct targets")
    return rows

def run(targets,cases=None,*,execute=False,allow_billable=False,allow_cross_provider=False,timeout=90,max_tokens=2048,query=None):
    if type(timeout) is not int or not 1<=timeout<=600 or type(max_tokens) is not int or not 1<=max_tokens<=8192:raise ValueError("Invalid timeout or output token ceiling")
    targets=_targets(targets,allow_billable)
    cases=list(cases or CASES)
    if len(set(cases))!=len(cases) or any(c not in CASES for c in cases):raise ValueError("Unknown or duplicate case")
    if execute and len(set(p for p,_ in targets))>1 and not allow_cross_provider:raise ValueError("Explicit cross-provider consent required for multiple services")
    plan={"suite":SUITE,"executed":execute,"target_count":len(targets),"cases":cases,
          "max_requests":len(targets)*len(cases),"max_output_tokens_per_request":max_tokens,
          "synthetic_data_only":True,"targets":[{"provider":p,"model":m} for p,m in targets]}
    if not execute:return plan
    query=query or providers.query;results=[];blind=[];mapping={}
    for provider,model in targets:
        spec=providers.PROVIDERS[provider]
        if providers.catalog()[provider]["policy"]!="local" and not os.environ.get(spec.key_env):
            results.append({"provider":provider,"model":model,"status":"missing-credential","requests_attempted":0});continue
        for case in cases:
            case_id=secrets.token_hex(8)
            try:
                reply=query(provider,model,CASES[case],timeout=timeout,max_tokens=max_tokens,allow_billable=allow_billable)
            except providers.ProviderError as err:
                results.append({"provider":provider,"model":model,"case":case,"status":"request-failed","error":str(err),"requests_attempted":1})
                break # no retries, no automatic paid fallback
            output=reply["output"];usage=reply.get("usage") or {}
            row={"id":case_id,"provider":provider,"requested_model":model,"returned_model":reply.get("returned_model"),"case":case,
                 "status":"ok","usage":usage,"usage_complete":all(type(usage.get(k)) is int for k in ("prompt_tokens","completion_tokens","total_tokens")),
                 "elapsed_ms":reply.get("elapsed_ms"),"output_sha256":hashlib.sha256(output.encode()).hexdigest(),"requests_attempted":1}
            if case=="reasoning":row["exact_score"]=reasoning_score(output)
            results.append(row)
            blind.append({"id":case_id,"case":case,"output":output,"rubric":RUBRICS.get(case,[])})
            mapping[case_id]={"provider":provider,"model":reply.get("returned_model") or model}
    # Randomize display order; the evaluator receives the blind file only.
    secrets.SystemRandom().shuffle(blind)
    return {**plan,"results":results,"blind":blind,"identity_map":mapping,
            "successful_cases":sum(x["status"]=="ok" for x in results),
            "note":"Design evaluates specification, not rendered pixels. Fiction/design need independent 0–4 rubric scores. Usage is provider-reported; missing values never imputed."}

def _failure_kind(reply):
    """Classify local failure without returning private vendor stderr."""
    error=(reply.error+"\n"+reply.output).casefold()
    if reply.status=="timeout":return "timeout"
    if "read-only file system" in error or "read-only filesystem" in error:return "read-only-state"
    if "app-server" in error and ("init" in error or "failed" in error):return "app-server-initialization"
    if any(x in error for x in ("unauthorized","authentication failed","not logged in","invalid api key")):return "authentication"
    if any(x in error for x in ("rate limit","too many requests","quota exceeded")):return "quota-or-rate-limit"
    if any(x in error for x in ("unknown option","unexpected argument","unrecognized option")):return "cli-contract-mismatch"
    if any(x in error for x in ("network","connection refused","dns","could not resolve")):return "connectivity"
    return "native-failure"

def _usage_complete(agent,usage):
    required={"codex":("input_tokens","output_tokens"),"claude":("input_tokens","output_tokens"),
              "openclaw":("input","output","total")}.get(agent,())
    return bool(required) and all(type(usage.get(k)) is int and usage[k]>=0 for k in required)

def native_run(agents,cases=None,*,models=None,execute=False,allow_native=False,allow_cross_provider=False,timeout=90,runner=None):
    """Compare installed native CLI outputs on synthetic cases, with consent."""
    import tempfile
    from . import orchestrator as o
    if not 1<=len(agents)<=6 or len(set(agents))!=len(agents) or any(a not in o.AGENTS for a in agents):raise ValueError("Select distinct native agents")
    models=models or {}
    if not isinstance(models,dict) or any(a not in agents or not isinstance(m,str) or not o.MODEL.fullmatch(m) for a,m in models.items()):raise ValueError("Invalid native model mapping")
    cases=list(cases or CASES)
    if len(set(cases))!=len(cases) or any(c not in CASES for c in cases):raise ValueError("Unknown or duplicate case")
    if not 1<=timeout<=600:raise ValueError("Invalid timeout")
    plan={"suite":SUITE,"executed":execute,"native":True,"agents":agents,"requested_models":models,"cases":cases,"max_requests":len(agents)*len(cases),"synthetic_data_only":True}
    if not execute:return plan
    if not allow_native:raise ValueError("--allow-native required; configured agents may have native tools and account charges")
    if len(agents)>1 and not allow_cross_provider:raise ValueError("--allow-cross-provider required")
    runner=runner or o.execute;results=[];blind=[];mapping={}
    for agent in agents:
        try:exe=o.executable_for(agent)
        except o.OmegaError:
            results.append({"provider":agent,"status":"missing-executable","requests_attempted":0});continue
        for case in cases:
            ident=secrets.token_hex(8)
            with tempfile.TemporaryDirectory(prefix="zenith-quality-") as temp:
                reply=runner(o.Stage("review",agent,model=models.get(agent),telemetry=True),"Synthetic public benchmark; answer directly without tools or files.\n"+CASES[case],Path(temp),timeout,executable=exe)
            row={"id":ident,"provider":agent,"requested_model":models.get(agent),"returned_model":None,"case":case,"status":reply.status,
                 "usage":reply.usage or {},"elapsed_ms":reply.elapsed_ms,"requests_attempted":1,"cost_usd":reply.cost_usd,
                 "usage_complete":_usage_complete(agent,reply.usage or {})}
            if reply.status!="ok":
                row["failure_kind"]=_failure_kind(reply)
                row["returncode"]=reply.returncode
                results.append(row);break
            row["output_sha256"]=hashlib.sha256(reply.output.encode()).hexdigest()
            if case=="reasoning":row["exact_score"]=reasoning_score(reply.output)
            results.append(row);blind.append({"id":ident,"case":case,"output":reply.output,"rubric":RUBRICS.get(case,[])})
            mapping[ident]={"provider":agent,"model":None}
    secrets.SystemRandom().shuffle(blind)
    return {**plan,"results":results,"blind":blind,"identity_map":mapping,"successful_cases":sum(r["status"]=="ok" for r in results),
            "note":"Native models may be unknown; usage is vendor-specific and never inferred. Design is a text specification; no visual validation."}

def savings(target,skill,case,*,execute=False,allow_billable=False,timeout=90,max_tokens=2048,query=None):
    """Paired same-provider prompts: original vs compact bundled skill."""
    from .active_skills import activate
    provider,model=_targets([target],allow_billable)[0]
    if model=="openrouter/free":raise ValueError("Select a fixed free model, not a router, for paired comparison")
    if case not in CASES:raise ValueError("Unknown case")
    active=activate(skill)
    if active is None or active.local:raise ValueError("Select an explicit bundled skill")
    if not 1<=timeout<=600 or not 1<=max_tokens<=8192:raise ValueError("Invalid limits")
    prompts={"original":CASES[case]+"\n\nREFERENCE:\n"+active.original,
             "compact":CASES[case]+active.prompt()}
    if any(len(p.encode())>24000 for p in prompts.values()):raise ValueError("Paired prompt exceeds provider byte limit")
    result={"suite":SUITE,"executed":execute,"provider":provider,"model":model,"case":case,"skill":active.summary(),
            "prompt_bytes":{k:len(v.encode()) for k,v in prompts.items()},"max_requests":2}
    if not execute:return result
    spec=providers.PROVIDERS[provider]
    if providers.catalog()[provider]["policy"]!="local" and not os.environ.get(spec.key_env):return {**result,"status":"missing-credential","attempted":0}
    query=query or providers.query;rows={}
    # Each variant receives the same output limit. Actual model identity must
    # match before a numeric comparison can be published.
    for variant,prompt in prompts.items():
        try:r=query(provider,model,prompt,timeout=timeout,max_tokens=max_tokens,allow_billable=allow_billable)
        except providers.ProviderError as exc:return {**result,"status":"request-failed","error":str(exc),"variants":rows}
        rows[variant]={"returned_model":r.get("returned_model"),"usage":r.get("usage",{}),"elapsed_ms":r.get("elapsed_ms"),
                       "output":r["output"],"exact_score":reasoning_score(r["output"]) if case=="reasoning" else None}
    a,b=rows["original"],rows["compact"]
    ua,ub=a["usage"].get("prompt_tokens"),b["usage"].get("prompt_tokens")
    comparable=bool(a["returned_model"] and a["returned_model"]==b["returned_model"] and type(ua) is int and ua>0 and type(ub) is int and ub>=0)
    return {**result,"status":"ok","variants":rows,"comparable":comparable,
            "prompt_token_reduction_percent":round(100*(ua-ub)/ua,2) if comparable else None,
            "note":"Two observed calls only. Quality equivalence, cache effects and future savings not guaranteed."}

def score(report,ratings):
    """Join blinded human ratings; refuse missing, duplicate and invalid scores."""
    if report.get("suite")!=SUITE or not report.get("executed"):raise ValueError("Use an executed benchmark report")
    cases={r["id"]:r for r in report.get("blind",[]) if r["case"] in RUBRICS}
    if set(ratings)!=set(cases):raise ValueError("Ratings must cover every blind fiction/design ID exactly")
    out=[]
    for r in report.get("results",[]):
        if r["status"]!="ok":continue
        if r["case"]=="reasoning":value=r["exact_score"]
        else:
            marks=ratings[r["id"]]
            if not isinstance(marks,list) or len(marks)!=5 or any(type(x) is not int or not 0<=x<=4 for x in marks):raise ValueError("Five integer rubric scores from 0 to 4 required")
            value=sum(marks)/20
        out.append({"provider":r["provider"],"model":r["returned_model"] or r["requested_model"],"case":r["case"],"score_0_to_1":value,
                    "method":"exact" if r["case"]=="reasoning" else "human-blind","usage":r["usage"],"elapsed_ms":r["elapsed_ms"]})
    return {"suite":SUITE,"scores":out,"note":"Compare only identical completed cases; no universal rank inferred."}

def _save(path,value):
    p=Path(path)
    if p.exists() or p.is_symlink():raise ValueError("Refuse to overwrite benchmark evidence")
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:json.dump(value,f,ensure_ascii=False,indent=2)

def main(argv):
    p=argparse.ArgumentParser(prog="zenith quality");sub=p.add_subparsers(dest="op",required=True)
    sub.add_parser("status")
    q=sub.add_parser("run");q.add_argument("--target",action="append",required=True);q.add_argument("--case",choices=tuple(CASES),action="append")
    q.add_argument("--execute",action="store_true");q.add_argument("--allow-billable",action="store_true");q.add_argument("--allow-cross-provider",action="store_true")
    q.add_argument("--timeout",type=int,default=90);q.add_argument("--max-tokens",type=int,default=2048);q.add_argument("--report",type=Path);q.add_argument("--blind",type=Path)
    n=sub.add_parser("native");n.add_argument("--agent",action="append",required=True);n.add_argument("--case",choices=tuple(CASES),action="append")
    n.add_argument("--model",action="append",default=[],help="agent=model, explicit native model identifier");n.add_argument("--execute",action="store_true");n.add_argument("--allow-native",action="store_true");n.add_argument("--allow-cross-provider",action="store_true");n.add_argument("--timeout",type=int,default=90);n.add_argument("--report",type=Path);n.add_argument("--blind",type=Path)
    ab=sub.add_parser("savings");ab.add_argument("--target",required=True);ab.add_argument("--skill",required=True);ab.add_argument("--case",choices=tuple(CASES),required=True)
    ab.add_argument("--execute",action="store_true");ab.add_argument("--allow-billable",action="store_true");ab.add_argument("--timeout",type=int,default=90);ab.add_argument("--max-tokens",type=int,default=2048)
    s=sub.add_parser("score");s.add_argument("report",type=Path);s.add_argument("ratings",type=Path)
    a=p.parse_args(argv)
    try:
        if a.op=="status":result=status()
        elif a.op=="savings":result=savings(a.target,a.skill,a.case,execute=a.execute,allow_billable=a.allow_billable,timeout=a.timeout,max_tokens=a.max_tokens)
        elif a.op=="score":
            for path in (a.report,a.ratings):
                if path.is_symlink() or path.stat().st_size>8*1024*1024:raise ValueError("Unsafe or oversized evidence file")
            result=score(json.loads(a.report.read_text()),json.loads(a.ratings.read_text()))
        else:
            if a.blind and not a.report:raise ValueError("--blind requires --report for matching identity evidence")
            if a.report and (a.report.exists() or a.report.is_symlink()):raise ValueError("Report already exists")
            if a.blind and (a.blind.exists() or a.blind.is_symlink() or a.blind.resolve()==a.report.resolve()):raise ValueError("Blind file must be distinct and new")
            if a.op=="native":
                models={}
                for value in a.model:
                    agent,sep,model=value.partition("=")
                    if not sep or agent in models:raise ValueError("Use distinct --model agent=model mappings")
                    models[agent]=model
                result=native_run(a.agent,a.case,models=models,execute=a.execute,allow_native=a.allow_native,allow_cross_provider=a.allow_cross_provider,timeout=a.timeout)
            else:result=run(a.target,a.case,execute=a.execute,allow_billable=a.allow_billable,allow_cross_provider=a.allow_cross_provider,timeout=a.timeout,max_tokens=a.max_tokens)
            if a.report:_save(a.report,result)
            if a.blind and a.execute:_save(a.blind,result["blind"])
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if result.get("executed"):
            if a.op in ("native","run") and result.get("successful_cases",0)<result.get("max_requests",0):return 1
            if a.op=="savings" and result.get("status")!="ok":return 1
        return 0
    except (ValueError,OSError) as exc:
        print(f"zenith quality: {exc}",file=sys.stderr);return 2
