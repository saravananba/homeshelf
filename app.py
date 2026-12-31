import os
import re
import secrets
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import (
    Flask, abort, flash, g, redirect, render_template, request, session, url_for,
)

from notifications import Notifier
from products import BY_ID, DISCOUNTS, format_money, price_cart, search
from storage import NotEnoughMoney, Storage, StorageBusy

MAX_QUANTITY = 99
PAYMENT_METHODS = ["UPI", "Card", "Net banking"]


def create_app(data_folder=None):
    app = Flask(__name__)
    folder = Path(data_folder or Path(__file__).parent / "data")
    store = Storage(folder)
    notifier = Notifier(folder, app.logger)
    app.config.update(
        SECRET_KEY=load_secret_key(folder),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",  # other sites can't submit our forms
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    app.jinja_env.filters["money"] = lambda rupees: format_money(round(rupees * 100))
    app.jinja_env.filters["paise"] = format_money

    @app.before_request
    def load_user():
        username = session.get("username")
        g.user = None
        if username and request.endpoint != "static":
            g.user = store.get_user(username)
            if g.user is None:  # the row was deleted from the Excel file
                session.clear()

    @app.context_processor
    def shared():
        cart = store.get_cart(g.user["Username"]) if g.get("user") else {}
        return {
            "user": g.get("user"),
            "cart_count": sum(n for pid, n in cart.items() if pid in BY_ID),
            "balance": store.get_balance(g.user["Username"]) if g.get("user") else 0,
        }

    @app.errorhandler(StorageBusy)
    def storage_busy(error):
        return render_template("busy.html", filename=str(error)), 503

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("login"))
            return view(*args, **kwargs)
        return wrapped

    # --- accounts --------------------------------------------------------

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if g.user:
            return redirect(url_for("home"))
        form, errors = {}, {}
        if request.method == "POST":
            form = {k: " ".join(request.form.get(k, "").split())
                    for k in ("name", "age", "city", "phone", "email", "username")}
            password = request.form.get("password", "")
            errors = validate_signup(form, password, request.form.get("confirm", ""))
            if not errors:
                created = store.create_user(
                    form["username"], password, form["name"], int(form["age"]),
                    form["city"], re.sub(r"[ -]", "", form["phone"]),
                    form["email"],
                )
                if created:
                    flash("Account created. Log in to start shopping.")
                    return redirect(url_for("login", username=form["username"]))
                errors["username"] = "That username is taken. Try another one."
        return render_template("signup.html", form=form, errors=errors), (
            400 if errors else 200)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("home"))
        username, error = request.args.get("username", ""), None
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            if store.check_login(username, request.form.get("password", "")):
                session.clear()
                session["username"] = username
                return redirect(url_for("home"))
            error = "Username or password is incorrect."
        return render_template("login.html", username=username, error=error), (
            401 if error else 200)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # --- shop ------------------------------------------------------------

    @app.get("/")
    @login_required
    def home():
        query = " ".join(request.args.get("q", "")[:100].split())
        return render_template(
            "home.html", products=search(query), query=query, cart=store.get_cart(g.user["Username"]))

    @app.get("/cart")
    @login_required
    def cart():
        return render_template(
            "cart.html", bill=price_cart(store.get_cart(g.user["Username"])),
            offers=DISCOUNTS)

    @app.post("/cart/<product_id>/<action>")
    @login_required
    def change_cart(product_id, action):
        if product_id not in BY_ID or action not in ("add", "decrease", "remove"):
            abort(404)

        def change(items):
            quantity = items.get(product_id, 0)
            if action == "add":
                quantity = min(quantity + 1, MAX_QUANTITY)
            elif action == "decrease":
                quantity -= 1
            else:
                quantity = 0
            if quantity > 0:
                items[product_id] = quantity
            else:
                items.pop(product_id, None)

        store.change_cart(g.user["Username"], change)
        if request.form.get("back") == "cart":
            return redirect(url_for("cart"))
        return redirect(url_for(
            "home", q=request.form.get("q") or None, _anchor=f"product-{product_id}"))

    # --- checkout --------------------------------------------------------

    @app.route("/checkout", methods=["GET", "POST"])
    @login_required
    def checkout():
        username = g.user["Username"]
        if request.method == "GET":
            return show_checkout()

        # A double click or refresh sends the same order ID: don't pay twice.
        order_id = request.form.get("order_id", "")
        if not re.fullmatch(r"HS-[0-9A-F]{10}", order_id):
            abort(400)
        if store.get_order(username, order_id):
            return redirect(url_for("order", order_id=order_id))

        if not g.user.get("Email"):
            email = request.form.get("email", "").strip()
            if not valid_email(email):
                return show_checkout("Enter a valid email address."), 400
            store.set_email(username, email)
            g.user["Email"] = email

        def make_order(quantities):
            bill = price_cart(quantities)
            # The cart may have changed in another tab since the page was shown.
            if not bill["lines"] or str(bill["total"]) != request.form.get("amount"):
                return None
            return {
                "Order ID": order_id, "Username": username,
                "Date": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "Items": "\n".join(
                    f"{line['quantity']} x {line['product']['name']}: "
                    f"{format_money(line['total'])}" for line in bill["lines"]),
                "Subtotal": bill["subtotal"] / 100, "Discount %": bill["percent"],
                "Discount": bill["discount"] / 100, "Amount Paid": bill["total"] / 100,
                "Payment Method": "Homeshelf wallet",
                "Email Status": "pending", "SMS Status": "pending",
            }

        try:
            placed = store.place_order(username, make_order)
        except NotEnoughMoney:
            return show_checkout(), 402
        if placed is None:
            flash("Your cart changed, so the payment was stopped. Check it and try again.")
            return redirect(url_for("cart"))

        # The order is safe from here on: a failed message must not undo it.
        placed["Email Status"], placed["SMS Status"] = notifier.order_paid(g.user, placed)
        try:
            store.save_order(placed)
        except StorageBusy:
            app.logger.warning("orders.xlsx is open; message status not saved")
        return redirect(url_for("order", order_id=order_id))

    def show_checkout(error=None):
        bill = price_cart(store.get_cart(g.user["Username"]))
        if not bill["lines"]:
            return redirect(url_for("cart"))
        return render_template(
            "checkout.html", bill=bill, error=error,
            order_id="HS-" + secrets.token_hex(5).upper())

    # --- wallet ----------------------------------------------------------

    @app.route("/wallet", methods=["GET", "POST"])
    @login_required
    def wallet():
        username = g.user["Username"]
        # Set when the user came from a payment they couldn't afford.
        paying = request.values.get("next") == "checkout"
        error, amount = None, ""
        if request.method == "POST":
            transaction_id = request.form.get("transaction_id", "")
            if not re.fullmatch(r"ADD-[0-9A-F]{10}", transaction_id):
                abort(400)
            amount = request.form.get("amount", "").strip()
            paise = parse_amount(amount)
            method = request.form.get("method")
            if paise is None:
                error = "Enter an amount from 0.01 to 99,99,999, like 500 or 499.50."
            elif method not in PAYMENT_METHODS:
                error = "Choose a payment method."
            elif not take_payment(request.form.get("result")):
                error = "Payment failed. No money was added."
            else:
                store.add_money(username, transaction_id, paise, f"Added by {method}")
                flash(f"{format_money(paise)} added to your wallet.")
                return redirect(url_for("checkout" if paying else "wallet"))
        elif paying:
            short = (price_cart(store.get_cart(username))["total"]
                     - store.get_balance(username))
            amount = f"{short / 100:.2f}".removesuffix(".00") if short > 0 else ""
        return render_template(
            "wallet.html", error=error, amount=amount, paying=paying,
            methods=PAYMENT_METHODS, history=store.get_transactions(username)[::-1],
            transaction_id="ADD-" + secrets.token_hex(5).upper()), 400 if error else 200

    @app.get("/orders/<order_id>")
    @login_required
    def order(order_id):
        found = store.get_order(g.user["Username"], order_id)
        if found is None:
            abort(404)
        return render_template("order.html", order=found)

    return app


