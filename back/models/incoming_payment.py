from sqlalchemy import Column, Date, Float, Integer, String

from database import Base


class IncomingPayment(Base):
    """A bank or Mercado Pago notice, so the same transfer is not loaded twice."""

    __tablename__ = "incoming_payments"

    id = Column(Integer, primary_key=True)
    external_id = Column(String, unique=True, index=True, nullable=False)
    source = Column(String, nullable=False)
    amount = Column(Float, nullable=True)
    paid_on = Column(Date, nullable=True)
    payer_name = Column(String, nullable=True)
    payer_cuit = Column(String, nullable=True)
    reference = Column(String, nullable=True)
    status = Column(String, nullable=False, default="review")
    period_id = Column(Integer, nullable=True)
    note = Column(String, nullable=True)
