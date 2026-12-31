import re

import pytest
from openpyxl import load_workbook

import notifications
from products import price_cart
from storage import Storage
from test_app import USER, cart, client, login, rows  # noqa: F401


@pytest.fixture
def shopper(client):  # noqa: F811
    client.post("/signup", data=USER)
    login(client)
    client.post("/cart/mug/add")
    client.post("/cart/kettle/add")  # 349 + 1499 = 1848, less 10% = 1663.20
    return client


def form(client, **changes):  # noqa: F811
    page = client.get("/checkout").text
    hidden = dict(re.findall(r'name="(order_id|amount)" value="([^"]+)"', page))
    return {**hidden, **changes}


def configure(client):  # noqa: F811
    path = client.folder / "settings.ini"
    text = path.read_text("utf-8")
    for name, value in (("username", "shop@gmail.com"), ("password", "ab%d efgh"),
                        ("account_sid", "AC1"), ("auth_token", "tok"),
                        ("from_number", "+15550001111")):
        text = text.replace(f"{name} =\n", f"{name} = {value}\n")
    path.write_text(text, "utf-8-sig")  # Notepad may add a BOM


@pytest.mark.parametrize("rupees,percent", [
    (999, 0), (1000, 0), (1001, 10), (3200, 10), (3201, 18)])
def test_discount_limits(monkeypatch, rupees, percent):
    monkeypatch.setitem(__import__("products").BY_ID, "x", {"price": rupees})
    bill = price_cart({"x": 1})
    assert bill["percent"] == percent
    assert bill["total"] == rupees * (100 - percent)


def test_payment_saves_order_and_empties_cart(shopper):
    data = form(shopper)
    location = shopper.post("/checkout", data=data).location
    assert location == "/orders/" + data["order_id"]
    page = shopper.get(location).text
    assert "Payment successful" in page and "₹1,663.20" in page and "set up yet" in page
    assert cart(shopper) == {}
    row = rows(shopper, "orders.xlsx")[1]
    assert row[7] == 1663.2 and "1 x Electric steel kettle: ₹1,499" in row[3]
    outbox = (shopper.folder / "outbox.txt").read_text("utf-8")
    assert "purchase of ₹1,663.20 is successful" in outbox
    assert "payment of Rs 1,663.20 successful" in outbox and "1 x Elephant ceramic mug" in outbox


def test_same_order_is_never_paid_twice(shopper):
    data = form(shopper)
    first = shopper.post("/checkout", data=data).location
    shopper.post("/cart/mug/add")
    assert shopper.post("/checkout", data=data).location == first
    assert len(rows(shopper, "orders.xlsx")) == 2 and cart(shopper) == {"mug": 1}


def test_changed_cart_stops_payment(shopper):
    data = form(shopper)
    shopper.post("/cart/lamp/add")
    assert shopper.post("/checkout", data=data).location == "/cart"
    assert len(rows(shopper, "orders.xlsx")) == 1


def test_checkout_needs_login_and_items(client):  # noqa: F811
    assert client.get("/checkout").location == "/login"
    client.post("/signup", data=USER)
    login(client)
    assert client.get("/checkout").location == "/cart"


def test_orders_are_private(shopper):
    location = shopper.post("/checkout", data=form(shopper)).location
    shopper.post("/logout")
    shopper.post("/signup", data={**USER, "username": "other"})
    login(shopper, username="other")
    assert shopper.get(location).status_code == 404


def test_messages_are_sent_when_set_up(shopper, monkeypatch):
    configure(shopper)
    calls = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout): calls["host"] = (host, port)
        def __enter__(self): return self
        def __exit__(self, *_): pass
        def starttls(self, context): calls["tls"] = True
        def login(self, user, password): calls["login"] = (user, password, calls["tls"])
        def send_message(self, message): calls["mail"] = message

    class Reply:
        def close(self): pass

    def urlopen(request, timeout):
        calls["sms"] = notifications.urllib.parse.parse_qs(request.data.decode())
        return Reply()

    monkeypatch.setattr(notifications.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(notifications.urllib.request, "urlopen", urlopen)
    page = shopper.get(shopper.post("/checkout", data=form(shopper)).location).text
    assert calls["host"] == ("smtp.gmail.com", 587)
    assert calls["login"] == ("shop@gmail.com", "ab%defgh", True)
    assert calls["mail"]["To"] == "asha@example.com"
    assert "₹1,663.20 is successful" in calls["mail"].get_content()
    assert calls["sms"]["To"] == ["+919876543210"]
    assert "1 x Electric steel kettle: Rs 1,499" in calls["sms"]["Body"][0]
    assert "Email sent to asha@example.com" in page


def test_message_failure_does_not_lose_the_order(shopper, monkeypatch):
    configure(shopper)

    def offline(*_, **__):
        raise OSError("offline")
    monkeypatch.setattr(notifications.smtplib, "SMTP", offline)
    monkeypatch.setattr(notifications.urllib.request, "urlopen", offline)
    page = shopper.get(shopper.post("/checkout", data=form(shopper)).location).text
    assert "Payment successful" in page and page.count("couldn&#39;t") + page.count("couldn't") == 2


@pytest.mark.parametrize("phone,expected", [
    ("9876543210", "+919876543210"), ("09876543210", "+919876543210"),
    ("919876543210", "+919876543210"), ("+14155550100", "+14155550100")])
def test_full_number(phone, expected):
    assert notifications.full_number(phone, "+91") == expected


def test_old_accounts_are_kept_and_asked_for_email(shopper):
    path = shopper.folder / "user data.xlsx"
    book = load_workbook(path)
    book.active.delete_cols(6)
    book.save(path)
    Storage(shopper.folder)  # what starting the new version does
    assert rows(shopper, "user data.xlsx")[0][5] == "Email"
    assert 'name="email"' in shopper.get("/checkout").text
    assert shopper.post("/checkout", data=form(shopper, email="bad")).status_code == 400
    assert "/orders/" in shopper.post("/checkout", data=form(shopper, email="new@example.com")).location
    assert rows(shopper, "user data.xlsx")[1] == (
        "asha", "Asha Rao", 29, "Chennai", "+919876543210", "new@example.com")