def take_payment(result):
    """TEST MODE: no money moves. The button pressed decides the outcome.

    To take real payments, replace this with a payment gateway and trust only
    the gateway's signed confirmation, never a value sent by the browser.
    """
    return result == "success"


def parse_amount(text):
    """Turn typed rupees such as "1,500.50" into paise, or None if invalid."""
    match = re.fullmatch(r"([0-9]{1,7})(?:\.([0-9]{1,2}))?", text.replace(",", ""))
    if not match:
        return None
    paise = int(match[1]) * 100 + int((match[2] or "0").ljust(2, "0"))
    return paise or None


def valid_email(email):
    return len(email) <= 254 and re.fullmatch(
        r"[A-Za-z0-9._%+'-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}", email) is not None


def validate_signup(form, password, confirm):
    errors = {}
    if not 1 <= len(form["name"]) <= 80 or not form["name"].isprintable():
        errors["name"] = "Enter your name (up to 80 characters)."
    if not re.fullmatch(r"[0-9]{1,3}", form["age"]) or not 1 <= int(form["age"]) <= 120:
        errors["age"] = "Enter an age from 1 to 120."
    if not 1 <= len(form["city"]) <= 80 or not form["city"].isprintable():
        errors["city"] = "Enter your city (up to 80 characters)."
    if not re.fullmatch(r"\+?[0-9]{7,15}", re.sub(r"[ -]", "", form["phone"])):
        errors["phone"] = "Enter a phone number with 7 to 15 digits."
    if not valid_email(form["email"]):
        errors["email"] = "Enter a valid email address, like name@example.com."
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{3,60}", form["username"]):
        errors["username"] = "Use 3 to 60 letters, numbers or . _ - @"
    if not 8 <= len(password) <= 128:
        errors["password"] = "Use 8 to 128 characters."
    elif password != confirm:
        errors["confirm"] = "The passwords don't match."
    return errors


def load_secret_key(folder):
    """Signs the login cookie. Kept on disk so restarts don't log users out."""
    path = folder / "secret_key"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        os.chmod(path, 0o600)
    return path.read_text()


if __name__ == "__main__":
    try:
        application = create_app()
    except StorageBusy as busy:
        raise SystemExit(f'Close "{busy}" in Excel, then start the app again.')
    application.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)))
