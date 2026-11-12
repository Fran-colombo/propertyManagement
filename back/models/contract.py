from sqlalchemy import Column, Integer, ForeignKey, Date, Float, Boolean, Enum, String
from sqlalchemy.orm import relationship
from models.base import Base 
from database import Base

from models.index import IndexTypeEnum
from schemas.enums.enums import AdjustmentFrequencyEnum, CurrencyEnum



class RentalContract(Base):
    __tablename__ = "rental_contracts"
    
    id = Column(Integer, primary_key=True)
    property_id = Column(Integer, ForeignKey("properties.id"), nullable=True)
    garage_id = Column(Integer, ForeignKey("garages.id"), nullable=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id"))
    real_agency_id = Column(Integer, ForeignKey("real_agencies.id"), nullable=True)
    real_agency = relationship("RealAgency", back_populates="contracts")
    start_date = Column(Date)
    end_date = Column(Date)
    currency = Column(Enum(CurrencyEnum))
    base_rent = Column(Float)
    index_type = Column(Enum(IndexTypeEnum), nullable=True)
    frequency_adjustment = Column(Enum(AdjustmentFrequencyEnum), nullable=True)
    base_index_value = Column(Float, nullable=True)
    last_index_value = Column(Float, nullable=True)
    includes_garage = Column(Boolean, default=False)
    fire_insurance = Column(Boolean, default=False)
    pays_api = Column(Boolean, default=False)
    pays_tgi = Column(Boolean, default=False)
    pays_epe = Column(Boolean, default=False)
    epe_amount = Column(Float, nullable=True)
    tgi_amount = Column(Float, nullable=True)
    tgi_account = Column(String, nullable=True)
    tgi_code = Column(String, nullable=True)
    tgi_mode = Column(String, nullable=True)
    tgi_debt_plan = Column(String, nullable=True)
    api_amount = Column(Float, nullable=True)
    fire_insurance_amount = Column(Float, nullable=True)
    notes = Column(String, nullable=True)
    document_path = Column(String, nullable=True)
    payment_code = Column(String, nullable=True)
    status=   Column(Integer, default=1)

    property = relationship("Property", back_populates="rental_contracts")
    tenant = relationship("Tenant", back_populates="rental_contracts")
    garage = relationship("Garage", back_populates="rental_contracts")
    periods = relationship("ContractPeriod", back_populates="contract", cascade="all, delete-orphan")
    termination = relationship(
        "ContractTermination",
        back_populates="contract",
        uselist=False,
        cascade="all, delete-orphan",
    )
