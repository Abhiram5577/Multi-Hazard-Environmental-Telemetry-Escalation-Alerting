"""Optional browser regression; install Playwright and Microsoft Edge first."""
import os,sys,tempfile,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

def main():
    with tempfile.TemporaryDirectory() as folder:
        os.environ['APP_DB_PATH']=str(Path(folder)/'browser.db')
        from backend.app import app
        server=make_server('127.0.0.1',0,app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(accept_downloads=True)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(f'http://127.0.0.1:{server.server_port}',wait_until='domcontentloaded')
                for view in ['overview','live','historical','sensors','incidents','simulator','settings','reports']:
                    page.locator(f'nav a[data-page="{view}"]').click()
                    page.locator('#content .card').first.wait_for()
                    print('VIEW',view,flush=True)
                    if view=='overview':print('LIBRARIES',page.evaluate('() => [typeof Chart,typeof L]'))
                    if view=='historical':
                        for _ in range(2):page.get_by_text('Apply filters',exact=True).click()
                    if view=='live':
                        for action in ['Start simulation','Stop simulation']:page.get_by_text(action,exact=True).click()
                    if view=='simulator':
                        page.get_by_text('Sustained hazard',exact=True).click()
                        page.locator('#simresult').get_by_text('Critical',exact=True).wait_for()
                    if view=='settings':page.get_by_text('Save settings',exact=True).click()
                    if view=='reports':
                        with page.expect_download() as download:page.get_by_text('Download CSV',exact=True).first.click()
                        print('DOWNLOAD',download.value.suggested_filename)
                browser.close()
                assert not errors,errors
        finally:server.shutdown()
if __name__=='__main__':main()
