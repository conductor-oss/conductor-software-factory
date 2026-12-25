"""Settings split by place: base (everything), dev (a laptop), test (pytest), prod (a server).

Every value comes from the environment (.env.example lists each one). The database is SQLite under DATA_DIR by
default and PostgreSQL when DATABASE_URL names one.
"""
