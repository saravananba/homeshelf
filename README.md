# Homeshelf: e-commerce web app

Python and Flask, with users stored in Excel files.

## Run it

Needs Python 3.9 or newer. In this folder:

    python -m pip install -r requirements.txt
    python app.py

Then open http://127.0.0.1:5000

## Where things are stored

The `data` folder is created the first time you run the app.

| File | Contents |
| --- | --- |
| `user credentials.xlsx` | Username, password hash |
| `user data.xlsx` | Username, name, age, city, phone number, email |
| `orders.xlsx` | Every paid order, with email and SMS status |
| `wallet.xlsx` | Every wallet payment in and out, with the balance |
| `settings.ini` | Your email and SMS account details; keep it private |
| `outbox.txt` | Messages not sent because email or SMS isn't set up |
| `carts.json` | Each user's cart |
| `secret_key` | Signs login cookies; keep it private |

Passwords are stored as one-way hashes, so opening the file doesn't reveal them.
Close the Excel files while people are signing up: Excel on Windows locks
open files, and the app will show a "Couldn't save" page.

## The wallet, and payment test mode

New users start with ₹2,000 (`WELCOME_BONUS` in `storage.py`). Purchases are
taken from the wallet. Adding money is in test mode: no real money moves. `take_payment` in `app.py` is the place to connect a payment
gateway such as Razorpay, Stripe or PayU.

## Turn on email and SMS

Open `data/settings.ini` in Notepad, fill it in and save. No restart needed.
Until then, messages are written to `data/outbox.txt`.

- Email with Gmail: turn on 2-Step Verification, create an app password at
  https://myaccount.google.com/apppasswords and use it as `password`. Your
  normal Gmail password won't work.
- SMS: create an account at https://www.twilio.com and copy the Account SID,
  Auth Token and Twilio phone number. Trial accounts can text only numbers
  you have verified with Twilio.

If a message fails, the reason is shown in the Command Prompt window.

## Change it

- Discounts: `DISCOUNTS` in `products.py`

- Products, prices, search words and currency: `products.py`
- Product photos: `static/products/<product id>.jpg`
- Colours and layout: `static/style.css`

## Tests

    python -m pip install pytest
    python -m pytest

Excel storage suits a demo, coursework or a small local app. For a public
site, move `storage.py` to a database and run behind a production server
with HTTPS.

Product photos come from the Amazon Berkeley Objects dataset, CC BY 4.0. Keep
the credit in the page footer while you use them; see
`static/products/CREDITS.txt`.
