from backend.app.import_runs import ImportRun, estimate_storage

def test_run_isolated_cleanup_plan():
    r=ImportRun(document_ids=['d'],version_ids=['v'],parent_chunk_ids=['p'],child_chunk_ids=['c'])
    r.fail(); r.transition('rolled_back'); plan=r.cleanup_plan(); assert r.status=='rolled_back' and plan['child_chunk_ids']==['c'] and plan['import_run_id']==r.import_run_id

def test_estimate_is_deterministic():
    x=estimate_storage(28,100,200,1000); assert x['dense_bytes']==200*1024*4 and x['total_bytes_estimate']>x['dense_bytes']

def test_activation_requires_verified():
    r=ImportRun()
    try: r.complete()
    except ValueError: pass
    else: raise AssertionError('未核验批次不得激活')
    for state in ('mysql_staged','vectors_generated','milvus_written','verified'):
        r.transition(state)
    r.complete(); assert r.status=='candidate_active'
