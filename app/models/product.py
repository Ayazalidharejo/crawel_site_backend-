from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    JSON,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# Many-to-many link between products and customer_segments.
product_customer_segments = Table(
    "product_customer_segments",
    Base.metadata,
    Column("product_id", ForeignKey("products.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "customer_segment_id",
        ForeignKey("customer_segments.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class Product(Base):
    """
    Structured product/business intelligence entity.
    Multiple products can belong to a single Company, and a product may link to a primary Website.
    """

    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "canonical_key", name="uq_products_owner_canonical_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    primary_website_id: Mapped[int | None] = mapped_column(
        ForeignKey("websites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    canonical_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    subcategory: Mapped[str | None] = mapped_column(String(120), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    target_audience: Mapped[str | None] = mapped_column(Text, nullable=True)
    problem_solved: Mapped[str | None] = mapped_column(Text, nullable=True)
    features_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    capabilities_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    monetization_model: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    pricing_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    technology_refs_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    source_urls_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    discovery_source: Mapped[str | None] = mapped_column(String(120), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), default="INFERRED", nullable=False)
    first_discovered_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_observed_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_verified_at: Mapped[DateTime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[DateTime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
