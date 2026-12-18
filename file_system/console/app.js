"use strict";
const $ = id => document.getElementById(id);
let token = null;
let generation = 0;
const number = value => Number(value).toLocaleString("en-US");

function setText(id,value){ $(id).textContent=String(value); }
function error(message){ $("error").hidden=!message; setText("error",message||""); }

async function api(path){
  const response=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","Authorization":"Bearer "+token},body:"{}",cache:"no-store",credentials:"omit",redirect:"error"});
  if(!response.ok){
    const e=new Error(response.status===401?"Authentication failed":response.status===403?"Insufficient operator privileges":response.status===500?"Integrity or service verification failed":"Request failed ("+response.status+")");
    e.status=response.status;throw e;
  }
  return (await response.json()).data;
}

function label(key){return key.replaceAll("_"," ").replaceAll("-"," ").replace(/^./,c=>c.toUpperCase());}

function bars(id,values,good=[],warn=[]){
  const container=$(id);
  container.replaceChildren();
  const entries=Object.entries(values||{}).sort(([a],[b])=>a.localeCompare(b));
  const total=entries.reduce((sum,[,v])=>sum+Number(v),0);
  if(!entries.length){const p=document.createElement("p");p.textContent="No records in this category.";container.append(p);return;}
  for(const [name,value] of entries){
    const item=document.createElement("div");
    const head=document.createElement("div");head.className="bar-head";
    const title=document.createElement("span");title.textContent=label(name);
    const count=document.createElement("strong");count.textContent=number(value);
    head.append(title,count);
    const track=document.createElement("div");track.className="track";
    const fill=document.createElement("div");fill.className="fill"+(good.includes(name)?" good":warn.includes(name)?" warn":"");
    fill.style.setProperty("--width",Math.max(0,Math.min(100,total?100*Number(value)/total:0))+"%");
    track.append(fill);item.append(head,track);container.append(item);
  }
}
function rows(id,values){
  const container=$(id);container.replaceChildren();
  for(const [name,value] of Object.entries(values||{}).sort(([a],[b])=>a.localeCompare(b))){
    const row=document.createElement("div");row.className="data-row";
    const left=document.createElement("span"),right=document.createElement("strong");
    left.textContent=label(name);right.textContent=number(value);row.append(left,right);container.append(row);
  }
}
function render(data){
  setText("tenant",data.tenant);setText("ledger",number(data.ledger.seq));
  setText("integrity","Ledger and projections verified");
  setText("budget",number(data.budget_remaining));
  setText("memory",number(Object.values(data.current_memory).reduce((a,b)=>a+b,0)));
  setText("stale",number(data.stale_assessments)+" stale assessments");
  setText("digest",data.ledger.digest);
  bars("tasks",data.tasks,["complete"],["failed","blocked","canceled"]);
  bars("trust",Object.fromEntries(Object.entries(data.trust_levels).map(([k,v])=>["L"+k,v])),["L4","L5"],["L1"]);
  bars("calls",data.calls,["complete"],["indeterminate","reserved"]);
  bars("approvals",data.approvals,["approved","consumed"],["pending","rejected"]);
  bars("knowledge",data.current_memory,["trusted"],["quarantined"]);
  bars("models",data.models,["complete"],["reserved","indeterminate"]);
  bars("plans",data.plans,["approved","committed"],["proposed"]);
  bars("rollouts",data.rollouts,["promoted","completed"],["rolled_back","canary"]);
  bars("incidents",data.incidents,["recovered","closed"],["open","contained"]);
  bars("forecasts",data.forecasts,["settled"],["pending","invalidated"]);
  bars("effects",data.effects,["confirmed"],["queued","dispatching","ambiguous","confirmed_stale","sealed"]);
  bars("qualification",data.qualification,["qualified"],["registered","rejected"]);
  bars("shadowStudies",data.shadow_studies,["qualified"],["registered","active","rejected"]);
  bars("recoveryDrills",data.recovery_drills,["qualified"],["registered","rejected"]);
  bars("recoveryGenomes",data.recovery_genomes,["qualified"],["proposed","rejected"]);
  bars("researchPortfolios",data.research_portfolios,["endorsed"],["proposed","rejected"]);
  bars("circuits",data.circuits,["closed"],["open","half_open"]);
  $("snapshot").hidden=!data.can_snapshot;
  rows("projections",data.projection_counts);
  $("dashboard").hidden=false;$("auth").hidden=true;$("actions").hidden=false;
  $("connection").classList.add("connected");setText("connection","Connected");
}

async function refresh(){
  if(!token)return;
  const current=++generation;
  $("refresh").disabled=true;error("");
  try{
    const data=await api("/v1/ops/summary");
    if(current!==generation)return;
    render(data);
  }catch(e){
    if(current!==generation)return;
    disconnect(false);
    error(e.message);
  }finally{$("refresh").disabled=false;}
}
function disconnect(clear=true){
  token=null;generation++;
  $("dashboard").hidden=true;$("actions").hidden=true;$("auth").hidden=false;
  $("token").value="";$("connection").classList.remove("connected");setText("connection","Not connected");
  for(const id of ["tenant","ledger","budget","memory","digest","snapshotDigest","snapshotSeq"]){setText(id,"—");}
  setText("snapshotNote","");
  for(const id of ["tasks","trust","calls","approvals","knowledge","models","plans","rollouts","incidents","circuits","forecasts","effects","qualification","shadowStudies","recoveryDrills","recoveryGenomes","researchPortfolios","projections"]){$(id).replaceChildren();}
  if(clear)error("");
}
$("login").addEventListener("submit",async e=>{
  e.preventDefault();token=$("token").value;$("token").value="";await refresh();
});
$("refresh").addEventListener("click",refresh);
$("disconnect").addEventListener("click",()=>disconnect());
$("snapshot").addEventListener("click",async()=>{
  $("snapshot").disabled=true;const current=generation;
  try{
    const data=await api("/v1/audit/snapshot");
    if(current!==generation)return;
    setText("snapshotDigest",data.digest);setText("snapshotSeq",number(data.through));
    setText("snapshotNote","Sealed state digest verified by server replay.");
  }catch(e){if(current===generation)error(e.message);}
  finally{$("snapshot").disabled=false;}
});
