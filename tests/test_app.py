import sys
from pathlib import Path

import pytest
from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).parent.parent))
from app import create_app  # noqa: E402
from storage import Storage  # noqa: E402

USER = dict(name="Asha Rao", age="29", city="Chennai", phone="+91 98765 43210", email="asha@example.com",
            username="asha", password="correct-horse", confirm="correct-horse")


@pytest.fixture
def client(tmp_path):
    client = create_app(tmp_path).test_client()
    client.folder = tmp_path
    return client


def rows(client, name):
    return list(load_workbook(client.folder / name).active.values)


def login(client, username="asha", password="correct-horse"):
    return client.post("/login", data=dict(username=username, password=password))


def cart(client):
    return Storage(client.folder).get_cart("asha")


def test_signup_saves_both_files(client):
    assert client.post("/signup", data=USER).location == "/login?username=asha"
    assert rows(client, "user data.xlsx")[1] == ("asha", "Asha Rao", 29, "Chennai", "+919876543210", "asha@example.com")
    username, stored = rows(client, "user credentials.xlsx")[1]
    assert username == "asha" and "correct-horse" not in stored


@pytest.mark.parametrize("field,value", [
    ("name", " "), ("name", "a\x07b"), ("age", "abc"), ("age", "0"), ("age", "²"),
    ("city", ""), ("phone", "12"), ("email", "asha@"), ("email", "a@b.com,c@d.com"), ("username", "=1+1"), ("password", "short"),
    ("confirm", "different"),
])
def test_bad_signup_is_rejected(client, field, value):
    assert client.post("/signup", data={**USER, field: value}).status_code == 400
    assert len(rows(client, "user credentials.xlsx")) == 1


def test_duplicate_username_ignores_case(client):
    client.post("/signup", data=USER)
    assert client.post("/signup", data={**USER, "username": "ASHA"}).status_code == 400
    assert len(rows(client, "user data.xlsx")) == 2


def test_formula_text_stays_text(client):
    client.post("/signup", data={**USER, "city": "=1+1"})
    cell = load_workbook(client.folder / "user data.xlsx").active["D2"]
    assert cell.value == "=1+1"
    login(client)
    assert client.get("/").status_code == 200


def test_login(client):
    client.post("/signup", data=USER)
    assert client.get("/").location == "/login"
    assert login(client, password="wrong-password").status_code == 401
    assert login(client, username="nobody").status_code == 401
    assert login(client).location == "/"
    assert "Welcome, Asha Rao" in client.get("/").text
    client.post("/logout")
    assert client.get("/").location == "/login"


def test_cart(client):
    client.post("/signup", data=USER)
    assert client.post("/cart/mug/add").location == "/login"
    login(client)
    client.post("/cart/mug/add")
    client.post("/cart/mug/add")
    client.post("/cart/kettle/add")
    assert cart(client) == {"mug": 2, "kettle": 1}
    assert "₹2,197" in client.get("/cart").text
    assert "₹1,977.30" in client.get("/cart").text
    client.post("/cart/mug/decrease")
    assert cart(client) == {"mug": 1, "kettle": 1}
    client.post("/cart/mug/decrease")
    client.post("/cart/kettle/remove")
    assert cart(client) == {}
    assert client.post("/cart/nothing/add").status_code == 404


def test_cart_survives_logout(client):
    client.post("/signup", data=USER)
    login(client)
    client.post("/cart/mug/add")
    client.post("/logout")
    login(client, username="Asha")
    assert "Elephant ceramic mug" in client.get("/cart").text


def test_locked_excel_file_gives_clear_message(client, monkeypatch):
    def locked(*_):
        raise PermissionError
    monkeypatch.setattr("storage.os.replace", locked)
    response = client.post("/signup", data=USER)
    assert response.status_code == 503 and "close it" in response.text
