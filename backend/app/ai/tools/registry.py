"""Typed tool registry. The model may request a tool; application code decides if it runs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.errors import InvalidInput


class CartSelection(BaseModel):
    query: str = Field(max_length=200)
    quantity: int = Field(default=1, ge=1, le=20)
    variant_hint: str | None = Field(default=None, max_length=60)


class SearchProductsInput(BaseModel):
    query: str = Field(default="", max_length=200)
    category: str | None = Field(default=None, max_length=100)
    limit: int = Field(default=10, ge=1, le=30)


class ProductDetailsInput(BaseModel):
    query: str = Field(max_length=200)


class AddToCartInput(BaseModel):
    items: list[CartSelection] = Field(default_factory=list, max_length=5)


class SetQuantityInput(BaseModel):
    variant_ref: str = Field(default="", max_length=80)
    quantity: int = Field(ge=0, le=20)


class AdjustCartQuantityInput(BaseModel):
    variant_ref: str = Field(default="", max_length=80)
    delta: int = Field(ge=-20, le=20)


class RemoveItemInput(BaseModel):
    variant_ref: str = Field(default="", max_length=80)


class ChangeCartItemInput(BaseModel):
    from_query: str = Field(max_length=200)
    to_query: str = Field(max_length=200)
    quantity: int = Field(default=1, ge=1, le=20)


class ReorderInput(BaseModel):
    replace: bool = False


class PopularProductsInput(BaseModel):
    limit: int = Field(default=3, ge=1, le=5)


class CancelMyOrderInput(BaseModel):
    order_number: str | None = Field(default=None, max_length=40)


class EmptyInput(BaseModel):
    model_config = ConfigDict(extra="ignore")


class DeliveryMethodInput(BaseModel):
    method: str = Field(max_length=20)

    @field_validator("method")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()


class AddressInput(BaseModel):
    text: str = Field(default="", max_length=500)
    recipient_name: str = Field(default="", max_length=150)
    line1: str = Field(default="", max_length=300)
    line2: str = Field(default="", max_length=300)
    city: str = Field(default="", max_length=120)
    postal_code: str = Field(default="", max_length=32)
    contact_number: str = Field(default="", max_length=30)
    instructions: str = Field(default="", max_length=300)


class RegistrationInput(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    email: str | None = Field(default=None, max_length=255)
    phone: str | None = Field(default=None, max_length=30)
    consent: bool | None = None


class ConfirmOrderInput(BaseModel):
    token: str = Field(default="", max_length=120)


class OrderStatusInput(BaseModel):
    order_number: str | None = Field(default=None, max_length=40)


class HandoffInput(BaseModel):
    reason: str = Field(default="Customer requested a person", max_length=300)


class QuestionInput(BaseModel):
    question: str = Field(default="", max_length=1000)


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[BaseModel]
    mutating: bool = False
    allowed_states: frozenset[str] | None = None

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_model.model_json_schema(),
        }


TOOLS: dict[str, ToolDefinition] = {
    d.name: d
    for d in [
        ToolDefinition(
            "get_company_info",
            "Answer a company/policy question from configured knowledge only.",
            QuestionInput,
        ),
        ToolDefinition(
            "search_products",
            "List products/flavours and current prices from the catalogue.",
            SearchProductsInput,
        ),
        ToolDefinition(
            "get_product_details", "Show details and variants for one product.", ProductDetailsInput
        ),
        ToolDefinition("get_cart", "Show the current cart.", EmptyInput),
        ToolDefinition(
            "add_to_cart", "Add validated catalogue variants to the cart.", AddToCartInput, True
        ),
        ToolDefinition(
            "set_cart_quantity", "Change the quantity of a cart item.", SetQuantityInput, True
        ),
        ToolDefinition(
            "adjust_cart_quantity",
            "Add or remove a few units of an existing cart item.",
            AdjustCartQuantityInput,
            True,
        ),
        ToolDefinition("remove_cart_item", "Remove one item from the cart.", RemoveItemInput, True),
        ToolDefinition(
            "change_cart_item",
            "Replace one cart item with a different real product.",
            ChangeCartItemInput,
            True,
        ),
        ToolDefinition("clear_cart", "Empty the cart and restart ordering.", EmptyInput, True),
        ToolDefinition(
            "start_registration", "Begin or resume customer registration.", EmptyInput, True
        ),
        ToolDefinition(
            "update_registration",
            "Save a valid name, email, phone or consent.",
            RegistrationInput,
            True,
        ),
        ToolDefinition(
            "save_delivery_address",
            "Save or update the delivery address draft.",
            AddressInput,
            True,
        ),
        ToolDefinition(
            "set_delivery_method", "Choose delivery or pickup.", DeliveryMethodInput, True
        ),
        ToolDefinition(
            "calculate_order_quote", "Show an authoritative, current cart total.", EmptyInput
        ),
        ToolDefinition(
            "prepare_checkout",
            "Create an order preview requiring explicit confirmation.",
            EmptyInput,
            True,
        ),
        ToolDefinition(
            "confirm_order",
            "Persist the order after explicit confirmation.",
            ConfirmOrderInput,
            True,
        ),
        ToolDefinition(
            "get_order_status", "Return a status for the customer's own order.", OrderStatusInput
        ),
        ToolDefinition(
            "list_my_orders", "List the customer's recent confirmed orders.", EmptyInput
        ),
        ToolDefinition(
            "cancel_my_order",
            "Cancel the customer's own order when it has not been prepared yet.",
            CancelMyOrderInput,
            True,
        ),
        ToolDefinition(
            "reorder_last_order",
            "Add every item from the customer's previous order to the cart.",
            ReorderInput,
            True,
        ),
        ToolDefinition(
            "get_popular_products",
            "Recommend popular catalogue items based on real order history.",
            PopularProductsInput,
        ),
        ToolDefinition(
            "request_human_handoff", "Record a request for staff assistance.", HandoffInput, True
        ),
        ToolDefinition("help", "Explain what the assistant can do.", EmptyInput),
    ]
}


def tool_schemas() -> list[dict[str, Any]]:
    return [tool.schema() for tool in TOOLS.values()]


def validate_arguments(name: str, arguments: dict[str, Any] | None) -> BaseModel:
    tool = TOOLS.get(name)
    if tool is None:
        raise InvalidInput(f"Tool '{name}' is not available")
    if not isinstance(arguments, dict):
        arguments = {}
    try:
        return tool.input_model.model_validate(arguments)
    except Exception as exc:
        raise InvalidInput(f"Invalid arguments for tool '{name}'") from exc
