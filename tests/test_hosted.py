from fastapi.testclient import TestClient

import os
import subprocess
import sys


def test_hosted_password_gate():
    # The host and password are production startup settings.
    env = dict(os.environ, REXS_HOST="rexs.example", REXS_PASSWORD="test-only-16-chars")
    subprocess.run([sys.executable, "-m", "tests.test_hosted"], env=env, check=True)


def check_hosted_app():
    from rexs.app import app
    host = os.environ["REXS_HOST"]
    password = os.environ["REXS_PASSWORD"]
    client = TestClient(app, base_url="https://" + host)
    assert 'type="password"' in client.get("/").text
    for path in ("/api/health", "/api/parking/address", "/static/app.js", "/static/index.html"):
        assert client.get(path).status_code == 401
    assert client.post("/login", data={"password": password}).status_code == 403
    headers = {"Origin": "https://" + host}
    assert client.post("/login", data={"password": "wrong"}, headers=headers).status_code == 401
    login = client.post("/login", data={"password": password}, headers=headers, follow_redirects=False)
    assert login.status_code == 303
    assert "HttpOnly" in login.headers["set-cookie"] and "Secure" in login.headers["set-cookie"]
    assert 'id="brief-form"' in client.get("/").text
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/parking.html").status_code == 200



if __name__ == "__main__":
    check_hosted_app()
