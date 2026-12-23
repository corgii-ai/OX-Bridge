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
        if browser:await browser.close()
async def health(req):return web.json_response({'ok':True})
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
