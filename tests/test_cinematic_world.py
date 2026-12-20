from fastapi.testclient import TestClient

from app.main import app


def test_cinematic_world_requires_studio_auth(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "world-test-password")
    client = TestClient(app)
    assert client.get("/cinematic-world").status_code == 401
    response = client.get("/cinematic-world", auth=("admin", "world-test-password"))
    assert response.status_code == 200
    assert response.headers['x-frame-options'] == 'SAMEORIGIN'
    assert "webgl2" in response.text
    assert "window.renderWorld" in response.text


def test_cinematic_transition_assets_are_protected(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCESS_PASSWORD", "world-test-password")
    client = TestClient(app)
    assert client.get("/cinematic-transitions").status_code == 401
    assert client.get("/cinematic-media/laptop").status_code == 401
    auth = ("admin", "world-test-password")
    assert client.get("/cinematic-transitions", auth=auth).status_code == 200
    assert client.get("/cinematic-media/laptop", auth=auth).headers["content-type"] == "image/jpeg"
    assert client.get("/cinematic-media/unknown", auth=auth).status_code == 404
    assert client.get("/cinematic-story").status_code == 401
    story = client.get("/cinematic-story", auth=auth)
    assert story.status_code == 200
    assert 'data-time="45"' in story.text
    assert client.get('/cinematic-score').status_code == 401
    score = client.get('/cinematic-score', auth=auth)
    assert score.status_code == 200
    assert score.headers['content-type'] == 'audio/mpeg'
