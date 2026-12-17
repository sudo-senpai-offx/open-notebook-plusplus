import asyncio, sys
sys.path.insert(0, '.')
from open_notebook.database.repository import repo_query

def unwrap(rows):
    if not rows:
        return []
    if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], list):
        return rows[0]
    return rows

async def check():
    edges = unwrap(await repo_query('SELECT in, out FROM reference LIMIT 5'))
    for e in edges:
        in_val = e.get('in')
        out_val = e.get('out')
        print('in: ' + repr(in_val) + ' (type: ' + type(in_val).__name__ + ')')
        print('out: ' + repr(out_val) + ' (type: ' + type(out_val).__name__ + ')')
        print()

asyncio.run(check())
