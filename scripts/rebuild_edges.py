import asyncio, sys
sys.path.insert(0, '.')
from open_notebook.database.repository import repo_query, repo_relate, repo_delete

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

async def rebuild():
    # Delete all existing reference edges
    await repo_query('DELETE FROM reference')
    print('Deleted all reference edges')
    
    # Get all sources with their notebook_id
    sources = unwrap(await repo_query('SELECT id, notebook_id FROM source WHERE notebook_id IS NOT NONE'))
    print(f'Total sources: {len(sources)}')
    
    backfilled = 0
    errors = 0
    for s in sources:
        sid = clean_id(s.get('id'))
        nid = clean_id(s.get('notebook_id'))
        if not sid or not nid:
            continue
        try:
            await repo_relate(sid, 'reference', nid, {})
            backfilled += 1
        except Exception as ex:
            errors += 1
            if errors <= 5:
                print(f'  Error: {sid} -> {nid}: {ex}')
    
    print(f'Backfilled: {backfilled}, Errors: {errors}')
    
    # Verify
    edges = unwrap(await repo_query('SELECT in, out FROM reference'))
    print(f'Total reference edges: {len(edges)}')

asyncio.run(rebuild())
