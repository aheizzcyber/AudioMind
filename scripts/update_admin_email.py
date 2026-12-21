from getpass import getpass
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.app.auth import db, migrate, password_hash, now, audit, valid_email
from backend.app.settings import Settings

settings = Settings(); migrate(settings)
username = input('admin username: ').strip()
current_password = getpass('current admin password: ')
new_email = input('new admin email: ').strip().lower()
if not valid_email(new_email): raise SystemExit('invalid email format')
with db(settings) as conn:
    with conn.cursor() as cur:
        cur.execute("SELECT id,password_hash,role,status FROM users WHERE username=%s", (username,)); user=cur.fetchone()
        if not user or user['role'] != 'admin' or user['status'] != 'active' or not password_hash.verify(current_password,user['password_hash']): raise SystemExit('admin credentials rejected')
        try: cur.execute("UPDATE users SET email=%s,updated_at=%s WHERE id=%s", (new_email,now(),user['id']))
        except Exception as exc:
            if exc.__class__.__name__ == 'IntegrityError': raise SystemExit('email already exists; no changes made')
            raise
audit(settings,user['id'],'admin_email_update','user','success',user['id'])
print('admin email updated')
