#!/usr/bin/env python3
"""Smoke checks for auth, access isolation and admin-only backup preview."""
import json, os, sqlite3, subprocess, sys, tempfile, time, urllib.request, urllib.error, http.cookiejar, io, zipfile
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
def upload(path, filename, content, cookie):
    boundary='----DuarteRepaySmokeBoundary'
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\nContent-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet\r\n\r\n').encode()+content+f'\r\n--{boundary}--\r\n'.encode()
    request=urllib.request.Request(base+path,data=body,headers={'Cookie':cookie,'Content-Type':f'multipart/form-data; boundary={boundary}'},method='POST')
    try:
        with urllib.request.urlopen(request,timeout=10) as response:return response.status,response.read()
    except urllib.error.HTTPError as error:return error.code,error.read()
def minimal_xlsx():
    headers=['id','usuario','nome','despesa','categoria','c_custo','valor','status','data','caminho_arquivo']
    values=['1001','98765432100','Colaboradora atualizada','Backup de teste','OUTROS','ADMINISTRATIVO','12.34','PAGO','2026-10-15','']
    def inline(ref,value):
        import xml.sax.saxutils
        return f'<c r="{ref}" t="inlineStr"><is><t>{xml.sax.saxutils.escape(value)}</t></is></c>'
    cells=''.join(inline(f'{chr(65+i)}1',v) for i,v in enumerate(headers))
    row2=[]
    for i,value in enumerate(values):
        ref=f'{chr(65+i)}2'
        row2.append(f'<c r="{ref}"><v>{value}</v></c>' if i==6 else inline(ref,value))
    sheet=f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1">{cells}</row><row r="2">{"".join(row2)}</row></sheetData></worksheet>'
    files={
      'xl/workbook.xml':'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Backup" sheetId="1" r:id="rId1"/></sheets></workbook>',
      'xl/_rels/workbook.xml.rels':'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
      'xl/worksheets/sheet1.xml':sheet}
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        for name,content in files.items():archive.writestr(name,content)
    return output.getvalue()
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
    # Validate the XLSX upload preview and explicit restore in an isolated, empty test DB.
    status,body=upload('/api/import/preview','backup.xlsx',minimal_xlsx(),cookie)
    assert status==200,body
    preview=json.loads(body)['preview']
    assert preview['count']==1 and preview['totalCents']==1234 and preview['statuses']['PAGO']==1 and not preview['unmatchedUsers'],preview
    with sqlite3.connect(env['REEMBOLSO_DB_PATH']) as test_db:test_db.execute('DELETE FROM reimbursements')
    status,_,body=req('/api/import/confirm','POST',{'previewToken':preview['previewToken'],'confirm':True},cookie)
    assert status==200,(status,body)
    with sqlite3.connect(env['REEMBOLSO_DB_PATH']) as test_db:
        imported=test_db.execute('SELECT COUNT(*),MIN(status),SUM(amount_cents) FROM reimbursements').fetchone()
    assert imported==(1,'PAGO',1234),imported
    print('OK: autenticação, gerenciamento de usuários, autorização administrativa, recuperação, auditoria e importação/restauração XLSX.')
finally:
    p.terminate()
    try:p.wait(timeout=3)
    except:p.kill()
