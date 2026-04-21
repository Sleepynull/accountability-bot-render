import asyncio
import database as db
import aiosqlite

async def debug_consequences():
    partner_id = 303302808903057410  # Your Discord ID
    
    print("=== Checking all consequence assignments ===")
    async with aiosqlite.connect(db.DATABASE_NAME) as database:
        database.row_factory = aiosqlite.Row
        
        # Get ALL consequence assignments
        async with database.execute("""
            SELECT ap.id, ap.partner_id, ap.completion_status, ap.submitted_at, 
                   p.title, u.username as member_name
            FROM assigned_rewards_consequences ap
            JOIN consequences p ON ap.item_id = p.id
            JOIN users u ON ap.member_id = u.user_id
            WHERE ap.type = 'consequence'
            ORDER BY ap.id DESC
        """) as cursor:
            all_assignments = await cursor.fetchall()
            print(f"\nTotal consequence assignments: {len(all_assignments)}")
            for row in all_assignments:
                print(f"  ID: {row['id']}, Status: {row['completion_status']}, "
                      f"Partner: {row['partner_id']}, Title: {row['title']}, "
                      f"Sub: {row['member_name']}, Submitted: {row['submitted_at']}")
    
    print(f"\n=== Checking autocomplete query for partner {partner_id} ===")
    pending_items = await db.get_pending_consequence_assignments_for_autocomplete(partner_id)
    print(f"Autocomplete returned: {len(pending_items)} items")
    for item in pending_items:
        print(f"  {item}")
    
    print("\n=== Checking get_pending_consequences function ===")
    pending_consequences = await db.get_pending_consequences(partner_id)
    print(f"get_pending_consequences returned: {len(pending_consequences)} items")
    for pun in pending_consequences:
        print(f"  {pun}")

if __name__ == "__main__":
    asyncio.run(debug_consequences())
