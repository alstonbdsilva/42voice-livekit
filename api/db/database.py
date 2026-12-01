import os

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker

DATABASE_URL = os.environ["DATABASE_URL"]

connect_args = {}
if any(k in DATABASE_URL for k in ["pooler.supabase.com", ":6543", "prepared_statement_cache_size=0", "pgbouncer=true"]):
    connect_args = {"statement_cache_size": 0, "prepared_statement_cache_size": 0}

engine = create_async_engine(DATABASE_URL, echo=True, pool_pre_ping=True, connect_args=connect_args)
async_session = sessionmaker(engine)
