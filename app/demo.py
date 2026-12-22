"""Demo data: two test logins, and a private demo account for anyone who presses "Try the demo"."""

from . import auth, commerce
from .db import pool
from .models import Profile

PASSWORD = "twiggy-demo"
ASHA = Profile(name="Asha", diet="veg", allergens=["peanut"], city="Bengaluru", address="12 MG Road, Bengaluru", budget=500)
RAVI = Profile(name="Ravi", diet="nonveg", allergens=["shellfish"], city="Hyderabad", address="5 Banjara Hills, Hyderabad")

# (days ago, dish): two masala dosas and a gulab jamun, two mutton biryanis. Gives "my usual" something to find.
PAST_ORDERS = {"Asha": [(12, "D2101"), (8, "D0751"), (5, "D2101")], "Ravi": [(9, "D1876"), (2, "D1876")]}


async def create_demo_user(profile: Profile, email: str | None = None) -> dict:
    async with pool.connection() as conn:
        user = await auth.create_user(conn, profile, email, PASSWORD if email else None)
    for days_ago, dish_id in PAST_ORDERS[profile.name]:
        # Ordered like any other order, then moved into the past.
        await commerce.add_to_cart(user, dish_id)
        order = await commerce.place_order(user, (await commerce.preview_order(user)).confirmation_id)
        async with pool.connection() as conn:
            await conn.execute("update orders set placed_at = placed_at - make_interval(days => %s) where id = %s", (days_ago, order.order_id))
    return user


async def create_test_logins() -> None:
    async with pool.connection() as conn:
        await conn.execute("select pg_advisory_xact_lock(1)")  # two servers starting together take turns
        if not await (await conn.execute("select 1 from users where email = 'asha@twiggy.demo'")).fetchone():
            await create_demo_user(ASHA, "asha@twiggy.demo")
            await create_demo_user(RAVI, "ravi@twiggy.demo")
