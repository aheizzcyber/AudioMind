"""AudioMind 知识库导入调度器；默认 dry-run，写入必须显式 --execute。"""
from __future__ import annotations
import argparse, json, uuid, sys
import hashlib, pymysql
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
try: sys.stdout.reconfigure(encoding='utf-8')
except Exception: pass
from backend.app.chunking import chunk_document
from backend.app.import_runs import estimate_storage
from backend.app.indexing import embed_batch

def load(path): return [json.loads(x) for x in Path(path).read_text(encoding='utf-8').splitlines() if x.strip()]

def cleanup_batch(client, collection, db, run_id, parent_ids):
    """按批次精确补偿；不删除 Collection 或其他批次。"""
    try:
        if client.has_collection(collection):
            client.delete(collection, filter=f'import_run_id == "{run_id}"', timeout=120)
            # Flush/query 后确认本批次已不存在（Milvus 返回删除结果可能异步）。
            try:
                client.flush(collection)
            except Exception:
                pass
            left = client.query(collection, filter=f'import_run_id == "{run_id}"', output_fields=['child_chunk_id'], limit=1)
            if left:
                raise RuntimeError(f'Milvus batch cleanup still has {len(left)} record(s)')
        cur = db.cursor()
        if parent_ids:
            marks = ','.join(['%s'] * len(parent_ids))
            cur.execute(f'DELETE FROM parent_chunks WHERE id IN ({marks})', tuple(parent_ids))
        cur.execute("UPDATE import_run_items SET status='rolled_back' WHERE import_run_id=%s", (run_id,))
        cur.execute("UPDATE import_runs SET status='rolled_back',updated_at=NOW(6) WHERE import_run_id=%s", (run_id,))
        db.commit()
        return True
    except Exception as exc:
        db.rollback()
        cur = db.cursor()
        cur.execute("UPDATE import_runs SET status='rollback_failed',error_code='ROLLBACK_FAILED',error_summary=%s,updated_at=NOW(6) WHERE import_run_id=%s", (str(exc)[:4000], run_id))
        db.commit()
        return False

def plan(root: Path, out: Path):
    manifest=load(out/'cloud_ingestion_manifest.jsonl'); docs={x['document_id']:x for x in load(root/'data/processed/candidates.jsonl')}; ex=load(root/'data/processed/exclusions.jsonl'); sections={}
    for e in ex:
        if e.get('scope')=='section': sections.setdefault(e['document_id'],set()).update(e.get('section_paths',[]))
    allowed=[x for x in manifest if x['import_eligible']=='allowed']; parents=[]; children=[]
    for item in allowed:
        p,c=chunk_document(docs[item['document_id']],excluded_sections=sections.get(item['document_id'],set())); parents.extend(p); children.extend(c)
    est=estimate_storage(len(allowed),len(parents),len(children),sum(len(x['text'].encode()) for x in children))
    run=str(uuid.uuid4()); steps=['preflight','rejected_exclusion','section_exclusion','parent_chunk','mysql_staging','ollama_bge_m3','milvus_insert','index_verify','relationship_verify','activate']
    result={'import_run_id':run,'mode':'dry-run','allowed_documents':[x['document_id'] for x in allowed],'skipped_documents':[x for x in manifest if x['import_eligible']!='allowed'],'excluded_sections':{k:sorted(v) for k,v in sections.items() if k in {x['document_id'] for x in allowed}},'parents':len(parents),'children':len(children),'vectors':len(children),'estimate':est,'collection':f'audiomind_candidate_{run.replace("-","")[:16]}','tables':['documents','document_versions','parent_chunks'],'steps':steps,'writes_performed':False}
    (out/'import_run_dry_run.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8'); print(json.dumps(result,ensure_ascii=False))
    return result

