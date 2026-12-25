"""The shape of everything the API and the MCP tools accept and return."""

import re
from datetime import datetime
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, StringConstraints, field_validator

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]
City = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
Cuisine = Literal[
    "Biryani", "Chinese", "Desserts", "Healthy", "North Indian", "Seafood", "South Indian", "Street Food"
]


Allergens = Annotated[list[Annotated[str, Field(max_length=60)]], Field(max_length=30)]


# ---- people ----

class Profile(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] = "Guest"
    diet: Diet = "nonveg"
    allergens: Allergens = []
    city: City = "Bengaluru"
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)
    budget: int | None = Field(None, gt=0, le=1_000_000)

    @field_validator("diet", "city", mode="before")
    @classmethod
    def understand_spelling(cls, value):
        """ "Vegetarian", "non-veg" and "bangalore" are clear enough. A test script should not fail over a capital letter."""
        word = re.sub(r"[\s-]", "", str(value).lower()).replace("vegetarian", "veg")
        return {"bangalore": "Bengaluru"}.get(word) or (word if word in get_args(Diet) else word.title())


class Login(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
    password: str = Field(min_length=8, max_length=200)


class SignUp(Login, Profile):
    pass


# ---- catalogue ----

class Dish(BaseModel):
    dish_id: str
    name: str
    price: int = Field(description="Rupees, all included. There is no delivery fee or tax on top.")
    veg_type: Literal["veg", "egg", "nonveg"]
    jain_friendly: bool
    spice_level: int = Field(description="0 = not spicy, 5 = very hot")
    allergens: list[str]
    rating: float
    eta_minutes: int = Field(description="Cooking time plus travel time to the user")


class MenuDish(Dish):
    allowed: bool = Field(description="False if this user must not get this dish")
    blocked_by: str | None = Field(None, description="The allergen or diet that blocks it")
    blocked_reason: str | None = None


class Restaurant(BaseModel):
    restaurant_id: str
    name: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool = Field(description="False means it cannot take orders now")
    distance_km: float


class RestaurantHit(Restaurant):
    matching_dishes: list[Dish] = Field(description="Best matches that are safe for this user")


class SearchResult(BaseModel):
    note: str = Field(description="Read this first: says whether the match is exact, and what to do if not")
    exact_match: bool
    read_as: str | None = Field(None, description="The query as it was understood, if its spelling was corrected")
    sold_in: list[str] = Field([], description="If this city has nothing that fits: the cities where an open restaurant has it. Twiggy delivers only within a city")
    left_out: dict[str, int] = Field(description="Matching dishes hidden from this user, counted by the allergen or diet that blocks them")
    restaurants: list[RestaurantHit]
    filters_from_profile: dict = Field(description="Always applied: diet, allergens, city")


class Menu(BaseModel):
    restaurant: Restaurant
    dishes: list[MenuDish]


# ---- cart and orders ----

class CartLine(BaseModel):
    dish_id: str
    name: str
    veg_type: Literal["veg", "egg", "nonveg"]
    quantity: int
    price: int
    line_total: int
    for_person: str | None = Field(None, description="Only in group orders: the guest who will eat this")
    guest_id: str | None = Field(None, description="Only in group orders: that guest's id, for update_cart_item")


class Cart(BaseModel):
    restaurant_id: str | None = None
    restaurant: str | None = None
    items: list[CartLine] = []
    total: int = 0
    eta_minutes: int | None = None
    warnings: list[str] = []


class Preview(Cart):
    confirmation_id: str = Field(description="Needed by place_order. Works once, for exactly this cart.")
    expires_at: datetime
    deliver_to: str
    ask_reasons: list[str] = Field(description="If not empty, the user will have to be asked what to do")
    # Read by the assistant at the very moment when a plain one once went on and ordered without asking.
    next_step: str = "Nothing is ordered yet. Show this to the user and end your turn. Call place_order only after they have answered yes in a new message."


class Order(Cart):
    order_id: str
    status: Literal["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]
    can_cancel: bool
    placed_at: datetime
    deliver_to: str


class UsualDish(BaseModel):
    dish_id: str
    name: str
    restaurant: str
    times_ordered: int
    usual_quantity: int
    price: int


class Usual(BaseModel):
    note: str
    dishes: list[UsualDish]


class SavedDiet(BaseModel):
    diet: Diet
    note: str


class AllergyList(BaseModel):
    allergens: list[str]
    warning: str | None = None
