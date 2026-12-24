"""Optional browser regression; install Playwright and Microsoft Edge first."""
import os,sys,tempfile,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

def main():
    with tempfile.TemporaryDirectory() as folder:
        os.environ['APP_DB_PATH']=str(Path(folder)/'browser.db')
        os.environ['APP_REPORT_DIR'] = folder
        os.environ['APP_UPLOAD_DIR'] = folder
        from backend.app import app
        from backend.auth import create_user
        from secrets import token_urlsafe
        password=token_urlsafe(24)
        create_user("browser-qa", password)
        server=make_server('127.0.0.1',0,app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel='msedge',headless=True)
                page=browser.new_page(accept_downloads=True)
                errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(f'http://127.0.0.1:{server.server_port}',wait_until='domcontentloaded')
                base=f'http://127.0.0.1:{server.server_port}'
                assert page.url.endswith('/login')
                assert page.request.get(base+'/api/dashboard').status==401
                assert page.request.post(base+'/api/simulator/cycle',data={}).status==401
                page.goto(base+'/index.html')
                assert page.url.endswith('/login')
                # Existing users must not block creation of another account from sign-in.
                page.get_by_role('link',name='Create an account').click()
                page.get_by_label('Username').fill('browser-qa')
                page.get_by_label('Password',exact=True).fill(password)
                page.get_by_label('Confirm password').fill(password)
                page.get_by_role('button',name='Create account').click()
                assert 'already in use' in page.get_by_role('alert').inner_text()
                page.get_by_label('Username').fill('browser-second')
                page.get_by_label('Password',exact=True).fill(password)
                page.get_by_label('Confirm password').fill(password)
                page.get_by_role('button',name='Create account').click()
                page.get_by_role('status').wait_for()
                page.get_by_label('Username').fill('browser-second')
                page.get_by_label('Password',exact=True).fill(password)
                page.get_by_role('button',name='Sign in').click()
                page.get_by_role('heading',name='Environmental overview').wait_for()
                page.get_by_role('button',name='Log out').click()
                print('REGISTRATION second account, duplicate prevention and login verified')
                page.get_by_label('Username').fill('browser-qa')
                page.get_by_label('Password',exact=True).fill(password+'x')
                page.get_by_role('button',name='Show').click()
                assert page.locator('#password').get_attribute('type')=='text'
                page.get_by_role('button',name='Hide').click()
                page.get_by_role('button',name='Sign in').click()
                page.get_by_role('alert').wait_for()
                page.get_by_label('Username').fill('browser-qa')
                page.get_by_label('Password',exact=True).fill(password)
                page.get_by_role('button',name='Sign in').click()
                page.locator('#content .card').first.wait_for()
                fresh=page.request.get(base+'/api/dashboard').json()
                assert fresh['risk_distribution']=={'Unavailable':6} and fresh['readings']==fresh['incidents']==fresh['alerts']==[]
                assert fresh['metrics']['rainfall_mm'] is None and fresh['last_update'] is None
                page.get_by_text('No readings',exact=True).first.wait_for()
                page.get_by_text('No readings yet',exact=True).wait_for()
                assert page.locator('.network-summary').is_visible()
                for width,height in [(1440,900),(390,844),(768,1024)]:
                    page.set_viewport_size({'width':width,'height':height})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
                page.set_viewport_size({'width':1440,'height':900})
                print('RESPONSIVE overview desktop, phone and tablet verified')
                print('LOGIN invalid/valid, protected routes, visibility and clean dashboard verified')
                for view in ['overview','live','historical','sensors','incidents','simulator','settings','reports']:
                    page.locator(f'nav a[data-page="{view}"]').click()
                    page.locator('#content .card').first.wait_for()
                    print('VIEW',view,flush=True)
                    if view=='overview':print('LIBRARIES',page.evaluate('() => [typeof Chart,typeof L]'))
                    if view=='historical':
                        for _ in range(2):page.get_by_text('Apply filters',exact=True).click()
                    if view=='live':
                        import sqlite3
                        from backend.database import DB_PATH
                        def count():
                            from contextlib import closing
                            with closing(sqlite3.connect(DB_PATH)) as db:
                                return db.execute('SELECT count(*) FROM environmental_readings').fetchone()[0]
                        page.request.post(f'http://127.0.0.1:{server.server_port}/api/settings',data={'refresh_seconds':1})
                        page.reload(wait_until='domcontentloaded')
                        page.get_by_text('Start simulation',exact=True).wait_for()
                        before=count()
                        page.get_by_text('Start simulation',exact=True).click()
                        page.wait_for_function("() => document.querySelector('#content').innerText.includes('SIMULATED') && document.querySelector('#content').innerText.includes('Running')")
                        # Cloud or threaded storage can take longer than one nominal
                        # interval. Wait for actual committed readings and the final
                        # in-flight cycle to finish before asserting the stop state.
                        import time
                        deadline=time.monotonic()+15
                        while count()<before+12 and time.monotonic()<deadline:
                            page.wait_for_timeout(100)
                        assert count()>=before+12
                        page.get_by_text('Stop simulation',exact=True).click()
                        page.wait_for_function("() => document.querySelector('#content').innerText.includes('Stopped.') && !document.querySelector('#content').innerText.includes('Saving readings...')")
                        stopped=count()
                        page.wait_for_timeout(1600)
                        assert count()==stopped
                        print('SIMULATION timed start/stop',before,stopped,flush=True)
                    if view=='sensors':
                        page.get_by_text('LAST HEARTBEAT',exact=True).wait_for()
                        page.get_by_text('LAST OBSERVATION',exact=True).wait_for()
                        row=page.locator('tr').filter(has=page.get_by_text('IN-GUW-01',exact=True))
                        row.get_by_role('button',name='Disable').click()
                        row.get_by_text('Inactive',exact=True).wait_for()
                        row.get_by_role('button',name='Enable').click()
                        row.get_by_text('Active',exact=True).wait_for()
                        print('SENSOR timestamps and disable/enable verified',flush=True)
                    if view=='simulator':
                        page.locator('#simstation').select_option('IN-GUW-01')
                        for label,state in [('Missing sensor heartbeat','Missing'),('Stale sensor data','Stale'),('Invalid sensor reading','Invalid'),('Normal environmental conditions','Active')]:
                            page.get_by_text(label,exact=True).click()
                            page.locator('#simresult').get_by_text(state,exact=True).first.wait_for()
                            if state!='Active':
                                page.locator('#simresult').get_by_text('Unavailable',exact=True).first.wait_for()
                            page.locator('nav a[data-page="sensors"]').click()
                            row=page.locator('tr').filter(has=page.get_by_text('IN-GUW-01',exact=True))
                            row.get_by_text(state,exact=True).wait_for()
                            page.locator('nav a[data-page="simulator"]').click()
                            page.locator('#simstation').select_option('IN-GUW-01')
                            print('SENSOR scenario',state,flush=True)
                        page.get_by_text('Environmental recovery',exact=True).click()
                        page.locator('#simresult').get_by_text('Normal',exact=True).first.wait_for()
                        page.get_by_text('Multiple simultaneous hazards',exact=True).click()
                        page.locator('#simresult').get_by_text('Pending 1/2',exact=True).wait_for()
                        page.locator('#simresult').get_by_text('Reading: Critical | Score: 7/7',exact=True).wait_for()
                        page.locator('nav a[data-page="overview"]').click()
                        row=page.locator('tr').filter(has=page.get_by_text('Guwahati Riverfront',exact=False)).filter(has_text='Pending 1/2')
                        row.first.wait_for()
                        page.locator('nav a[data-page="simulator"]').click()
                        page.locator('#simstation').select_option('IN-GUW-01')
                        page.get_by_text('Sustained hazard',exact=True).click()
                        page.locator('#simresult').get_by_text('Critical',exact=True).first.wait_for()
                        page.locator('nav a[data-page="incidents"]').click()
                        row=page.locator('.incident-row').first
                        row.get_by_text('Ongoing',exact=True).wait_for()
                        previous_id=row.get_attribute('data-id')
                        row.get_by_role('button',name='View history').click()
                        page.locator('#incident-detail').get_by_text('Alert logged',exact=True).wait_for()
                        page.locator('#incident-detail').get_by_text('Confirmed',exact=True).wait_for()
                        assert 'rainfall mm' in page.locator('#incident-detail').inner_text()
                        row.get_by_label('Manual incident status').select_option('Resolved')
                        page.locator('#incident-detail').get_by_text('Manual Resolved',exact=True).wait_for()
                        page.locator('.incident-row').first.get_by_text('Ongoing',exact=True).wait_for()
                        page.locator('nav a[data-page="simulator"]').click()
                        page.locator('#simstation').select_option('IN-GUW-01')
                        page.get_by_text('Environmental recovery',exact=True).click()
                        page.locator('#simresult').get_by_text('Normal',exact=True).first.wait_for()
                        page.locator('nav a[data-page="incidents"]').click()
                        row=page.locator(f'.incident-row[data-id="{previous_id}"]')
                        row.get_by_text('Recovered',exact=True).wait_for()
                        assert row.get_by_label('Manual incident status').input_value()=='Resolved'
                        row.get_by_role('button',name='View history').click()
                        page.locator('#incident-detail').get_by_text('Recovered',exact=True).last.wait_for()
                        page.locator('nav a[data-page="simulator"]').click()
                        page.locator('#simstation').select_option('IN-GUW-01')
                        page.get_by_text('Sustained hazard',exact=True).click()
                        page.locator('#simresult').get_by_text('Critical',exact=True).first.wait_for()
                        page.locator('nav a[data-page="incidents"]').click()
                        first=page.locator('.incident-row').first
                        first.get_by_text('Ongoing',exact=True).wait_for()
                        assert first.get_attribute('data-id')!=previous_id
                        assert page.locator('.incident-row').count()==2
                        print('INCIDENT timeline, manual resolution, recovery and new episode verified',flush=True)
                        page.locator('nav a[data-page="simulator"]').click()
                        page.locator('#simstation').select_option('IN-GUW-01')
                        page.get_by_text('Gradual escalation',exact=True).click()
                        panel=page.locator('#simresult')
                        panel.get_by_text('Alerts logged: 2',exact=True).wait_for()
                        assert panel.locator('tbody tr').count()==10
                        assert 'High stage' in panel.inner_text() and 'Critical stage' in panel.inner_text()
                        page.get_by_text('False-alarm testing',exact=True).click()
                        panel.get_by_text('Alerts logged: 0',exact=True).wait_for()
                        spike=panel.locator('tbody tr').filter(has_text='Temporary spike')
                        assert 'Pending (1/2)' in spike.inner_text()
                        assert 'Not triggered' in spike.inner_text()
                        page.get_by_text('Invalid sensor reading',exact=True).click()
                        panel.get_by_text('Alerts logged: 0',exact=True).wait_for()
                        assert 'Rejected packet' in panel.inner_text()
                        page.get_by_text('Sensor recovery',exact=True).click()
                        panel.get_by_text('Active',exact=True).first.wait_for()
                        print('SCENARIOS gradual escalation, suppressed spike, rejection and recovery verified',flush=True)


                    if view=='settings':
                        page.locator('#cfg-alert_minimum_tier').select_option('Critical')
                        with page.expect_response(lambda response: response.url.endswith('/api/settings') and response.request.method=='POST') as saved:
                            page.get_by_text('Save settings',exact=True).click()
                        assert saved.value.json()['alert_minimum_tier']=='Critical'
                    if view=='reports':
                        with page.expect_download() as download:page.get_by_text('Download CSV',exact=True).first.click()
                        print('DOWNLOAD',download.value.suggested_filename)
                page.get_by_role('button',name='Log out').click()
                assert page.url.endswith('/login') and page.request.get(base+'/api/dashboard').status==401
                page.goto(base+'/?page=reports')
                assert page.url.endswith('/login')
                print('LOGOUT protected page and API verified')
                browser.close()
                assert not errors,errors
        finally:server.shutdown()
if __name__=='__main__':main()
