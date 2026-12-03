"""Import every model so Alembic autogeneration sees the full metadata."""

from backend.app.db.models.booking import (
    Booking,
    BookingEvent,
    BookingNotification,
    DispatchOffer,
    Driver,
    DriverSession,
)
from backend.app.db.models.business import Business, BusinessSetting
from backend.app.db.models.catalog import Product, ProductVariant
from backend.app.db.models.commerce import (
    Cart,
    CartItem,
    Checkout,
    DeliveryAddress,
    Order,
    OrderItem,
)
from backend.app.db.models.conversation import Conversation, Message
from backend.app.db.models.customer import FAQ, BuzzwordAlias, ConsentRecord, Customer, KnowledgeArticle
from backend.app.db.models.knowledge import KnowledgeGap
from backend.app.db.models.ops import (
    DriverAvailabilityEvent,
    ServiceReport,
    ServiceReportCorrection,
    ServiceReportLine,
)
from backend.app.db.models.platform import (
    AdminSession,
    AdminUser,
    AuditLog,
    OutboundMessage,
    WebhookEvent,
)

__all__ = [
    "AdminSession",
    "AdminUser",
    "AuditLog",
    "Booking",
    "BookingEvent",
    "BookingNotification",
    "Business",
    "BusinessSetting",
    "BuzzwordAlias",
    "Cart",
    "CartItem",
    "Checkout",
    "ConsentRecord",
    "Conversation",
    "Customer",
    "DeliveryAddress",
    "DispatchOffer",
    "Driver",
    "DriverAvailabilityEvent",
    "DriverSession",
    "FAQ",
    "KnowledgeArticle",
    "KnowledgeGap",
    "Message",
    "Order",
    "OrderItem",
    "OutboundMessage",
    "Product",
    "ProductVariant",
    "ServiceReport",
    "ServiceReportCorrection",
    "ServiceReportLine",
    "WebhookEvent",
]
