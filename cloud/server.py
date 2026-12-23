import asyncio, os, secrets, time, re
from urllib.parse import urlsplit
from pathlib import Path
from aiohttp import web, WSMsgType
from playwright.async_api import async_playwright, Error
SECRET=os.environ.pop('OX_SECRET')
if len(SECRET)<32: raise RuntimeError('OX_SECRET must be at least 32 characters')
HOST='vertexaisearch.cloud.google'
INPUT=os.getenv('OX_INPUT','textarea, [contenteditable="true"][role="textbox"], [contenteditable="true"].ql-editor')
OUTPUT=os.getenv('OX_OUTPUT','model-response, [data-message-author-role="model"], [data-message-author-role="assistant"], .model-response-text, .response-content')
STOP=os.getenv('OX_STOP','button[aria-label*="Stop generating" i],button[aria-label*="Stop response" i],button[aria-label*="หยุด"]')
browser=None
ticket=None
active=None
verified=None
lock=asyncio.Lock()
import tempfile, signal
manual=None
profile=None
def manual_live():
    return manual is not None and manual.returncode is None

async def close_manual():
    global manual,profile,ticket
    if manual is None:return
    ticket=None
    if active is not None:await active.close()
    try:
        os.killpg(manual.pid,signal.SIGTERM)
        try:await asyncio.wait_for(manual.wait(),4)
        except asyncio.TimeoutError:pass
        os.killpg(manual.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    await manual.wait()
    manual=None
    if profile:
        profile.cleanup()
        profile=None

async def start_manual():
    global manual,profile
    if manual_live():return
    await close_manual()
    profile=tempfile.TemporaryDirectory(prefix='ox-manual-',ignore_cleanup_errors=True)
    manual=await asyncio.create_subprocess_exec('/usr/bin/chromium',
        '--user-data-dir='+profile.name,'--no-first-run','--no-default-browser-check',
        '--window-position=0,0','--window-size=1024,768','--disable-dev-shm-usage',
        '--disable-gpu','--no-sandbox','--incognito','about:blank',
        start_new_session=True,stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,
        env={'DISPLAY':os.environ.get('DISPLAY',':99'),'HOME':profile.name,'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8'})
    await asyncio.sleep(1.5)
    if not manual_live():
        await close_manual()
        raise web.HTTPServiceUnavailable(text='Chromium เปิดไม่สำเร็จ')

async def audit():
    # A new, short-lived context. The operator cannot pass a target or a profile.
    target='https://24pay.lol/'
    engine=await pw.chromium.launch(executable_path='/usr/bin/chromium',headless=True,
        args=['--disable-dev-shm-usage','--disable-gpu'])
    try:
        ctx=await engine.new_context(service_workers='block',accept_downloads=False,viewport={'width':390,'height':844})
        async def allow(route):
            r=route.request
            if r.method=='GET' and r.url.startswith(target) and r.resource_type in ('document','stylesheet','script','fetch'):
                await route.continue_()
            else:await route.abort()
        await ctx.route('**/*',allow)
        page=await ctx.new_page()
        result=await page.goto(target,wait_until='domcontentloaded',timeout=18000)
        if not result:raise web.HTTPBadGateway(text='เปิดหน้า 24pay.lol ไม่สำเร็จ')
        try:await page.locator('#login:visible, #install:visible').first.wait_for(timeout=4500)
        except Error:pass
        return {'http':result.status,'login':await page.locator('#login').first.is_visible(),
                'install':await page.locator('#install').first.is_visible(),
                'mobile':await page.evaluate('document.documentElement.scrollWidth<=innerWidth')}
    finally:await engine.close()

def gemini(p):
    u=urlsplit(p.url)
    return u.scheme=='https' and u.hostname==HOST
async def start():
    global browser,verified
    if browser and browser.is_connected(): return
    verified=None
    browser=await pw.chromium.launch(executable_path='/usr/bin/chromium',headless=False,
        args=['--window-size=1024,768','--window-position=0,0','--disable-dev-shm-usage','--disable-gpu','--disable-background-networking'])
    context=await browser.new_context(no_viewport=True,accept_downloads=False,permissions=[])
    page=await context.new_page()
    await page.goto('https://www.aipass.go.th/gemini-enterprise',wait_until='commit',timeout=20000)
async def page_and_box():
    if browser and browser.is_connected():
        for page in reversed(browser.contexts[0].pages):
            if gemini(page):
                boxes=page.locator(INPUT).filter(visible=True)
                if await boxes.count()==1:return page,boxes.first
    raise web.HTTPConflict(text='เปิดแชท Gemini Enterprise ใน Cloud Browser ก่อน หรือตรวจ OX_INPUT')
async def chat(page,box,text):
    if not gemini(page) or await page.locator(STOP).filter(visible=True).count():
        raise web.HTTPConflict(text='Gemini ยังไม่พร้อม')
    answers=page.locator(OUTPUT).filter(visible=True)
    before=await answers.all_inner_texts()
    if await box.evaluate("e => (e.value || e.innerText || '').trim()"):
        raise web.HTTPConflict(text='กรุณาล้างร่างข้อความใน Gemini')
    await box.fill(text,timeout=4000)
    if not gemini(page):raise web.HTTPConflict(text='ต้องเข้าสู่ระบบใหม่')
    await box.press('Enter',timeout=4000)
    prev='';stable=0
    for _ in range(110):
        await asyncio.sleep(.55)
        if not gemini(page):raise web.HTTPConflict(text='ต้องเข้าสู่ระบบใหม่')
        values=await answers.all_inner_texts()
        if len(values)<=len(before) or not values[-1].strip():continue
        val=values[-1].strip()
        stable=stable+1 if val==prev else 0
        prev=val
        if stable>=6 and not await page.locator(STOP).filter(visible=True).count():return val
    raise web.HTTPGatewayTimeout(text='ไม่พบคำตอบใหม่ ตรวจ Cloud Browser และ OX_OUTPUT ก่อนส่งซ้ำ')
async def control(req):
    global ticket,active,browser,verified
    if not secrets.compare_digest(req.headers.get('Authorization','').encode(),('Bearer '+SECRET).encode()):
        raise web.HTTPUnauthorized(text='ตรวจสอบรหัสจับคู่ Render')
    if lock.locked():raise web.HTTPTooManyRequests(text='กำลังประมวลผล')
    async with lock:
        op=req.match_info['op']
        if manual is not None and not manual_live():await close_manual()
        if op=='modes':
            return web.json_response({'manual':manual_live(),'legacy':bool(browser and browser.is_connected())})
        if op=='endmanual':
            await close_manual()
            return web.json_response({'ok':True})
        if op in ('manual','audit'):
            if browser and browser.is_connected():
                raise web.HTTPConflict(text='ปิดเบราว์เซอร์ API รุ่นเดิมก่อนเพื่อคืนหน่วยความจำ')
            if active is not None:raise web.HTTPConflict(text='ปิดหน้าควบคุมเดิมก่อน')
            if op=='audit':
                if manual_live():raise web.HTTPConflict(text='กดปิด Remote และล้างเซสชันก่อนตรวจเว็บ')
                await close_manual()
                return web.json_response(await audit())
            ticket=None
            await start_manual()
            ticket=(secrets.token_urlsafe(32),time.monotonic()+90)
            return web.json_response({'ticket':ticket[0]})
        if manual is not None:
            if op=='status':return web.json_response({'live':False})
            raise web.HTTPConflict(text='ปิด Remote และล้างเซสชันก่อนใช้งานโหมดอื่น')
        if op=='reset':
            ticket=verified=None
            if active:await active.close()
            if browser:await browser.close()
            browser=None
            return web.json_response({'ok':True})
        if op=='open':
            if active is not None:raise web.HTTPConflict(text='ปิดหน้าต่างควบคุมเดิมก่อน')
            await start()
            ticket=(secrets.token_urlsafe(32),time.monotonic()+90)
            return web.json_response({'ticket':ticket[0]})
        if op=='status':
            return web.json_response({'live':bool(browser and browser.is_connected() and verified and not verified.is_closed() and gemini(verified))})
        if active is not None:raise web.HTTPConflict(text='ปิดหน้าควบคุมระยะไกลก่อนทดสอบ')
        ticket=None
        page,box=await page_and_box()
        if op=='verify':
            verified=None
            out=await chat(page,box,'Reply with only OK')
            if not re.fullmatch(r'OK[.!]?',out,re.I):raise web.HTTPConflict(text='ยืนยันคำตอบ OK ไม่ได้')
            verified=page
            return web.json_response({'ok':True})
        if op!='chat' or verified is not page:raise web.HTTPConflict(text='ทดสอบการเชื่อมต่อใหม่')
        text=(await req.json()).get('text')
        if not isinstance(text,str) or not text.strip():raise web.HTTPBadRequest(text='Empty prompt')
        return web.json_response({'answer':await chat(page,box,text)})
async def socket(req):
    global ticket,active
    if req.headers.get('Origin')!='https://'+req.host or not ticket or active is not None:
        raise web.HTTPForbidden()
    ws=web.WebSocketResponse(protocols=('binary',),max_msg_size=1048576)
    await ws.prepare(req)
    writer=None
    try:
        msg=await ws.receive(timeout=6)
        if msg.type!=WSMsgType.TEXT or not ticket or ticket[1]<time.monotonic() or not secrets.compare_digest(msg.data.encode(),ticket[0].encode()):return ws
        ticket=None
        active=ws
        reader,writer=await asyncio.open_connection('127.0.0.1',5900)
        async def up():
            async for m in ws:
                if m.type==WSMsgType.BINARY:
                    writer.write(m.data)
                    await writer.drain()
        async def down():
            while data:=await reader.read(65536):await ws.send_bytes(data)
        jobs=[asyncio.create_task(fn()) for fn in (up,down)]
        try:await asyncio.wait(jobs,timeout=600,return_when=asyncio.FIRST_COMPLETED)
        finally:
            for job in jobs:job.cancel()
            await asyncio.gather(*jobs,return_exceptions=True)
    finally:
        if writer:writer.close()
        if active is ws:active=None
        await ws.close()
    return ws
@web.middleware
async def protect(request,handler):
    try:r=await handler(request)
    except web.HTTPException as e:
        if request.path.startswith('/control/'):return web.json_response({'error':e.text},status=e.status)
        raise
    except Exception:
        return web.json_response({'error':'Cloud Browser ไม่พร้อม ตรวจหน่วยความจำและหน้าล็อกอิน'},status=502)
    if not r.prepared:
        r.headers.update({'Cache-Control':'no-store','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'})
    return r
async def lifecycle(app):
    global pw
    async with async_playwright() as pw:
        yield
        await close_manual()
        if browser:await browser.close()
async def health(req):return web.json_response({'ok':True,'version':'2.1'})
async def view(req):return web.FileResponse('view.html')
app=web.Application(middlewares=[protect])
app.cleanup_ctx.append(lifecycle)
app.router.add_get('/healthz',health)
app.router.add_get('/view',view)
app.router.add_get('/socket',socket)
app.router.add_post('/control/{op}',control)
async def rfb(req):return web.FileResponse("rfb.js")
app.router.add_get("/rfb.js",rfb)
if __name__=='__main__':web.run_app(app,port=int(os.getenv('PORT','10000')),access_log=None)
