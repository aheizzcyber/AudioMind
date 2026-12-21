import { useEffect, useState } from 'react';
import { Alert, Button, Table } from 'antd';
import { json, errorText } from './api';
import { auth } from './authClient';
type Experiment = { id:string; split:string; method:string; strategy:string; retrieval:Record<string,number|null>; latency:Record<string,number|null>; citation:{value:number|null}; reranker?:{status:string}; ragas:{status:string}; status_counts:Record<string,number> };
const metric=(v:number|null|undefined)=>v==null?'NOT_RUN':v.toFixed(4);
export function EvaluationResults(){
 const [rows,setRows]=useState<Experiment[]>([]),[error,setError]=useState('');
 useEffect(()=>{void json<{items:Experiment[]}>(auth.token,'/evaluation/artifacts/summary').then(r=>setRows(r.items)).catch(e=>setError(errorText(e)));},[]);
 function exportCsv(){
  const values=[['实验','集合','方法','策略','精排','Hit@5','Recall@5','MRR@5','Citation','P50','P95','RAGAS'],...rows.map(r=>[r.id,r.split,r.method,r.strategy,r.reranker?.status??'UNKNOWN',metric(r.retrieval.hit_rate_at_k),metric(r.retrieval.recall_at_k),metric(r.retrieval.mrr_at_k),metric(r.citation.value),metric(r.latency.p50_ms),metric(r.latency.p95_ms),r.ragas.status])];
  const url=URL.createObjectURL(new Blob(['\ufeff'+values.map(row=>row.map(v=>'"'+String(v).replaceAll('"','""')+'"').join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
  const link=document.createElement('a');link.href=url;link.download='evaluation.csv';link.click();URL.revokeObjectURL(url);
 }
 return <section className="panel"><h2>历史实验对照</h2><Alert type="warning" title="工程基线，黄金集待复审" description="存在模板近重复和来源交叉；PASS 仅表示执行成功，DEGRADED 不代表精排通过。"/>{error&&<Alert type="error" title={error}/>}<Button onClick={exportCsv} disabled={!rows.length}>导出 CSV</Button><Table rowKey="id" dataSource={rows} scroll={{x:1600}} columns={[
 {title:'实验',dataIndex:'id'},{title:'集合',dataIndex:'split'},{title:'方法',dataIndex:'method'},{title:'策略',dataIndex:'strategy'},
 {title:'执行',render:(_,r)=>r.status_counts.FAIL?'FAIL':r.status_counts.NOT_RUN?'NOT_RUN':'PASS'},
 {title:'精排',render:(_,r)=>r.reranker?.status??'UNKNOWN'},
 ...['hit_rate_at_k','recall_at_k','mrr_at_k'].map(key=>({title:key,render:(_:unknown,r:Experiment)=>metric(r.retrieval[key])})),
 {title:'Citation',render:(_,r)=>metric(r.citation.value)},{title:'P50 ms',render:(_,r)=>metric(r.latency.p50_ms)},{title:'P95 ms',render:(_,r)=>metric(r.latency.p95_ms)},
 ...['Context Precision','Context Recall','Faithfulness','Answer Relevancy'].map(name=>({title:name,render:(_:unknown,r:Experiment)=>r.ragas.status}))
 ]}/></section>;
}