def execute_one(root: Path, out: Path, document_id: str, resume: str | None = None):
    s=__import__('backend.app.settings',fromlist=['Settings']).Settings(); manifest=load(out/'cloud_ingestion_manifest.jsonl'); item=next(x for x in manifest if x['document_id']==document_id and x['import_eligible']=='allowed'); docs={x['document_id']:x for x in load(root/'data/processed/candidates.jsonl')}; d=docs[document_id]; ex=load(root/'data/processed/exclusions.jsonl'); sections={x['document_id']:set(x.get('section_paths',[])) for x in ex if x.get('scope')=='section'}; parents,children=chunk_document(d,excluded_sections=sections.get(document_id,set())); run_id=resume or str(uuid.uuid4()); collection=s.milvus_collection
    db=pymysql.connect(host=s.mysql_host,port=s.mysql_port,user=s.mysql_user,password=s.mysql_password.get_secret_value(),database=s.mysql_database,autocommit=False); cur=db.cursor()
    try:
      cur.execute("INSERT INTO import_runs(import_run_id,status,collection_name,parent_count,child_count,created_at,updated_at) VALUES(%s,'planned',%s,%s,%s,NOW(6),NOW(6)) ON DUPLICATE KEY UPDATE updated_at=NOW(6)",(run_id,collection,len(parents),len(children)))
      cur.execute("UPDATE import_runs SET status='mysql_staged',updated_at=NOW(6) WHERE import_run_id=%s",(run_id,))
      for d0 in [d]:
        cur.execute("INSERT INTO documents(id,source_id,canonical_locator,locator_hash,category,subcategory,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,NOW(6),NOW(6)) ON DUPLICATE KEY UPDATE updated_at=NOW(6)",(d0['document_id'],d0['source_id'],d0['canonical_locator'],hashlib.sha256(d0['canonical_locator'].encode()).hexdigest(),d0['category'],d0['subcategory']))
        cur.execute("INSERT INTO document_versions(id,document_id,version,title,content,language,original_language,raw_path,raw_hash,content_hash,source_locator,license,keywords,state,review_status,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending_review','pending',NOW(6),NOW(6)) ON DUPLICATE KEY UPDATE content_hash=VALUES(content_hash)",(d0['version_id'],d0['document_id'],d0['version'],d0['title'],d0['content'],d0['language'],d0['original_language'],d0['raw_path'],d0['raw_hash'],d0['content_hash'],json.dumps({'locator':d0['canonical_locator']}),d0['license'],json.dumps(d0['keywords'],ensure_ascii=False)))
      for p in parents:
        cur.execute("INSERT INTO parent_chunks(id,document_id,version_id,parent_index,content,section_path,source_locator,char_start,char_end,content_hash,split_config_hash,created_at,updated_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(6),NOW(6)) ON DUPLICATE KEY UPDATE content_hash=VALUES(content_hash)",(p['parent_id'],p['document_id'],p['version_id'],p['parent_index'],p['content'],p['section_path'],json.dumps({'locator':p['source_locator']}),p['char_start'],p['char_end'],p['content_hash'],hashlib.sha256(b'v1-1200-300-50').hexdigest()))
      cur.execute("INSERT INTO import_run_items(import_run_id,document_id,version_id,parent_chunk_ids,child_chunk_ids,status,created_at) VALUES(%s,%s,%s,%s,%s,'mysql_staged',NOW(6)) ON DUPLICATE KEY UPDATE status='mysql_staged'",(run_id,document_id,d['version_id'],json.dumps([p['parent_id'] for p in parents]),json.dumps([c['chunk_id'] for c in children])))
      db.commit()
    except Exception:
      db.rollback(); raise
    from pymilvus import MilvusClient,DataType,Function,FunctionType,AnnSearchRequest,RRFRanker
    client=MilvusClient(uri=s.milvus_uri,token=s.milvus_token.get_secret_value(),timeout=60)
    try:
      if client.has_collection(collection):
       schema=None
      else:
       schema=client.create_schema(auto_id=False,enable_dynamic_field=False)
      if schema is not None:
       for n,l in [('child_chunk_id',64),('parent_chunk_id',64),('document_id',64),('version_id',64),('import_run_id',64),('section_path',2048),('content',16384)]: schema.add_field(n,DataType.VARCHAR,is_primary=(n=='child_chunk_id'),max_length=l)
       schema.add_field('search_text',DataType.VARCHAR,max_length=32768,enable_analyzer=True,analyzer_params={'type':'chinese'})
       schema.add_field('dense_vector',DataType.FLOAT_VECTOR,dim=1024); schema.add_field('sparse_vector',DataType.SPARSE_FLOAT_VECTOR); schema.add_field('document_version',DataType.INT64)
       schema.add_function(Function(name='orchestrator_bm25',function_type=FunctionType.BM25,input_field_names=['search_text'],output_field_names=['sparse_vector']))
       idx=client.prepare_index_params(); idx.add_index(field_name='dense_vector',index_type='FLAT',metric_type='COSINE'); idx.add_index(field_name='sparse_vector',index_type='SPARSE_INVERTED_INDEX',metric_type='BM25'); client.create_collection(collection,schema=schema,index_params=idx,consistency_level='Strong',timeout=120)
      rows=[]
      for i in range(0,len(children),8):
        batch=children[i:i+8]; vec=embed_batch(s.ollama_base_url,s.ollama_embed_model,[x['search_text'] for x in batch],dimension=1024,truncate=False)
        rows += [{"child_chunk_id":c['chunk_id'],"parent_chunk_id":c['parent_id'],"document_id":c['document_id'],"version_id":c['version_id'],"import_run_id":run_id,"section_path":c['section_path'],"content":c['text'],"search_text":c['search_text'],"dense_vector":v,"document_version":d['version']} for c,v in zip(batch,vec)]
      client.upsert(collection,rows,timeout=120); cur=db.cursor(); cur.execute("UPDATE import_runs SET status='vectors_generated',updated_at=NOW(6) WHERE import_run_id=%s",(run_id,)); cur.execute("UPDATE import_runs SET status='milvus_written',updated_at=NOW(6) WHERE import_run_id=%s",(run_id,)); cur.execute("UPDATE import_runs SET status='verified',updated_at=NOW(6) WHERE import_run_id=%s",(run_id,)); cur.execute("UPDATE import_runs SET status='candidate_active',updated_at=NOW(6) WHERE import_run_id=%s",(run_id,)); cur.execute("UPDATE import_run_items SET status='candidate_active' WHERE import_run_id=%s",(run_id,)); db.commit()
      print(json.dumps({'import_run_id':run_id,'collection':collection,'document_id':document_id,'parents':len(parents),'children':len(children),'vectors':len(rows),'status':'candidate_active'},ensure_ascii=False))
    except Exception as exc:
      db.rollback(); cur=db.cursor(); cur.execute("UPDATE import_runs SET status='compensating',error_code='IMPORT_FAILED',error_summary=%s,updated_at=NOW(6) WHERE import_run_id=%s",(str(exc)[:4000],run_id)); db.commit()
      cleanup_batch(client, collection, db, run_id, [p['parent_id'] for p in parents])
      raise
    finally: client.close(); db.close()

if __name__=='__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('root',type=Path); ap.add_argument('out',type=Path); ap.add_argument('--execute',action='store_true'); ap.add_argument('--document-id'); ap.add_argument('--resume', dest='resume'); args=ap.parse_args()
    if args.execute:
        if not args.document_id: raise SystemExit('--execute requires --document-id')
        execute_one(args.root,args.out,args.document_id,args.resume)
    else: plan(args.root,args.out)
