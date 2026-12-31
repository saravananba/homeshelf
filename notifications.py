"""Sends the order confirmation by email (SMTP) and text message (Twilio)."""

import base64
import configparser
import json
import re
import smtplib
import ssl
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

from products import format_money

TIMEOUT = 10  # seconds

SETTINGS_TEMPLATE = """\
; Fill this in to send real emails and text messages, then save.
; Keep this file private: it holds passwords.

[email]
host = smtp.gmail.com
port = 587
; Your full email address
username =
; For Gmail, an app password from https://myaccount.google.com/apppasswords
password =

[sms]
; From https://console.twilio.com
account_sid =
auth_token =
; Your Twilio number, like +15551234567
from_number =
; Added to 10-digit phone numbers that have no country code
country_code = +91
"""


class Notifier:
    def __init__(self, folder, logger):
        self.settings_file = folder / "settings.ini"
        self.outbox_file = folder / "outbox.txt"
        self.logger = logger
        if not self.settings_file.exists():
            self.settings_file.write_text(SETTINGS_TEMPLATE, "utf-8")

    def order_paid(self, user, order):
        """Send both messages. Returns (email status, SMS status)."""
        email = self._attempt("email", ("username", "password"), send_email,
                              user["Email"], email_text(user, order))
        sms = self._attempt("sms", ("account_sid", "auth_token", "from_number"), send_sms,
                            str(user["Phone Number"]), sms_text(order))
        return email, sms

    def _attempt(self, kind, required, send, to, text):
        # Whatever goes wrong here, the customer has already paid: log and go on.
        try:
            settings = configparser.ConfigParser(interpolation=None)
            settings.read_string(self.settings_file.read_text("utf-8-sig"))
            options = settings[kind]
            if not all(options.get(name) for name in required):
                with self.outbox_file.open("a", encoding="utf-8") as outbox:
                    outbox.write(f"--- {kind} to {to} (not sent) ---\n{text}\n\n")
                return "not set up"
            send(options, to, text)
            return "sent"
        except Exception as error:
            self.logger.error("Could not send %s: %s", kind, error)
            return "failed"


def email_text(user, order):
    lines = [f"Hi {user['Name']},", "",
             f"Your purchase of {_money(order['Amount Paid'])} is successful.", "",
             f"Order: {order['Order ID']}", f"Date: {order['Date']}",
             f"Paid by: {order['Payment Method']}", "", "Items:", order["Items"], "",
             f"Subtotal: {_money(order['Subtotal'])}"]
    if order["Discount %"]:
        lines.append(f"Discount ({order['Discount %']}%): -{_money(order['Discount'])}")
    lines += [f"Total paid: {_money(order['Amount Paid'])}", "",
              "Thank you for shopping with Homeshelf."]
    return "\n".join(lines)


def sms_text(order):
    text = (f"Homeshelf: payment of {_money(order['Amount Paid'])} successful. "
            f"Order {order['Order ID']}.\nItems:\n{order['Items']}")
    # The rupee sign more than halves how much fits in one text message.
    text = text.replace("₹", "Rs ")
    return text if len(text) <= 1500 else text[:1497] + "..."


def send_email(options, to, text):
    message = EmailMessage()
    message["Subject"] = "Your Homeshelf purchase is successful"
    message["From"] = options["username"]
    message["To"] = to
    message.set_content(text)
    host, port, password = options["host"], options.getint("port"), options["password"]
    if host == "smtp.gmail.com":
        password = password.replace(" ", "")  # Google shows it in groups of four
    context = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=TIMEOUT)
    with server:
        if port != 465:
            server.starttls(context=context)
        server.login(options["username"], password)
        server.send_message(message)


def send_sms(options, to, text):
    sid = options["account_sid"]
    login = base64.b64encode(f"{sid}:{options['auth_token']}".encode()).decode()
    request = urllib.request.Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(sid)}/Messages.json",
        data=urllib.parse.urlencode({
            "From": options["from_number"], "Body": text,
            "To": full_number(to, options.get("country_code", "+91")),
        }).encode(),
        headers={"Authorization": f"Basic {login}"},
    )
    try:
        urllib.request.urlopen(request, timeout=TIMEOUT).close()
    except urllib.error.HTTPError as error:
        try:
            reason = json.load(error)["message"]
        except (ValueError, KeyError):
            reason = error.reason
        raise RuntimeError(f"Twilio said: {reason}") from error


def full_number(phone, country_code):
    digits = re.sub(r"[^0-9+]", "", phone)
    if digits.startswith("+"):
        return digits
    digits = digits.lstrip("0")
    return country_code + digits if len(digits) == 10 else "+" + digits


def _money(rupees):
    return format_money(round(rupees * 100))
