import re

import pytest

import storage
from app import parse_amount
from products import search
from storage import Storage
from test_app import USER, cart, client, login, rows  # noqa: F401
from test_checkout import form, shopper  # noqa: F401


def balance(client):  # noqa: F811
    return Storage(client.folder).get_balance("asha") / 100


def add(client, amount, **changes):  # noqa: F811
    token = re.search(r"ADD-[0-9A-F]{10}", client.get("/wallet").text)[0]
    data = {"transaction_id": token, "amount": amount, "method": "UPI",
            "result": "success", **changes}
    return client.post("/wallet", data=data), data


def test_signup_gives_2000_once(client):  # noqa: F811
    client.post("/signup", data=USER)
    client.post("/signup", data=USER)
    assert balance(client) == 2000
    login(client)
    assert "₹2,000" in client.get("/").text


def test_purchase_is_deducted_once(shopper):  # noqa: F811
    data = form(shopper)
    shopper.post("/checkout", data=data)
    shopper.post("/checkout", data=data)
    assert balance(shopper) == 336.80
    assert rows(shopper, "wallet.xlsx")[-1][3:] == ("Purchase", -1663.2, 336.8)


def test_cannot_spend_more_than_balance(shopper):  # noqa: F811
    data = form(shopper)
    shopper.post("/cart/lamp/add")  # 3747 less 18% = 3072.54
    data["amount"] = "307254"
    response = shopper.post("/checkout", data=data)
    assert response.status_code == 402 and "₹1,072.54 short" in response.text
    assert balance(shopper) == 2000 and len(cart(shopper)) == 3
    assert len(rows(shopper, "orders.xlsx")) == 1
    assert 'value="1072.54"' in shopper.get("/wallet?next=checkout").text
    assert add(shopper, "1072.54", next="checkout")[0].location == "/checkout"
    assert "/orders/" in shopper.post("/checkout", data=form(shopper)).location
    assert balance(shopper) == 0
    assert "Your wallet is empty" in shopper.get("/").text


def test_add_money_once_per_request(shopper):  # noqa: F811
    response, data = add(shopper, "1,500.50")
    assert response.location == "/wallet"
    shopper.post("/wallet", data=data)
    assert balance(shopper) == 3500.50


@pytest.mark.parametrize("changes", [
    {"amount": "0"}, {"amount": "-5"}, {"amount": "abc"}, {"method": "Gold"},
    {"result": "failure"}, {"transaction_id": "WELCOME-asha"}])
def test_bad_top_up_adds_nothing(shopper, changes):  # noqa: F811
    assert add(shopper, changes.pop("amount", "100"), **changes)[0].status_code == 400
    assert balance(shopper) == 2000


def test_locked_orders_file_returns_the_money(shopper, monkeypatch):  # noqa: F811
    data, real = form(shopper), storage.os.replace

    def locked(source, target):
        if target.name == "orders.xlsx":
            raise PermissionError
        real(source, target)
    monkeypatch.setattr("storage.os.replace", locked)
    assert shopper.post("/checkout", data=data).status_code == 503
    assert balance(shopper) == 2000 and cart(shopper) == {"mug": 1, "kettle": 1}


def test_older_accounts_get_a_wallet(shopper):  # noqa: F811
    (shopper.folder / "wallet.xlsx").unlink()
    assert balance(shopper) == 2000


@pytest.mark.parametrize("text,paise", [
    ("500", 50000), ("499.5", 49950), ("0.01", 1), ("1.234", None), ("", None), ("1e3", None)])
def test_parse_amount(text, paise):
    assert parse_amount(text) == paise


@pytest.mark.parametrize("query,found", [
    ("LAMP", ["lamp"]), ("mugs", ["mug"]), ("steel kettle", ["kettle"]),
    ("pillow", ["cushion"]), ("lamp mug", []), ("zzz", [])])
def test_search(query, found):
    assert [p["id"] for p in search(query)] == found


def test_search_page(shopper):  # noqa: F811
    page = shopper.get("/?q=lamp").text
    assert "Adjustable desk lamp" in page and "Velvet cushion" not in page
    assert "No items match" in shopper.get("/?q=<b>zzz").text
    assert "<b>zzz" not in shopper.get("/?q=<b>zzz").text
    assert shopper.post("/cart/lamp/add", data={"q": "lamp"}).location == "/?q=lamp#product-lamp"
