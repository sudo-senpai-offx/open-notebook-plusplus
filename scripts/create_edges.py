import asyncio, sys
sys.path.insert(0, '.')
from open_notebook.database.repository import repo_query, repo_relate

def unwrap(rows):
    if not rows:
        return []
    if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], list):
        return rows[0]
    return rows

def clean_id(raw):
    if raw is None:
        return None
    if isinstance(raw, dict):
        raw = raw.get('id', str(raw))
    raw = str(raw).replace('`', '').replace('⟨', '').replace('⟩', '')
    return raw

async def create_edges():
    sources = unwrap(await repo_query('SELECT id, notebook_id FROM source WHERE notebook_id IS NOT NONE'))
    edges = unwrap(await repo_query('SELECT in, out FROM reference'))
    
    edge_source_ids = set()
    for e in edges:
        sid = clean_id(e.get('in'))
        edge_source_ids.add(sid)
    
    missing = []
    for s in sources:
        sid = clean_id(s.get('id'))
        nid = clean_id(s.get('notebook_id'))
        if sid not in edge_source_ids:
            missing.append((sid, nid))
    
    print(f'Total sources: {len(sources)}')
    print(f'Existing edges: {len(edges)}')
    print(f'Missing edges: {len(missing)}')
    
    backfilled = 0
    errors = 0
    for sid, nid in missing:
        try:
            await repo_relate(sid, 'reference', nid, {})
            backfilled += 1
        except Exception as ex:
            errors += 1
            print(f'  Error: {sid} -> {nid}: {ex}')
    
    print(f'Backfilled: {backfilled}, Errors: {errors}')

asyncio.run(create_edges())
