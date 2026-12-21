from getpass import getpass
from backend.app.auth import db, migrate, password_hash, now, audit, valid_email
from backend.app.settings import Settings
from uuid import uuid4

settings=Settings(); migrate(settings)
username=input('admin username: ').strip(); email=input('admin email: ').strip().lower(); password=getpass('admin password (12+): ')
if not valid_email(email): raise SystemExit('invalid email format')
if len(password)<12: raise SystemExit('password too short')
try:
    with db(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO users(id,username,email,password_hash,role,created_at,updated_at) VALUES(%s,%s,%s,%s,'admin',%s,%s)", (str(uuid4()),username,email,password_hash.hash(password),now(),now()))
except Exception as exc:
    if exc.__class__.__name__ == 'IntegrityError': raise SystemExit('admin username or email already exists; no changes made')
    raise
print('admin created')
audit(settings, None, 'admin_initialize', 'user', 'success')
