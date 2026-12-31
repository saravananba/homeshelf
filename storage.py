"""Reads and writes the Excel files (users, orders, wallets) and carts.json (carts)."""

import json
import os
import threading
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from werkzeug.security import check_password_hash, generate_password_hash

CREDENTIAL_COLUMNS = ["Username", "Password Hash"]
USER_COLUMNS = ["Username", "Name", "Age", "City", "Phone Number", "Email"]
ORDER_COLUMNS = [
    "Order ID", "Username", "Date", "Items", "Subtotal", "Discount %", "Discount",
    "Amount Paid", "Payment Method", "Email Status", "SMS Status",
]

WALLET_COLUMNS = ["Transaction ID", "Username", "Date", "Details", "Amount", "Balance"]

WELCOME_BONUS = 2000 * 100  # paise


class StorageBusy(Exception):
    """A data file can't be written, usually because it is open in Excel."""


class NotEnoughMoney(Exception):
    """The wallet balance is lower than the order total."""


class Storage:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.credentials_file = self.folder / "user credentials.xlsx"
        self.users_file = self.folder / "user data.xlsx"
        self.orders_file = self.folder / "orders.xlsx"
        self.wallet_file = self.folder / "wallet.xlsx"
        self.carts_file = self.folder / "carts.json"
        # One request at a time may touch the files, so no update is lost.
        self.lock = threading.RLock()
        for path, columns in (
            (self.credentials_file, CREDENTIAL_COLUMNS),
            (self.users_file, USER_COLUMNS),
            (self.orders_file, ORDER_COLUMNS),
            (self.wallet_file, WALLET_COLUMNS),
        ):
            if not path.exists():
                self._create_workbook(path, columns)
        self._add_email_column()
        self._add_missing_wallets()

    # --- users -----------------------------------------------------------

    def create_user(self, username, password, name, age, city, phone, email):
        """Save a new user. Returns False if the username is taken."""
        with self.lock:
            if self._find_hash(username) is not None:
                return False
            # Credentials go last: they are what makes the account exist. If
            # that write fails, a retry simply overwrites the user data row.
            self._put_row(self.users_file, [username, name, age, city, phone, email])
            self._give_welcome_bonus(username)
            self._put_row(
                self.credentials_file, [username, generate_password_hash(password)]
            )
            return True

    def check_login(self, username, password):
        with self.lock:
            stored = self._find_hash(username)
        return stored is not None and check_password_hash(stored, password)

    def get_user(self, username):
        with self.lock:
            for row in self._rows(self.users_file):
                if _same(row[0], username):
                    return dict(zip(USER_COLUMNS, row))
        return None

    def set_email(self, username, email):
        with self.lock:
            user = self.get_user(username)
            user["Email"] = email
            self._put_row(self.users_file, [user.get(c) for c in USER_COLUMNS])

    def _add_email_column(self):
        """Upgrade a user data file made before the app asked for an email."""
        book = load_workbook(self.users_file)
        sheet = book.active
        if "Email" in [cell.value for cell in sheet[1]]:
            return
        column = USER_COLUMNS.index("Email") + 1
        sheet.insert_cols(column)
        cell = sheet.cell(1, column, "Email")
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = 32
        self._replace(self.users_file, book.save)

    def _find_hash(self, username):
        for row in self._rows(self.credentials_file):
            if _same(row[0], username):
                return str(row[1] or "")
        return None

    # --- carts -----------------------------------------------------------

    def get_cart(self, username):
        with self.lock:
            return self._read_carts().get(username.lower(), {})

    def change_cart(self, username, change):
        """Apply change(cart) to the user's {product_id: quantity} dict."""
        with self.lock:
            carts = self._read_carts()
            change(carts.setdefault(username.lower(), {}))
            text = json.dumps(carts, indent=2)
            self._replace(self.carts_file, lambda tmp: tmp.write_text(text, "utf-8"))

    def _read_carts(self):
        if not self.carts_file.exists():
            return {}
        return json.loads(self.carts_file.read_text("utf-8"))

    # --- wallet ----------------------------------------------------------
    # The balance is the sum of the user's rows in wallet.xlsx. Amounts are
    # rupees in the file and whole paise in the code.

    def get_balance(self, username):
        return sum(t["Amount"] for t in self.get_transactions(username))

    def get_transactions(self, username):
        """The user's wallet history, oldest first."""
        with self.lock:
            rows = [dict(zip(WALLET_COLUMNS, row)) for row in self._rows(self.wallet_file)
                    if _same(row[1], username)]
        for row in rows:
            row["Amount"] = round(row["Amount"] * 100)
        return rows

    def add_money(self, username, transaction_id, paise, details):
        """Add money once: repeating a transaction ID changes nothing."""
        with self.lock:
            if not any(_same(row[0], transaction_id) for row in self._rows(self.wallet_file)):
                self._add_transaction(username, transaction_id, paise, details)

    def _add_transaction(self, username, transaction_id, paise, details):
        balance = self.get_balance(username) + paise
        self._put_row(self.wallet_file, [
            transaction_id, username, datetime.now().strftime("%Y-%m-%d %H:%M"),
            details, paise / 100, balance / 100])

    def _give_welcome_bonus(self, username):
        self.add_money(username, f"WELCOME-{username}", WELCOME_BONUS, "Welcome bonus")

    def _add_missing_wallets(self):
        """Accounts made before the wallet existed get the welcome bonus too."""
        have = {str(row[1]).lower() for row in self._rows(self.wallet_file)}
        for row in self._rows(self.credentials_file):
            if str(row[0]).lower() not in have:
                self._give_welcome_bonus(str(row[0]))

    # --- orders ----------------------------------------------------------

    def place_order(self, username, make_order):
        """Take the money, save make_order(cart) and empty the cart, as one step.

        make_order returns an order dict, or None to leave everything alone.
        """
        with self.lock:
            order = make_order(self.get_cart(username))
            if order is not None:
                paise, order_id = round(order["Amount Paid"] * 100), order["Order ID"]
                if paise > self.get_balance(username):
                    raise NotEnoughMoney
                self._add_transaction(username, order_id, -paise, "Purchase")
                try:
                    self.save_order(order)
                except StorageBusy:
                    self._remove_row(self.wallet_file, order_id)  # give it back
                    raise
                self.change_cart(username, lambda items: items.clear())
            return order

    def save_order(self, order):
        with self.lock:
            self._put_row(self.orders_file, [order[c] for c in ORDER_COLUMNS])

    def get_order(self, username, order_id):
        with self.lock:
            for row in self._rows(self.orders_file):
                if _same(row[0], order_id) and _same(row[1], username):
                    return dict(zip(ORDER_COLUMNS, row))
        return None

    # --- file helpers ----------------------------------------------------

    def _create_workbook(self, path, columns):
        book = Workbook()
        sheet = book.active
        sheet.append(columns)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            sheet.column_dimensions[cell.column_letter].width = 24
        sheet.freeze_panes = "A2"
        self._replace(path, book.save)

    def _rows(self, path):
        book = load_workbook(path, read_only=True)
        try:
            return [
                r for r in book.active.iter_rows(min_row=2, values_only=True)
                if r and r[0] is not None
            ]
        finally:
            book.close()

    def _put_row(self, path, values):
        """Add a row, or overwrite the one that has the same username."""
        book = load_workbook(path)
        sheet = book.active
        target = sheet.max_row + 1
        for number in range(2, sheet.max_row + 1):
            if _same(sheet.cell(number, 1).value, values[0]):
                target = number
                break
        for column, value in enumerate(values, start=1):
            cell = sheet.cell(target, column, value)
            if isinstance(value, str):
                cell.data_type = "s"  # never let typed text become a formula
                cell.number_format = "@"
        self._replace(path, book.save)

    def _remove_row(self, path, key):
        book = load_workbook(path)
        sheet = book.active
        for number in range(sheet.max_row, 1, -1):
            if _same(sheet.cell(number, 1).value, key):
                sheet.delete_rows(number)
        self._replace(path, book.save)

    @staticmethod
    def _replace(path, write):
        """Write a temp file and swap it in, so a crash can't corrupt data."""
        tmp = path.with_name(path.name + ".tmp")
        try:
            write(tmp)
            os.replace(tmp, path)
        except PermissionError as error:
            tmp.unlink(missing_ok=True)
            raise StorageBusy(path.name) from error


def _same(a, b):
    return a is not None and str(a).lower() == str(b).lower()
