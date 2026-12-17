import asyncio, sys, json, time
sys.path.insert(0, '.')
import aiohttp

AUTH_TOKEN = "eeUf2oJkuQBT1ma9ngtNUfny1k6N"
BASE_URL = "http://localhost:5055"

async def get_all_sources(session):
    url = f"{BASE_URL}/api/sources?limit=100"
    headers = {"Authorization": f"Bearer {AUTH_TOKEN}"}
    async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        result = await resp.json()
        sources = result if isinstance(result, list) else result.get("sources", [])
        return sources

async def generate_cards(session, source_id, count=30):
    url = f"{BASE_URL}/api/study/generate-flashcards"
    headers = {"Authorization": f"Bearer {AUTH_TOKEN}", "Content-Type": "application/json"}
    payload = {"source_id": source_id, "count": count, "card_type": "basic"}
    try:
        async with session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=300)) as resp:
            result = await resp.json()
            if result.get("ok"):
                return source_id, result.get("generated", 0), result.get("skipped", 0), None
            else:
                return source_id, 0, 0, result.get("error", "Unknown error")
    except Exception as e:
        return source_id, 0, 0, str(e)

async def main():
    async with aiohttp.ClientSession() as session:
        sources = await get_all_sources(session)
        print(f"Total sources found: {len(sources)}")
        
        total_generated = 0
        total_skipped = 0
        errors = []
        
        for i, s in enumerate(sources):
            source_id = s.get("id", "")
            title = s.get("title", "")
            full_text = s.get("full_text", "")
            text_len = len(full_text) if full_text else 0
            
            # Determine card count based on text length
            if text_len < 1000:
                count = 5
            elif text_len < 5000:
                count = 10
            elif text_len < 15000:
                count = 20
            elif text_len < 30000:
                count = 30
            else:
                count = 50
            
            print(f"\n[{i+1}/{len(sources)}] {title[:50]} ({text_len} chars, {count} cards)")
            
            sid, gen, skipped, err = await generate_cards(session, source_id, count=count)
            
            if err:
                errors.append((source_id, title, err))
                print(f"  ERROR: {err}")
            else:
                total_generated += gen
                total_skipped += skipped
                print(f"  Generated: {gen}, Skipped: {skipped}")
            
            await asyncio.sleep(3)
        
        print(f"\n{'='*60}")
        print(f"TOTAL generated: {total_generated}, TOTAL skipped: {total_skipped}")
        if errors:
            print(f"Errors: {len(errors)}")
            for sid, title, err in errors:
                print(f"  {title[:50]} ({sid[:20]}): {err}")

asyncio.run(main())
