#!/usr/bin/env python3
"""Smoke checks for auth, access isolation and admin-only backup preview."""
import json, os, sqlite3, subprocess, sys, tempfile, time, urllib.request, urllib.error, http.cookiejar
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
tmp=Path(tempfile.mkdtemp(prefix='duarte-repay-test-'))
env=os.environ.copy(); env.update({'DATA_DIR':str(tmp),'REEMBOLSO_DB_PATH':str(tmp/'test.sqlite3'),'REEMBOLSO_UPLOAD_DIR':str(tmp/'receipts'),'PORT':'18771','COOKIE_SECURE':'0','SESSION_SECRET':'smoke-secret-not-for-production','ADMIN_BOOTSTRAP_PASSWORD':'AdminTeste-2026!','ADMIN_BOOTSTRAP_CPF':'12345678901','ADMIN_BOOTSTRAP_NAME':'Admin de teste'})
# Start from the pre-migration schema to prove existing user rows remain compatible.
legacy=sqlite3.connect(env['REEMBOLSO_DB_PATH'])
legacy.execute("CREATE TABLE users(username TEXT PRIMARY KEY,password_hash TEXT NOT NULL,email TEXT NOT NULL DEFAULT '',role TEXT NOT NULL DEFAULT 'usuario',full_name TEXT NOT NULL,cpf TEXT NOT NULL UNIQUE,phone TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL)")
legacy.execute('INSERT INTO users(username,password_hash,email,role,full_name,cpf,phone,created_at) VALUES(?,?,?,?,?,?,?,?)',('legacy-user','legacy-hash','legacy@example.org','usuario','Usuário legado','22222222222','','2026-01-01T00:00:00+00:00'))
legacy.commit();legacy.close()
p=subprocess.Popen([sys.executable,str(ROOT/'server.py')],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
base='http://127.0.0.1:18771'
def req(path,method='GET',data=None,cookie=None,headers=None):
    h=dict(headers or {})
    if cookie:h['Cookie']=cookie
    if data is not None:h['Content-Type']='application/json'
    q=urllib.request.Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers=h,method=method)
    try:
        with urllib.request.urlopen(q,timeout=5) as r:return r.status,r.headers, r.read()
    except urllib.error.HTTPError as e:return e.code,e.headers,e.read()
def wait():
    for _ in range(50):
        try:
            if req('/api/health')[0]==200:return
        except Exception:pass
        time.sleep(.1)
    raise AssertionError('Server did not start')
try:
    wait()
    assert req('/')[0]==200
    status,headers,body=req('/api/login','POST',{'login':'12345678901','password':'AdminTeste-2026!'})
    assert status==200,(status,body)
    cookie=headers.get('Set-Cookie').split(';',1)[0]
    assert req('/api/summary',cookie=cookie)[0]==200
    status,_,body=req('/api/admin/users/update','POST',{'username':'admin','name':'Admin de teste','email':'','phone':'','status':'BLOCKED'},cookie)
    assert status==409,(status,body)
    status,_,body=req('/api/register','POST',{'name':'Colaborador teste','cpf':'98765432100','phone':'11912345678','email':'teste@example.org','password':'Colaborador-Teste-1'})
    assert status==201,(status,body)
    status,headers,body=req('/api/login','POST',{'login':'98765432100','password':'Colaborador-Teste-1'})
    assert status==200
    worker=headers.get('Set-Cookie').split(';',1)[0]
    status,_,body=req('/api/reimbursements','POST',{'description':'Teste ambiente','category':'OUTROS','costCenter':'ADMINISTRATIVO','amount':12.34,'date':'2026-10-14'},worker)
    assert status==201,(status,body)
    assert req('/api/reimbursements',cookie=worker)[0]==200
    assert req('/api/import/confirm','POST',{'previewToken':'abc','confirm':True},worker)[0]==403
    assert req('/api/reimbursements?owner=98765432100',cookie=cookie)[0]==200
    status,_,body=req('/api/admin/users',cookie=cookie)
    assert status==200,(status,body)
    users=json.loads(body)['items']
    assert any(x['username']=='98765432100' for x in users)
    legacy_user=next(x for x in users if x['username']=='legacy-user')
    assert legacy_user['status']=='ACTIVE' and legacy_user['name']=='Usuário legado' and 'missing_phone' in legacy_user['issues']
    assert req('/api/admin/users',cookie=worker)[0]==403
    update={'username':'98765432100','name':'Colaboradora atualizada','email':'ATUALIZADO@example.org','phone':'(11) 91234-5678','status':'ACTIVE'}
    assert req('/api/admin/users/update','POST',update,worker)[0]==403
    status,_,body=req('/api/admin/users/update','POST',update,cookie)
    assert status==200,(status,body)
    status,_,body=req('/api/admin/users?q=ATUALIZADO%40example.org',cookie=cookie)
    assert status==200
    edited=json.loads(body)['items'][0]
    assert edited['name']=='Colaboradora atualizada' and edited['email']=='atualizado@example.org' and edited['phone']=='11912345678'
    assert edited['lastAdminChange']['actor']=='admin'
    assert set(json.loads(edited['lastAdminChange']['changed_fields']))=={'name','email'}
    status,_,body=req('/api/admin/users/update','POST',{'username':'98765432100','name':edited['name'],'email':edited['email'],'phone':edited['phone'],'status':'BLOCKED'},cookie)
    assert status==200,(status,body)
    assert req('/api/summary',cookie=worker)[0]==401
    assert req('/api/login','POST',{'login':'98765432100','password':'Colaborador-Teste-1'})[0]==403
    assert req('/api/recover','POST',{'cpf':'98765432100','email':'atualizado@example.org','phone':'11912345678','password':'NovaSenha-Segura-2026'})[0]==403
    status,_,body=req('/api/admin/users/update','POST',{'username':'98765432100','name':edited['name'],'email':edited['email'],'phone':edited['phone'],'status':'ACTIVE'},cookie)
    assert status==200,(status,body)
    status,_,body=req('/api/recover','POST',{'cpf':'98765432100','email':'atualizado@example.org','phone':'(11) 91234-5678','password':'NovaSenha-Segura-2026'})
    assert status==200,(status,body)
    assert req('/api/login','POST',{'login':'98765432100','password':'NovaSenha-Segura-2026'})[0]==200
    assert req('/static/logo.png')[0]==200
    print('OK: autenticação, gerenciamento de usuários, autorização administrativa, atualização de contato, bloqueio, revogação de sessões, recuperação, auditoria e arquivos estáticos.')
finally:
    p.terminate()
    try:p.wait(timeout=3)
    except:p.kill()
