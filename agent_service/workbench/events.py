"""Audit event writer shared by manual and Agent tasks."""


async def record_event(db, task_id, actor, action, status, message):
    await db.execute("""
        INSERT INTO workbench_events (task_id, actor, action, status, message)
        VALUES (%s, %s, %s, %s, %s)
    """, (task_id, actor, action, status, message))
