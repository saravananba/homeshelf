"""The product catalogue. Edit this list to change what the shop sells.

The photo for a product is static/products/<id>.jpg (square, white background).
`keywords` are extra words the search bar should match.
"""

CURRENCY = "₹"

# (cart total must be above this, percent off). Only the best one applies.
DISCOUNTS = [(1000, 10), (3200, 18)]

PRODUCTS = [
    {"id": "mug", "name": "Elephant ceramic mug", "detail": "480 ml, trunk-shaped handle", "price": 349, "keywords": "cup coffee tea kitchen"},
    {"id": "kettle", "name": "Electric steel kettle", "detail": "1.7 litres, stainless steel", "price": 1499, "keywords": "tea water boiler kitchen"},
    {"id": "lamp", "name": "Adjustable desk lamp", "detail": "72 cm tall, blue and brass, with bulb", "price": 1899, "keywords": "light table study"},
    {"id": "planter", "name": "Ceramic planter", "detail": "35 cm tall, with wooden stand", "price": 599, "keywords": "plant pot flower garden white"},
    {"id": "clock", "name": "Roman wall clock", "detail": "30 cm, silent movement", "price": 899, "keywords": "time watch"},
    {"id": "tote", "name": "Canvas tote bag", "detail": "Large, reusable, natural colour", "price": 449, "keywords": "shopping handbag grocery"},
    {"id": "notebook", "name": "Hardcover notebook", "detail": "240 ruled pages, elastic band", "price": 249, "keywords": "diary journal book stationery black"},
    {"id": "cushion", "name": "Velvet cushion", "detail": "45 × 45 cm, botanical green", "price": 699, "keywords": "pillow sofa bed"},
]

BY_ID = {p["id"]: p for p in PRODUCTS}


def search(query):
    """Products that contain every word of the query, in any order."""
    def matches(product):
        text = f"{product['name']} {product['detail']} {product['keywords']}".lower()
        return all(
            word in text or (word.endswith("s") and len(word) > 2 and word[:-1] in text)
            for word in query.lower().split())
    return [product for product in PRODUCTS if matches(product)]


def price_cart(quantities):
    """Price a {product_id: quantity} cart. Amounts are whole paise, so exact."""
    lines = [
        {"product": BY_ID[pid], "quantity": n, "total": BY_ID[pid]["price"] * n * 100}
        for pid, n in quantities.items() if pid in BY_ID
    ]
    subtotal = sum(line["total"] for line in lines)
    percent = max((p for over, p in DISCOUNTS if subtotal > over * 100), default=0)
    discount = subtotal * percent // 100
    return {"lines": lines, "subtotal": subtotal, "percent": percent,
            "discount": discount, "total": subtotal - discount}


def format_money(paise):
    rupees, rest = divmod(paise, 100)
    return f"{CURRENCY}{rupees:,}" + (f".{rest:02}" if rest else "")
