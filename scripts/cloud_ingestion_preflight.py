"""云端导入前置许可与排除预检；只读读取 Trae 交付，不上传数据。"""
from __future__ import annotations
import json, uuid
from pathlib import Path

def read(path): return [json.loads(x) for x in Path(path).read_text(encoding='utf-8').splitlines() if x.strip()]

def main(root: Path, out: Path):
    docs=read(root/'data/processed/candidates.jsonl'); sources={x['source_id']:x for x in read(root/'data/sources.jsonl')}; excluded=read(root/'data/processed/exclusions.jsonl'); rejected={x['document_id'] for x in read(root/'data/rejected/documents.jsonl')}
    exmap={x['document_id']:x for x in excluded if x.get('scope')=='document'}; section={}
    for x in excluded:
        if x.get('scope')=='section': section.setdefault(x['document_id'],set()).update(x.get('section_paths',[]))
    rows=[]
    for d in docs:
        s=sources.get(d['source_id'],{}); reasons=[]; status='allowed'
        if d['document_id'] in rejected: status='denied'; reasons.append('rejected 文档')
        if d['document_id'] in exmap: status='denied'; reasons.append('文档级 exclusion')
        if not (s.get('license_verified') is True and s.get('enabled') is True and s.get('license_evidence_url') and s.get('attribution')):
            status='manual_review'; reasons.append('来源许可证据或归属不完整')
        if d.get('license') != s.get('license'):
            status='manual_review'; reasons.append('文档与来源许可不一致')
        use=str(s.get('allowed_use',''))
        if 'noncommercial' in use:
            status='manual_review'; reasons.append('非商业许可的云端存储/处理范围需人工确认')
        if d.get('review_status')!='pending' or d.get('state')!='pending_review':
            status='denied'; reasons.append('非候选 pending 状态')
        rows.append({'import_eligible':status,'document_id':d['document_id'],'version_id':d['version_id'],'source_id':d['source_id'],'license':d.get('license'),'license_url':s.get('license_evidence_url'),'attribution':s.get('attribution'),'commercial_use':('commercial' in use),'translation_origin':d.get('translation_origin'),'review_status':d.get('review_status'),'excluded_sections':sorted(section.get(d['document_id'],set())),'reason':reasons})
    (out/'cloud_ingestion_manifest.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in rows)+'\n',encoding='utf-8')
    run_id=str(uuid.uuid4())
    import_rows=[{'import_run_id':run_id,'document_id':x['document_id'],'version_id':x['version_id'],'status':'planned' if x['import_eligible']=='allowed' else 'skipped','reason':x['reason']} for x in rows]
    (out/'import_run_manifest.jsonl').write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in import_rows)+'\n',encoding='utf-8')
    counts={k:sum(x['import_eligible']==k for x in rows) for k in ('allowed','denied','manual_review')}
    report=f"""# Cloud ingestion preflight\n\n- total candidates: {len(rows)}\n- allowed: {counts['allowed']}\n- denied: {counts['denied']}\n- manual_review: {counts['manual_review']}\n- source: {root}\n\n本报告仅为自动许可与排除预检，不代表云端授权；非商业许可因云端存储/处理范围未在证据中明确而 fail-closed。excluded_sections 在分块前应用，禁止父块回溯带回。\n"""
    (out/'cloud_ingestion_preflight_report.md').write_text(report,encoding='utf-8')
    print(json.dumps({'import_run_id':run_id,'counts':counts,'uploaded':0},ensure_ascii=False))
if __name__=='__main__':
    import sys; main(Path(sys.argv[1]),Path(sys.argv[2]))
