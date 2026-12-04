import json
from playwright.sync_api import sync_playwright
import os, sys
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:47614"
os.makedirs("capturas", exist_ok=True)
users=[("ana@despacho.mx","contador"),("carlos@despacho.mx","coordinador"),("admin@despacho.mx","admin")]
out=[]
with sync_playwright() as p:
    b=p.chromium.launch()
    for vw,label in [((1440,900),"pc"),((390,844),"cel")]:
        for email,role in users:
            ctx=b.new_context(viewport={"width":vw[0],"height":vw[1]}); pg=ctx.new_page()
            errs=[]; bad=[]
            pg.on("pageerror", lambda e: errs.append(str(e)[:120]))
            pg.on("console", lambda m: errs.append(m.text[:120]) if m.type=="error" else None)
            pg.on("response", lambda r: bad.append(f"{r.status} {r.url.split('47614')[1][:60]}") if r.status>=500 else None)
            pg.goto(BASE); pg.fill("input[type=email]",email); pg.fill("input[type=password]","NextTime123!"); pg.click("button[type=submit]")
            pg.wait_for_timeout(2500)
            if pg.query_selector(".tour-card"): pg.keyboard.press("Escape"); pg.wait_for_timeout(600)
            routes=pg.eval_on_selector_all("a.nav-link", "els=>els.map(e=>e.getAttribute('href'))")
            routes=list(dict.fromkeys(routes+["/settings"]))
            for r in routes:
                pg.goto(BASE+r); pg.wait_for_timeout(1500)
                overflow=pg.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
                empty=pg.evaluate("document.querySelector('main, .main-content, #root')?.innerText.trim().length || 0")
                name=f"{label}-{role}{r.replace('/','-') or '-inicio'}"
                pg.screenshot(path=f"capturas/{name}.png", full_page=False)
                out.append({"vista":label,"rol":role,"pantalla":r,"desborda":overflow,"texto":empty})
            print(label, role, "pantallas:", routes, "| errores:", errs[:3], "| 5xx:", bad[:3])
            ctx.close()
    b.close()
for o in out:
    if o["desborda"] or o["texto"]<40: print("REVISAR", o)
print(len(out), "pantallas revisadas")
json.dump(out, open("resultados-pantallas.json","w"), indent=1)
