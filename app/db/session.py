from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.core.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True, hide_parameters=True, pool_timeout=10,
                       connect_args={"connect_timeout": 10})

session_local = sessionmaker(autocommit=False, autoflush=False, bind=engine)

