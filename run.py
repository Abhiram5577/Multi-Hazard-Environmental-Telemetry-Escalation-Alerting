from backend.app import app
from backend.services.health import monitor

if __name__ == '__main__':
    monitor.start()
    try:
        app.run(host='127.0.0.1', port=5000, debug=False,use_reloader=False)
    finally:
        monitor.stop()
