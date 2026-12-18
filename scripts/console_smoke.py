"""Optional browser smoke test against ephemeral local data (requires Playwright and Chromium)."""
import argparse
import hashlib
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
from threading import Thread
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from file_system import Kernel,Principal
from file_system.identity import TokenDirectory
from file_system.http_api import application

def main():
    from playwright.sync_api import sync_playwright
    parser=argparse.ArgumentParser()
    parser.add_argument("--chromium",default=None)
    parser.add_argument("--screenshots",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        kernel=Kernel(Path(folder)/"smoke.db")
        admin=Principal("example","admin","admin")
        review=Principal("example","review","reviewer")
        agent=Principal("example","agent","agent","analyze")
        manager=Principal("example","manager","orchestrator","coordinate")
        kernel.put(agent,"/company/analyze/report","Synthetic sample",source="test",expected_version=0)
        kernel.promote(review,"/company/analyze/report",expected_version=1,reason="test")
        kernel.set_budget(admin,"agent",50)
        kernel.submit(manager,"task","analyze",{})
        from file_system.forecast import Forecast
        kernel.claim(agent,lease_seconds=600)
        Forecast(kernel).capture(manager,"smoke-cohort","analyze")
        from file_system.shadow_study import ShadowStudy
        ShadowStudy(kernel).register(manager,"smoke-study","analyze")
        token="synthetic-example-token-no-production-access-123456"
        identities=TokenDirectory({hashlib.sha256(token.encode()).hexdigest():
                                   {"tenant":"example","subject":"admin","role":"admin","crew":"operate"}})
        server=ThreadingHTTPServer(("127.0.0.1",0),application(kernel,identities))
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch(executable_path=args.chromium,headless=True,args=["--no-sandbox"])
                for width,height in ((1440,1000),(390,844)):
                    page=browser.new_page(viewport={"width":width,"height":height})
                    failures=[]
                    page.on("pageerror",lambda e:failures.append(str(e)))
                    page.goto(f"http://127.0.0.1:{server.server_port}/console")
                    page.locator("#token").fill(token)
                    page.get_by_role("button",name="Connect",exact=True).click()
                    page.locator("#dashboard").wait_for(state="visible")
                    assert page.locator("#tenant").inner_text()=="example"
                    assert page.locator("#budget").inner_text()=="50"
                    assert "Pending" in page.locator("#forecasts").inner_text()
                    assert "No records" in page.locator("#effects").inner_text()
                    assert "Registered" in page.locator("#shadowStudies").inner_text()
                    assert "No records" in page.locator("#recoveryDrills").inner_text()
                    page.get_by_role("button",name="Verify snapshot").click()
                    page.locator("#snapshotNote").wait_for()
                    assert "verified" in page.locator("#snapshotNote").inner_text()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),"horizontal overflow"
                    if args.screenshots:
                        args.screenshots.mkdir(parents=True,exist_ok=True)
                        page.screenshot(path=str(args.screenshots/f"console-{width}.png"),full_page=True)
                    page.get_by_role("button",name="Disconnect",exact=True).click()
                    page.locator("#auth").wait_for(state="visible")
                    assert page.locator("#token").input_value()==""
                    assert page.locator("#forecasts").inner_text()==""
                    assert page.locator("#shadowStudies").inner_text()==""
                    assert not failures,failures
                    page.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
    print("Console browser smoke passed: login, dashboard, snapshot, disconnect, desktop/mobile overflow.")

if __name__=="__main__":
    main()
