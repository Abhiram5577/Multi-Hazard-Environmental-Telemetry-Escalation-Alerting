import os
from backend.app import app
from backend.services.health import monitor

if __name__ == '__main__':
    import argparse
    from getpass import getpass
    from backend.auth import create_user
    parser = argparse.ArgumentParser()
    parser.add_argument("--create-user", action="store_true", help="Set up the single local login")
    if parser.parse_args().create_user:
        username = input("Username: ")
        password = getpass("Password (at least 12 characters): ")
        if password != getpass("Confirm password: "):
            parser.exit(1,"Passwords did not match.\n")
        try:
            create_user(username,password)
        except ValueError as exc:
            parser.exit(1,str(exc)+"\n")
        print("Account created. Sign in to EnviroWatch.")
        raise SystemExit(0)
    monitor.start()
    try:
        host = os.getenv("APP_HOST", "127.0.0.1")
        port = int(os.getenv("APP_PORT", "5000"))
        app.run(host=host, port=port, debug=False, use_reloader=False)
    finally:
        monitor.stop()
