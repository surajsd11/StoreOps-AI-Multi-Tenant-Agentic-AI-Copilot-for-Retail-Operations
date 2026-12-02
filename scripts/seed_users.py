from app.db import init_database, get_db_connection
from app.security.auth import hash_password


def seed_data():
    init_database()

    stores = [
        ("store_alpha", "Metro Electronics"),
        ("store_beta", "GreenLeaf Grocers"),
    ]

    # 10 friend accounts (all use password 'pass1234' for easy local testing)
    default_pw = hash_password("pass1234")
    users = [
        # Store Alpha (5 friends)
        ("u_01", "friend1", default_pw, "store_alpha", "manager"),
        ("u_02", "friend2", default_pw, "store_alpha", "staff"),
        ("u_03", "friend3", default_pw, "store_alpha", "staff"),
        ("u_04", "friend4", default_pw, "store_alpha", "staff"),
        ("u_05", "friend5", default_pw, "store_alpha", "staff"),
        # Store Beta (5 friends)
        ("u_06", "friend6", default_pw, "store_beta", "manager"),
        ("u_07", "friend7", default_pw, "store_beta", "staff"),
        ("u_08", "friend8", default_pw, "store_beta", "staff"),
        ("u_09", "friend9", default_pw, "store_beta", "staff"),
        ("u_10", "friend10", default_pw, "store_beta", "staff"),
    ]

    inventory_items = [
        # Store Alpha Inventory
        ("store_alpha", "SKU-101", "Wireless Noise-Canceling Headphones", 42, 149.99, 82.00, "AudioTech Wholesale"),
        ("store_alpha", "SKU-102", "USB-C 65W Fast Charger", 8, 39.99, 14.50, "VoltSupply Co"),
        ("store_alpha", "SKU-103", "27-inch 4K IPS Monitor", 15, 329.00, 210.00, "DisplayPro Ltd"),
        # Store Beta Inventory
        ("store_beta", "SKU-201", "Organic Arabica Coffee Beans (1kg)", 65, 24.50, 11.00, "Highland Roasters"),
        ("store_beta", "SKU-202", "Cold-Pressed Extra Virgin Olive Oil", 12, 18.99, 9.25, "Mediterra Foods"),
        ("store_beta", "SKU-203", "Raw Wildflower Honey (500g)", 30, 14.00, 6.50, "Valley Apiaries"),
    ]

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            for store_id, store_name in stores:
                cur.execute(
                    """
                    INSERT INTO stores (store_id, store_name)
                    VALUES (%s, %s)
                    ON CONFLICT (store_id) DO NOTHING;
                    """,
                    (store_id, store_name),
                )

            for user_id, username, pw_hash, store_id, role in users:
                cur.execute(
                    """
                    INSERT INTO users (user_id, username, password_hash, store_id, role)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (user_id) DO NOTHING;
                    """,
                    (user_id, username, pw_hash, store_id, role),
                )

            for item in inventory_items:
                cur.execute(
                    """
                    INSERT INTO inventory (store_id, sku, item_name, stock_qty, retail_price, wholesale_cost, supplier_name)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (store_id, sku) DO NOTHING;
                    """,
                    item,
                )
        conn.commit()
    print("✅ Seeded 2 stores, 10 friend accounts (password: pass1234), and 6 inventory items!")


if __name__ == "__main__":
    seed_data()