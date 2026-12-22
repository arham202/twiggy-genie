"""Database access: one connection pool, plus creating the tables and loading the dataset."""

import json
import os
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

ROOT = Path(__file__).parent.parent

# `async with pool.connection() as conn:` is one transaction: it commits at the end of the block
# and rolls back if an exception leaves it. prepare_threshold=None keeps it working behind the
# connection pooler that hosted Postgres uses. check replaces a connection that was cut while
# idle: free databases go to sleep, and without it the next visitor got an error.
pool = AsyncConnectionPool(
    os.environ["DATABASE_URL"],
    open=False,
    min_size=1,
    max_size=10,
    check=AsyncConnectionPool.check_connection,
    kwargs={"row_factory": dict_row, "prepare_threshold": None},
)


async def setup() -> None:
    await pool.open()
    async with pool.connection() as conn:
        await conn.execute("select pg_advisory_xact_lock(1)")  # two servers starting together take turns
        await conn.execute((ROOT / "app/schema.sql").read_text(encoding="utf-8"))
        if not await (await conn.execute("select 1 from restaurants limit 1")).fetchone():
            await load_dataset(conn)


async def load_dataset(conn) -> None:
    for table in ("restaurants", "dishes"):
        rows = json.loads((ROOT / f"data/{table}.json").read_text(encoding="utf-8"))
        columns = list(rows[0])
        async with conn.cursor().copy(f"copy {table} ({', '.join(columns)}) from stdin") as copy:
            for row in rows:
                await copy.write_row([row[column] for column in columns])
