from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from app.database import get_db
from app.dependencies import current_user, require_roles
from app.models import Address, User, UserRole
from app.schemas import AddressCreate, AddressOut, UserOut, UserRoleUpdate
from app.services import audit

router = APIRouter(tags=["Users & Addresses"])


@router.get("/users", response_model=list[UserOut])
def list_users(
    skip: int = 0,
    limit: int = 50,
    db: Session = Depends(get_db),
    _: User = Depends(require_roles(UserRole.ADMIN, UserRole.SUPPORT)),
):
    return list(db.scalars(select(User).offset(skip).limit(min(limit, 100))))


@router.patch("/users/{user_id}/role", response_model=UserOut)
def update_role(
    user_id: int,
    payload: UserRoleUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_roles(UserRole.ADMIN)),
):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    user.role = payload.role
    audit(db, actor, "user.role.update", "user", user.id, payload.role.value)
    db.commit()
    db.refresh(user)
    return user


@router.get("/addresses", response_model=list[AddressOut])
def list_addresses(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Address).where(Address.user_id == user.id).order_by(Address.is_default.desc(), Address.id)))


@router.post("/addresses", response_model=AddressOut, status_code=201)
def create_address(payload: AddressCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if payload.is_default:
        db.execute(update(Address).where(Address.user_id == user.id).values(is_default=False))
    address = Address(user_id=user.id, **payload.model_dump())
    db.add(address)
    db.commit()
    db.refresh(address)
    return address


@router.put("/addresses/{address_id}", response_model=AddressOut)
def update_address(address_id: int, payload: AddressCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    address = db.scalar(select(Address).where(Address.id == address_id, Address.user_id == user.id))
    if not address:
        raise HTTPException(status_code=404, detail="Address not found")
    if payload.is_default:
        db.execute(update(Address).where(Address.user_id == user.id).values(is_default=False))
    for key, value in payload.model_dump().items():
        setattr(address, key, value)
    db.commit()
    db.refresh(address)
    return address


@router.delete("/addresses/{address_id}", status_code=204)
def delete_address(address_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    address = db.scalar(select(Address).where(Address.id == address_id, Address.user_id == user.id))
    if not address:
        raise HTTPException(status_code=404, detail="Address not found")
    db.delete(address)
    db.commit()
